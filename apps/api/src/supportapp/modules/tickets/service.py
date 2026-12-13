import base64
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, func, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from supportapp.core.db import contains
from supportapp.core.events import publish
from supportapp.modules.identity.models import Team, User
from supportapp.modules.identity.service import get_user
from supportapp.modules.projects.models import Project
from supportapp.modules.projects.service import get_project, take_ticket_number
from supportapp.modules.tickets.access import (
    TICKET_KEY,
    load_person,
    ticket_relations,
    visible_entries,
    visible_tickets,
)
from supportapp.modules.tickets.models import (
    Attachment,
    Comment,
    HistoryEntry,
    Priority,
    Status,
    Ticket,
    Visibility,
)
from supportapp.modules.tickets.schemas import (
    CommentCreate,
    TicketCreate,
    TicketFilters,
    TicketSort,
    TicketUpdate,
)

SORT_COLUMNS: dict[TicketSort, InstrumentedAttribute[Any]] = {
    TicketSort.UPDATED: Ticket.updated_at,
    TicketSort.CREATED: Ticket.created_at,
    TicketSort.PRIORITY: Ticket.priority,
}
STAFF_ONLY_ON_CREATE = {"priority", "requester_id", "assignee_id", "team_id"}


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def publish_change(session: AsyncSession, ticket: Ticket) -> None:
    await publish(session, "ticket", key=ticket.key)


# Listing


def _encode_cursor(sort: TicketSort, ticket: Ticket) -> str:
    value = getattr(ticket, SORT_COLUMNS[sort].key)
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    return base64.urlsafe_b64encode(json.dumps([text, str(ticket.id)]).encode()).decode()


def _after_cursor(sort: TicketSort, cursor: str) -> ColumnElement[bool]:
    try:
        text, ticket_id = json.loads(base64.urlsafe_b64decode(cursor))
        value = Priority(text) if sort is TicketSort.PRIORITY else datetime.fromisoformat(text)
        last_id = UUID(ticket_id)
    except (ValueError, TypeError, AttributeError) as error:
        raise _unprocessable("invalid cursor") from error
    column = SORT_COLUMNS[sort]
    return tuple_(column, Ticket.id) < tuple_(
        literal(value, column.type), literal(last_id, Ticket.id.type)
    )


def _matches_text(q: str) -> ColumnElement[bool]:
    conditions: list[ColumnElement[bool]] = [
        Ticket.search.op("@@")(func.websearch_to_tsquery("english", q)),
        # Also finds parts of words, such as error codes.
        Ticket.title.ilike(contains(q)),
    ]
    if match := TICKET_KEY.fullmatch(q):
        project = select(Project.id).where(Project.key == match[1].upper()).scalar_subquery()
        conditions.append(and_(Ticket.project_id == project, Ticket.number == int(match[2])))
    return or_(*conditions)


async def list_tickets(
    session: AsyncSession,
    user: User,
    filters: TicketFilters,
    sort: TicketSort,
    cursor: str | None,
    limit: int,
) -> tuple[list[Ticket], str | None]:
    column = SORT_COLUMNS[sort]
    statement = (
        select(Ticket)
        .where(visible_tickets(user))
        .order_by(column.desc(), Ticket.id.desc())
        .limit(limit + 1)
        .options(*ticket_relations())
    )
    if filters.project:
        project = await get_project(session, user, filters.project)
        statement = statement.where(Ticket.project_id == project.id)
    if filters.status:
        statement = statement.where(Ticket.status.in_(filters.status))
    if filters.priority:
        statement = statement.where(Ticket.priority.in_(filters.priority))
    if filters.assignee == "none":
        statement = statement.where(Ticket.assignee_id.is_(None))
    elif filters.assignee is not None:
        assignee_id = user.id if filters.assignee == "me" else filters.assignee
        statement = statement.where(Ticket.assignee_id == assignee_id)
    if filters.team:
        statement = statement.where(Ticket.team_id == filters.team)
    if filters.q:
        statement = statement.where(_matches_text(filters.q))
    if cursor:
        statement = statement.where(_after_cursor(sort, cursor))

    tickets = list(await session.scalars(statement))
    if len(tickets) <= limit:
        return tickets, None
    return tickets[:limit], _encode_cursor(sort, tickets[limit - 1])


# Changing


async def _get_assignee(session: AsyncSession, user_id: UUID | None) -> User | None:
    if user_id is None:
        return None
    user = await get_user(session, user_id)
    if not user.role.is_staff or not user.is_active:
        raise _unprocessable("tickets can only be assigned to active staff")
    return user


async def _get_team(session: AsyncSession, team_id: UUID | None) -> Team | None:
    if team_id is None:
        return None
    team = await session.get(Team, team_id)
    if team is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such team")
    return team


async def create_ticket(session: AsyncSession, actor: User, data: TicketCreate) -> Ticket:
    if not actor.role.is_staff and STAFF_ONLY_ON_CREATE & data.model_fields_set:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only staff can set these fields")
    project = await get_project(session, actor, data.project)
    if project.is_archived:
        raise _unprocessable("this project is archived")
    requester = await get_user(session, data.requester_id) if data.requester_id else actor
    assignee = await _get_assignee(session, data.assignee_id)
    team = await _get_team(session, data.team_id)
    now = datetime.now(UTC)
    ticket = Ticket(
        project=project,
        number=await take_ticket_number(session, project),
        title=data.title,
        description=data.description,
        type=data.type,
        status=Status.NEW,
        priority=data.priority,
        requester=requester,
        assignee=assignee,
        team=team,
        customer_org=requester.customer_org,
        version=1,
        created_at=now,
        updated_at=now,
        resolved_at=None,
    )
    session.add(ticket)
    await session.flush()
    session.add(HistoryEntry(ticket_id=ticket.id, actor=actor, changes=[], created_at=now))
    await publish_change(session, ticket)
    return ticket


def _describe(value: Any) -> tuple[str | None, str | None]:
    """How a value is recorded in the history: its text and, for people and teams, its ID."""
    if isinstance(value, User | Team):
        return value.name, str(value.id)
    return (value.value if isinstance(value, StrEnum) else value), None


async def update_ticket(
    session: AsyncSession, actor: User, ticket: Ticket, data: TicketUpdate
) -> None:
    """`ticket` must have been read with a lock."""
    if ticket.version != data.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "someone else changed this ticket in the meantime"
        )
    wanted: dict[str, Any] = data.model_dump(exclude_unset=True, exclude={"version"})
    # Keeping a deactivated assignee is fine. Choosing one is not.
    if "assignee_id" in wanted and (new_id := wanted.pop("assignee_id")) != ticket.assignee_id:
        wanted["assignee"] = await _get_assignee(session, new_id)
    if "team_id" in wanted:
        wanted["team"] = await _get_team(session, wanted.pop("team_id"))

    changes: list[dict[str, str | None]] = []
    for field, new in wanted.items():
        old = getattr(ticket, field)
        if old == new:
            continue
        setattr(ticket, field, new)
        (old_text, old_id), (new_text, new_id) = _describe(old), _describe(new)
        change = {"field": field, "old": old_text, "new": new_text}
        if old_id or new_id:
            change |= {"old_id": old_id, "new_id": new_id}
        changes.append(change)
    if not changes:
        return

    now = datetime.now(UTC)
    if not ticket.status.is_done:
        ticket.resolved_at = None
    elif ticket.resolved_at is None:
        ticket.resolved_at = now
    ticket.version += 1
    ticket.updated_at = now
    session.add(HistoryEntry(ticket_id=ticket.id, actor=actor, changes=changes, created_at=now))
    await publish_change(session, ticket)


def check_visibility_allowed(actor: User, visibility: Visibility) -> None:
    if visibility is not Visibility.PUBLIC and not actor.role.is_staff:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only staff can write internal notes")


async def add_comment(
    session: AsyncSession, actor: User, ticket: Ticket, data: CommentCreate
) -> Comment:
    """`ticket` must have been read with a lock."""
    check_visibility_allowed(actor, data.visibility)
    now = datetime.now(UTC)
    comment = Comment(
        ticket_id=ticket.id,
        author=actor,
        visibility=data.visibility,
        body=data.body,
        created_at=now,
    )
    session.add(comment)
    ticket.updated_at = now
    await session.flush()
    await publish_change(session, ticket)
    return comment


async def list_comments(session: AsyncSession, user: User, ticket: Ticket) -> list[Comment]:
    statement = (
        select(Comment)
        .where(Comment.ticket_id == ticket.id, visible_entries(user, Comment))
        .order_by(Comment.created_at, Comment.id)
        .options(load_person(Comment.author))
    )
    return list(await session.scalars(statement))


async def list_attachments(session: AsyncSession, user: User, ticket: Ticket) -> list[Attachment]:
    statement = (
        select(Attachment)
        .where(Attachment.ticket_id == ticket.id, visible_entries(user, Attachment))
        .order_by(Attachment.created_at, Attachment.id)
        .options(load_person(Attachment.author))
    )
    return list(await session.scalars(statement))


async def list_history(session: AsyncSession, ticket: Ticket) -> list[HistoryEntry]:
    statement = (
        select(HistoryEntry)
        .where(HistoryEntry.ticket_id == ticket.id)
        .order_by(HistoryEntry.created_at, HistoryEntry.id)
        .options(load_person(HistoryEntry.actor))
    )
    return list(await session.scalars(statement))
