import base64
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import JsonValue
from sqlalchemy import ColumnElement, and_, func, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from supportapp.core.db import contains
from supportapp.core.events import publish
from supportapp.modules.identity.models import Team, User
from supportapp.modules.identity.service import get_user
from supportapp.modules.projects.access import works_in
from supportapp.modules.projects.models import (
    CustomField,
    Priority,
    Project,
    Status,
    StatusCategory,
    TicketType,
)
from supportapp.modules.projects.service import get_project, take_ticket_number
from supportapp.modules.projects.workflow import (
    check_values,
    choose_status,
    choose_type,
    first_status,
    list_fields,
)
from supportapp.modules.tickets.access import (
    TICKET_KEY,
    load_person,
    ticket_relations,
    visible_entries,
    visible_tickets,
)
from supportapp.modules.tickets.activity import (
    BY_AUTOMATION,
    ActivityKind,
    announce,
    current_origin,
)
from supportapp.modules.tickets.mentions import check_mentions
from supportapp.modules.tickets.models import (
    Attachment,
    Comment,
    HistoryEntry,
    Level,
    Ticket,
    Visibility,
)
from supportapp.modules.tickets.schemas import (
    CommentCreate,
    TicketCreate,
    TicketFilters,
    TicketOut,
    TicketSort,
    TicketSummary,
    TicketUpdate,
    TimerOut,
)
from supportapp.modules.tickets.timers import start_timers, update_timers

SORT_COLUMNS: dict[TicketSort, InstrumentedAttribute[Any]] = {
    TicketSort.UPDATED: Ticket.updated_at,
    TicketSort.CREATED: Ticket.created_at,
    TicketSort.PRIORITY: Ticket.priority,
    TicketSort.DUE: Ticket.next_due_at,
}
CUSTOMERS_MAY_SEND = {"project", "title", "description", "custom_fields"}

# By the sum of impact and urgency, each counted from 1 to 3.
_LEVELS = {Level.LOW: 1, Level.MEDIUM: 2, Level.HIGH: 3}
_PRIORITIES = {
    2: Priority.LOW,
    3: Priority.LOW,
    4: Priority.NORMAL,
    5: Priority.HIGH,
    6: Priority.URGENT,
}


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def publish_change(session: AsyncSession, ticket: Ticket) -> None:
    await publish(session, "ticket", key=ticket.key)


def priority_for(impact: Level | None, urgency: Level | None) -> Priority | None:
    """None unless both are known."""
    if impact is None or urgency is None:
        return None
    return _PRIORITIES[_LEVELS[impact] + _LEVELS[urgency]]


# Showing


def _visible_timers(user: User, ticket: Ticket) -> list[TimerOut]:
    if not user.role.is_staff:
        return []
    return [
        TimerOut.model_validate(timer)
        for timer in ticket.timers
        if timer.target_minutes is not None
    ]


def _with_timers(user: User, ticket: Ticket) -> dict[str, Any]:
    names = TicketSummary.model_fields.keys() - {"timers"}
    return {name: getattr(ticket, name) for name in names} | {
        "timers": _visible_timers(user, ticket)
    }


def show_summary(user: User, ticket: Ticket) -> TicketSummary:
    return TicketSummary.model_validate(_with_timers(user, ticket), from_attributes=True)


async def show_ticket(session: AsyncSession, user: User, ticket: Ticket) -> TicketOut:
    """Leaves out what this user is not meant to see."""
    fields = await list_fields(session, ticket.project_id, customer=not user.role.is_staff)
    is_staff = user.role.is_staff
    return TicketOut.model_validate(
        _with_timers(user, ticket)
        | {
            "description": ticket.description,
            "impact": ticket.impact if is_staff else None,
            "urgency": ticket.urgency if is_staff else None,
            "resolved_at": ticket.resolved_at,
            "version": ticket.version,
            "custom_fields": {
                field.id: ticket.custom_fields[str(field.id)]
                for field in fields
                if str(field.id) in ticket.custom_fields
            },
        },
        from_attributes=True,
    )


# Listing


def _encode_cursor(sort: TicketSort, ticket: Ticket) -> str:
    value = getattr(ticket, SORT_COLUMNS[sort].key)
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    return base64.urlsafe_b64encode(json.dumps([text, str(ticket.id)]).encode()).decode()


def _after_cursor(sort: TicketSort, cursor: str) -> ColumnElement[bool]:
    try:
        text, ticket_id = json.loads(base64.urlsafe_b64decode(cursor))
        value: Any
        if sort is TicketSort.PRIORITY:
            value = Priority(text)
        elif sort is TicketSort.DUE and text == "None":
            value = None
        else:
            value = datetime.fromisoformat(text)
        last_id = UUID(ticket_id)
    except (ValueError, TypeError, AttributeError) as error:
        raise _unprocessable("invalid cursor") from error
    column = SORT_COLUMNS[sort]
    if value is None:
        return and_(column.is_(None), Ticket.id > last_id)
    position = tuple_(column, Ticket.id)
    last = tuple_(literal(value, column.type), literal(last_id, Ticket.id.type))
    if sort is TicketSort.DUE:
        return or_(position > last, column.is_(None))
    return position < last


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
    # Tickets without a due time come last.
    order = (column, Ticket.id) if sort is TicketSort.DUE else (column.desc(), Ticket.id.desc())
    statement = (
        select(Ticket)
        .where(visible_tickets(user))
        .order_by(*order)
        .limit(limit + 1)
        .options(*ticket_relations())
    )
    if filters.project:
        project = await get_project(session, user, filters.project)
        statement = statement.where(Ticket.project_id == project.id)
    if filters.status:
        statement = statement.where(Ticket.status_category.in_(filters.status))
    if filters.type:
        statement = statement.where(Ticket.type_id == filters.type)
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


async def _get_assignee(
    session: AsyncSession, project: Project, user_id: UUID | None
) -> User | None:
    if user_id is None:
        return None
    user = await session.scalar(
        select(User).where(User.id == user_id, User.is_active, works_in(project.id))
    )
    if user is None:
        raise _unprocessable("tickets can only be assigned to active staff of the project")
    return user


async def _get_team(session: AsyncSession, team_id: UUID | None) -> Team | None:
    if team_id is None:
        return None
    team = await session.get(Team, team_id)
    if team is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such team")
    return team


async def create_ticket(session: AsyncSession, actor: User, data: TicketCreate) -> Ticket:
    is_staff = actor.role.is_staff
    if not is_staff and not data.model_fields_set <= CUSTOMERS_MAY_SEND:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only staff can set these fields")
    project = await get_project(session, actor, data.project)
    return await open_ticket(
        session,
        actor,
        project,
        title=data.title,
        description=data.description,
        type_id=data.type_id,
        impact=data.impact,
        urgency=data.urgency,
        priority=data.priority,
        form=await list_fields(session, project.id, customer=not is_staff),
        values=data.custom_fields,
        requester=await get_user(session, data.requester_id) if data.requester_id else actor,
        assignee_id=data.assignee_id,
        team_id=data.team_id,
    )


async def open_ticket(
    session: AsyncSession,
    actor: User,
    project: Project,
    *,
    title: str,
    description: str,
    type_id: UUID | None,
    priority: Priority,
    form: list[CustomField],
    values: Mapping[UUID, JsonValue],
    requester: User,
    impact: Level | None = None,
    urgency: Level | None = None,
    assignee_id: UUID | None = None,
    team_id: UUID | None = None,
) -> Ticket:
    """Does not check whether the actor may choose these values. `form` is the custom fields
    that the actor was asked for. Give none for a ticket that comes without a form."""
    if project.is_archived:
        raise _unprocessable("this project is archived")
    checked = check_values(form, values, complete=True)
    first = await first_status(session, project.id, StatusCategory.NEW)
    kind = await choose_type(session, project.id, type_id)
    assignee = await _get_assignee(session, project, assignee_id)
    team = await _get_team(session, team_id)
    now = datetime.now(UTC)
    ticket = Ticket(
        project_id=project.id,
        project=project,
        number=await take_ticket_number(session, project),
        title=title,
        description=description,
        type=kind,
        status=first,
        status_category=first.category,
        impact=impact,
        urgency=urgency,
        priority=priority_for(impact, urgency) or priority,
        custom_fields={str(field.id): v for field, v in checked.items() if v is not None},
        requester=requester,
        assignee=assignee,
        team=team,
        customer_org_id=requester.customer_org_id,
        customer_org=requester.customer_org,
        version=1,
        created_at=now,
        updated_at=now,
        category_since=now,
        last_activity_at=now,
        resolved_at=None,
        next_due_at=None,
    )
    await start_timers(session, ticket, now)
    session.add(ticket)
    await session.flush()
    entry = HistoryEntry(ticket_id=ticket.id, actor=actor, changes=[], created_at=now)
    await announce(session, ActivityKind.CREATED, ticket, actor, entry)
    await publish_change(session, ticket)
    return ticket


def _describe(value: Any) -> tuple[str | None, str | None]:
    """How a value is recorded in the history: its text and, for things that can be renamed, its
    ID."""
    if isinstance(value, User | Team | Status | TicketType):
        return value.name, str(value.id)
    if isinstance(value, StrEnum):
        return value.value, None
    return (None if value is None else str(value)), None


def _change(field: str, old: Any, new: Any) -> dict[str, str | None]:
    (old_text, old_id), (new_text, new_id) = _describe(old), _describe(new)
    change = {"field": field, "old": old_text, "new": new_text}
    if old_id or new_id:
        change |= {"old_id": old_id, "new_id": new_id}
    return change


def _touch(session: AsyncSession, ticket: Ticket, now: datetime) -> None:
    ticket.updated_at = now
    if current_origin(session) != BY_AUTOMATION:
        ticket.last_activity_at = now


async def _apply(
    session: AsyncSession,
    actor: User,
    ticket: Ticket,
    wanted: dict[str, Any],
    changes: list[dict[str, str | None]],
) -> None:
    """Change a locked ticket and everything that depends on it, and record it. `changes` are
    ones that the caller has made itself."""
    for field, new in wanted.items():
        old = getattr(ticket, field)
        if old != new:
            setattr(ticket, field, new)
            changes.append(_change(field, old, new))
    if not changes:
        return

    now = datetime.now(UTC)
    if ticket.status_category is not ticket.status.category:
        ticket.status_category = ticket.status.category
        ticket.category_since = now
    if not ticket.status_category.is_done:
        ticket.resolved_at = None
    elif ticket.resolved_at is None:
        ticket.resolved_at = now
    changed = {change["field"] for change in changes}
    if changed & {"status", "priority"}:
        await update_timers(session, ticket, now, priority_changed="priority" in changed)
    ticket.version += 1
    _touch(session, ticket, now)
    entry = HistoryEntry(ticket_id=ticket.id, actor=actor, changes=changes, created_at=now)
    await announce(session, ActivityKind.CHANGED, ticket, actor, entry)
    await publish_change(session, ticket)


async def update_ticket(
    session: AsyncSession, actor: User, ticket: Ticket, data: TicketUpdate
) -> None:
    """`ticket` must have been read with a lock."""
    if ticket.version != data.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "someone else changed this ticket in the meantime"
        )
    project = ticket.project
    wanted: dict[str, Any] = {
        field: getattr(data, field)
        for field in TicketUpdate.model_fields
        if field in data.model_fields_set and field != "version"
    }
    # Keeping a deactivated assignee is fine. Choosing one is not.
    if "assignee_id" in wanted and (new_id := wanted.pop("assignee_id")) != ticket.assignee_id:
        wanted["assignee"] = await _get_assignee(session, project, new_id)
    if "team_id" in wanted:
        wanted["team"] = await _get_team(session, wanted.pop("team_id"))
    if "type_id" in wanted:
        wanted["type"] = await choose_type(session, project.id, wanted.pop("type_id"))
    if "status_id" in wanted:
        wanted["status"] = await choose_status(
            session, actor, project, ticket.status, wanted.pop("status_id")
        )
    determined = priority_for(
        wanted.get("impact", ticket.impact), wanted.get("urgency", ticket.urgency)
    )
    if determined:
        if wanted.get("priority", determined) is determined:
            wanted["priority"] = determined
        elif actor.is_system and not wanted.keys() & {"impact", "urgency"}:
            # Automation and other systems know only the priority. It would contradict these two.
            wanted |= {"impact": None, "urgency": None}
        else:
            raise _unprocessable("impact and urgency determine the priority of this ticket")

    changes: list[dict[str, str | None]] = []
    if values := wanted.pop("custom_fields", None):
        fields = await list_fields(session, project.id)
        stored = dict(ticket.custom_fields)
        for field, new in check_values(fields, values, complete=False).items():
            old = stored.pop(str(field.id), None)
            if new is not None:
                stored[str(field.id)] = new
            if old != new:
                changes.append(_change(f"custom:{field.name}", old, new))
        ticket.custom_fields = stored
    await _apply(session, actor, ticket, wanted, changes)


def check_entry_allowed(actor: User, ticket: Ticket, visibility: Visibility) -> None:
    """Whether the actor may add a comment or file."""
    if actor.role.is_staff:
        return
    if visibility is not Visibility.PUBLIC:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only staff can write internal notes")
    if ticket.status_category is StatusCategory.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, "this ticket is closed")


async def after_entry(
    session: AsyncSession,
    actor: User,
    ticket: Ticket,
    visibility: Visibility,
    now: datetime,
    *,
    answers: bool = True,
) -> None:
    """What a new comment or file means for its ticket, which must have been read with a lock.
    `answers` is false if it only comes through staff, but was written by a customer."""
    _touch(session, ticket, now)
    if not actor.role.is_staff:
        if ticket.status_category in (StatusCategory.WAITING, StatusCategory.RESOLVED):
            reopened = await first_status(session, ticket.project_id, StatusCategory.OPEN)
            await _apply(session, actor, ticket, {"status": reopened}, [])
            return  # This has announced the change.
    elif (
        answers
        and visibility is Visibility.PUBLIC
        and actor.id != ticket.requester_id
        and current_origin(session) != BY_AUTOMATION  # An automatic reply answers nothing.
    ):
        await update_timers(session, ticket, now, responded=True)
    await publish_change(session, ticket)


async def add_comment(
    session: AsyncSession,
    actor: User,
    ticket: Ticket,
    data: CommentCreate,
    *,
    author: User | None = None,
    author_name: str | None = None,
    answers: bool = True,
) -> Comment:
    """`ticket` must have been read with a lock. `author` is who wrote it, if the actor only
    brings it. See `after_entry` for `answers`."""
    check_entry_allowed(actor, ticket, data.visibility)
    body = await check_mentions(session, actor, ticket, data.visibility, data.body)
    now = datetime.now(UTC)
    comment = Comment(
        ticket_id=ticket.id,
        author=author or actor,
        author_name=author_name,
        visibility=data.visibility,
        body=body,
        created_at=now,
    )
    await announce(session, ActivityKind.COMMENTED, ticket, actor, comment, answers=answers)
    await after_entry(session, actor, ticket, data.visibility, now, answers=answers)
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
