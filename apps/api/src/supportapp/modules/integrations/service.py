"""Connections, project links, and what administrators and staff do about linked tickets."""

import json
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import ColumnElement, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, joinedload, selectinload

from supportapp.core.config import get_settings
from supportapp.core.db import conflict_if_duplicate, conflict_if_in_use, contains
from supportapp.core.secrets import SecretUnreadableError, decrypt
from supportapp.modules.identity.models import User
from supportapp.modules.identity.schemas import Ref
from supportapp.modules.identity.service import get_user
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.connectors import (
    AnyConnector,
    available,
    pack_config,
    secret_fields,
    unpack_config,
)
from supportapp.modules.integrations.incoming import BEGINNING
from supportapp.modules.integrations.log import record
from supportapp.modules.integrations.models import (
    Connection,
    ExternalAttachment,
    ExternalComment,
    ExternalLink,
    ExternalPerson,
    ImportMode,
    LinkState,
    LogLevel,
    PauseReason,
    ProjectLink,
    Review,
    SyncConflict,
    SyncLog,
)
from supportapp.modules.integrations.queue import wake_poll, wake_ticket
from supportapp.modules.integrations.schemas import (
    ConflictChoice,
    ConflictOut,
    ConnectionCreate,
    ConnectionOut,
    ConnectionUpdate,
    ConnectorOut,
    Health,
    ImportProgress,
    IssueOut,
    IssuesOut,
    LogOut,
    LogPage,
    PersonOut,
    ProjectLinkCreate,
    ProjectLinkOut,
    ProjectLinkUpdate,
    ProjectRef,
    TicketConflictOut,
    TicketLinkOut,
)
from supportapp.modules.projects.service import get_project
from supportapp.modules.tickets.models import Ticket

MAX_ISSUES = 200
MAX_PEOPLE = 200
_ENDED = [Review.DETACHED, Review.DUPLICATE]
_is_linked = or_(ExternalLink.review.is_(None), ExternalLink.review != Review.DETACHED)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"no such {what}")


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


# Connections


def list_connectors() -> list[ConnectorOut]:
    return [
        ConnectorOut(
            kind=kind,
            name=connector.name,
            config_schema=connector.config_model.model_json_schema(),
            secret_fields=sorted(secret_fields(connector)),
            webhooks=connector.capabilities.webhooks,
            webhook_help=connector.webhook_help,
            internal_comments=connector.capabilities.internal_comments,
            attachments=connector.capabilities.attachments,
        )
        for kind, connector in sorted(available().items(), key=lambda item: item[1].name)
    ]


def _get_connector(kind: str) -> type[AnyConnector]:
    connector = available().get(kind)
    if connector is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "this connector is not installed"
        )
    return connector


def _pack(connector: type[AnyConnector], values: dict[str, Any]) -> str:
    try:
        return pack_config(connector.config_model.model_validate(values))
    except ValidationError as error:
        # Without the values, which can be secret.
        problems = []
        for item in error.errors(include_input=False, include_url=False, include_context=False):
            name = str(item["loc"][0]) if item["loc"] else ""
            known = connector.config_model.model_fields.get(name)
            title = known.title if known and known.title else name
            text = item["msg"].removeprefix("Value error, ")
            problems.append(f"{title}: {text}" if title else text)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(problems)) from error


async def get_connection(
    session: AsyncSession, connection_id: UUID, *, lock: bool = False
) -> Connection:
    statement = select(Connection).where(Connection.id == connection_id)
    if lock:
        statement = statement.with_for_update()
    connection = await session.scalar(statement)
    if connection is None:
        raise _not_found("connection")
    return connection


async def create_connection(session: AsyncSession, data: ConnectionCreate) -> Connection:
    connector = _get_connector(data.kind)
    connection = Connection(
        kind=data.kind,
        name=data.name,
        config=_pack(connector, data.config),
        created_at=clock.now(),
    )
    async with conflict_if_duplicate(session, "another connection has this name"):
        session.add(connection)
    return connection


async def update_connection(
    session: AsyncSession, connection: Connection, data: ConnectionUpdate
) -> None:
    """`connection` must have been read with a lock."""
    if "config" in data.model_fields_set:
        connection.config = _merge_config(connection, data)
    if "paused" in data.model_fields_set and data.paused is not connection.is_paused:
        connection.pause_reason = PauseReason.PERSON if data.paused else None
        connection.blocked_until = None
        record(session, connection.id, "Paused" if data.paused else "Continued")
    if "name" in data.model_fields_set:
        async with conflict_if_duplicate(session, "another connection has this name"):
            connection.name = data.name


def _merge_config(connection: Connection, data: ConnectionUpdate) -> str:
    connector = _get_connector(connection.kind)
    secrets = secret_fields(connector)
    try:
        old = unpack_config(connection)
    except SecretUnreadableError:
        old = {}
    values = {name: value for name, value in data.config.items() if value not in (None, "")}
    kept = {
        name
        for name in secrets
        if old.get(name) and name not in values and name not in data.clear_secrets
    }
    packed = _pack(connector, values | {name: old[name] for name in kept})
    new = json.loads(decrypt(packed))
    is_moved = any(
        isinstance(old.get(name) or new.get(name), str)
        and (old.get(name) or None) != (new.get(name) or None)
        for name in (old.keys() | new.keys()) - secrets
    )
    if kept and is_moved:
        raise _conflict("enter the secrets again, because another setting has changed")
    return packed


async def delete_connection(session: AsyncSession, connection: Connection) -> None:
    """Only if it was never used. Otherwise a later connection to the same system would copy
    everything again."""
    async with conflict_if_in_use(session, "this connection has been used, so it can only pause"):
        drafts = delete(ProjectLink).where(
            ProjectLink.connection_id == connection.id, ProjectLink.state == LinkState.DRAFT
        )
        await session.execute(drafts)
        await session.execute(delete(Connection).where(Connection.id == connection.id))


def _health(connection: Connection) -> Health:
    if connection.is_paused:
        return Health.PAUSED
    if connection.blocked_until and connection.blocked_until > clock.now():
        return Health.LIMITED
    success, error = connection.last_success_at, connection.last_error_at
    if error and (success is None or success < error):
        return Health.DEGRADED
    return Health.OK if success else Health.UNUSED


def webhook_url(connection_id: UUID) -> str:
    path = f"/api/v1/integrations/connections/{connection_id}/webhook"
    return f"{get_settings().public_url}{path}"


def _has_issue() -> ColumnElement[bool]:
    return or_(
        ExternalLink.error.is_not(None),
        ExternalLink.problems != {},
        ExternalLink.review.in_([Review.DELETED, Review.MOVED, Review.DUPLICATE]),
        exists().where(
            ExternalComment.external_link_id == ExternalLink.id, ExternalComment.error.is_not(None)
        ),
        exists().where(
            ExternalAttachment.external_link_id == ExternalLink.id,
            ExternalAttachment.error.is_not(None),
        ),
    )


async def show_connections(
    session: AsyncSession, connections: Iterable[Connection]
) -> list[ConnectionOut]:
    connections = list(connections)
    ids = [connection.id for connection in connections]
    links = await session.scalars(
        select(ProjectLink)
        .where(ProjectLink.connection_id.in_(ids))
        .order_by(ProjectLink.id)
        .options(joinedload(ProjectLink.project))
    )
    links_out = await show_links(session, links)
    counts = {
        row.connection_id: row
        for row in await session.execute(
            select(
                ExternalLink.connection_id,
                func.count().filter(ExternalLink.due_at.is_not(None)).label("waiting"),
                func.count().filter(_has_issue()).label("problems"),
            )
            .where(ExternalLink.connection_id.in_(ids))
            .group_by(ExternalLink.connection_id)
        )
    }
    conflict_counts = await session.execute(
        select(ExternalLink.connection_id, func.count())
        .join(SyncConflict, SyncConflict.external_link_id == ExternalLink.id)
        .where(ExternalLink.connection_id.in_(ids))
        .group_by(ExternalLink.connection_id)
    )
    conflicts = {row[0]: row[1] for row in conflict_counts}
    result = []
    for connection in connections:
        connector = available().get(connection.kind)
        secrets = secret_fields(connector) if connector else set()
        try:
            config = unpack_config(connection) if connector else {}
        except SecretUnreadableError:
            config = {}
        count = counts.get(connection.id)
        result.append(
            ConnectionOut(
                id=connection.id,
                kind=connection.kind,
                connector=connector.name if connector else connection.kind,
                name=connection.name,
                config={name: value for name, value in config.items() if name not in secrets},
                stored_secrets=sorted(name for name in secrets if config.get(name)),
                webhook_url=(
                    webhook_url(connection.id)
                    if connector and connector.capabilities.webhooks
                    else None
                ),
                health=_health(connection),
                pause_reason=connection.pause_reason,
                blocked_until=connection.blocked_until,
                last_success_at=connection.last_success_at,
                last_error_at=connection.last_error_at,
                last_error=connection.last_error,
                waiting=count.waiting if count else 0,
                problems=count.problems if count else 0,
                conflicts=conflicts.get(connection.id, 0),
                links=[link for link in links_out if link.connection_id == connection.id],
            )
        )
    return result


async def list_connections(session: AsyncSession) -> list[ConnectionOut]:
    return await show_connections(
        session, await session.scalars(select(Connection).order_by(Connection.name))
    )


async def show_connection(session: AsyncSession, connection: Connection) -> ConnectionOut:
    return (await show_connections(session, [connection]))[0]


# Project links


async def get_link(session: AsyncSession, link_id: UUID, *, lock: bool = False) -> ProjectLink:
    """With its connection, project and mappings."""
    statement = (
        select(ProjectLink)
        .where(ProjectLink.id == link_id)
        .options(
            joinedload(ProjectLink.connection),
            joinedload(ProjectLink.project),
            selectinload(ProjectLink.mappings),
        )
    )
    if lock:
        statement = statement.with_for_update(of=ProjectLink)
    link = await session.scalar(statement)
    if link is None:
        raise _not_found("link")
    return link


async def show_links(session: AsyncSession, links: Iterable[ProjectLink]) -> list[ProjectLinkOut]:
    """With their projects."""
    links = list(links)
    counts = {
        row.project_link_id: row
        for row in await session.execute(
            select(
                ExternalLink.project_link_id,
                func.count().label("found"),
                func.count()
                .filter(ExternalLink.ticket_id.is_(None), ExternalLink.due_at.is_not(None))
                .label("waiting"),
            )
            .where(
                ExternalLink.project_link_id.in_([link.id for link in links]),
                ExternalLink.remote_id.is_not(None),
            )
            .group_by(ExternalLink.project_link_id)
        )
    }
    result = []
    for link in links:
        count = counts.get(link.id)
        progress = ImportProgress(
            is_listed=link.listed_at is not None,
            found=count.found if count else 0,
            waiting=count.waiting if count else 0,
        )
        values = {
            name: getattr(link, name)
            for name in ProjectLinkOut.model_fields.keys() - {"progress", "project"}
        }
        project = ProjectRef.model_validate(link.project)
        result.append(ProjectLinkOut(**values, project=project, progress=progress))
    return result


async def show_link(session: AsyncSession, link: ProjectLink) -> ProjectLinkOut:
    return (await show_links(session, [link]))[0]


_LINK_TAKEN = (
    "this part of the other system is already linked, or new tickets of this project already go "
    "to another part of it"
)


async def create_link(
    session: AsyncSession, user: User, connection: Connection, data: ProjectLinkCreate
) -> ProjectLink:
    project = await get_project(session, user, data.project)
    link = ProjectLink(
        connection_id=connection.id,
        connection=connection,
        remote_scope=data.remote_scope,
        remote_name=data.remote_name,
        project=project,
        project_id=project.id,
        direction=data.direction,
        state=LinkState.DRAFT,
        sync_comments=True,
        sync_attachments=True,
        send_internal=False,
        poll_minutes=5,
        import_mode=ImportMode.NEW,
        remote_fields=[],
        mappings=[],
    )
    async with conflict_if_duplicate(session, _LINK_TAKEN):
        session.add(link)
    return link


async def update_link(session: AsyncSession, link: ProjectLink, data: ProjectLinkUpdate) -> None:
    """`link` must have been read with a lock."""
    sent = data.model_fields_set
    now = clock.now()
    is_started = link.state is not LinkState.DRAFT
    if "paused" in sent and is_started:
        wanted = LinkState.PAUSED if data.paused else LinkState.ACTIVE
        if wanted is not link.state:
            link.state = wanted
            link.poll_at = now
            message = f"{link.remote_name}: {'paused' if data.paused else 'continued'}"
            record(session, link.connection_id, message)
    if "send_internal" in sent and data.send_internal and not link.send_internal:
        connector = available().get(link.connection.kind)
        if connector is None or not connector.capabilities.internal_comments:
            raise _conflict("the other system has no internal notes")
        # Whoever wrote an earlier note relied on it staying here.
        link.internal_since = now
        message = f"{link.remote_name}: internal notes are sent from now on"
        record(session, link.connection_id, message, level=LogLevel.WARNING)
    if "direction" in sent and is_started:
        if data.direction.outgoing and not link.direction.outgoing:
            link.outgoing_since = now
        if data.direction.incoming and not link.direction.incoming:
            link.poll_at = now
            if link.cursor is None:
                link.cursor = now  # Not everything since the beginning.
    async with conflict_if_duplicate(session, _LINK_TAKEN):
        for name in sent - {"paused"}:
            setattr(link, name, getattr(data, name))


async def start_link(session: AsyncSession, link: ProjectLink, mode: ImportMode) -> None:
    """`link` must have been read with a lock."""
    if link.state is not LinkState.DRAFT:
        raise _conflict("this link has been started already")
    if not link.mappings:
        raise _conflict("first choose which fields belong together")
    now = clock.now()
    link.state = LinkState.ACTIVE
    link.import_mode = mode
    link.started_at = now
    link.cursor = now if mode is ImportMode.NEW else BEGINNING
    link.poll_at = now
    link.outgoing_since = now if link.direction.outgoing else None
    if link.send_internal:
        link.internal_since = now
    record(session, link.connection_id, f"{link.remote_name}: started")
    if link.direction.incoming:
        await session.flush()
        await wake_poll(session, link.id)


async def delete_link(session: AsyncSession, link: ProjectLink) -> None:
    if link.state is not LinkState.DRAFT:
        raise _conflict("this link has been started, so it can only pause")
    await session.delete(link)


# Linked tickets


def _problems(link: ExternalLink) -> list[str]:
    """Apart from its comments and files."""
    texts = [problem["text"] for problem in link.problems.values()]
    return [link.error, *texts] if link.error else texts


async def _entry_problems(
    session: AsyncSession, links: Iterable[ExternalLink]
) -> dict[UUID, list[str]]:
    result: dict[UUID, list[str]] = {}
    ids = [link.id for link in links]
    for model, text in (
        (ExternalComment, "A comment was refused"),
        (ExternalAttachment, "A file"),
    ):
        rows = await session.execute(
            select(model.external_link_id, model.error)
            .where(model.external_link_id.in_(ids), model.error.is_not(None))
            .order_by(model.id)
        )
        for link_id, error in rows:
            result.setdefault(link_id, []).append(f"{text}: {error}")
    return result


async def list_ticket_links(session: AsyncSession, ticket: Ticket) -> list[TicketLinkOut]:
    links = list(
        await session.scalars(
            select(ExternalLink)
            .where(
                ExternalLink.ticket_id == ticket.id,
                _is_linked,
            )
            .order_by(ExternalLink.id)
            .options(
                joinedload(ExternalLink.connection),
                joinedload(ExternalLink.project_link),
                selectinload(ExternalLink.conflicts),
            )
        )
    )
    entries = await _entry_problems(session, links)
    result = []
    for link in links:
        connector = available().get(link.connection.kind)
        is_active = link.project_link is not None and link.project_link.state is LinkState.ACTIVE
        result.append(
            TicketLinkOut(
                id=link.id,
                connection=link.connection.name,
                connector=connector.name if connector else link.connection.kind,
                remote_key=link.remote_key,
                remote_url=link.remote_url,
                remote_requester=link.remote_requester,
                last_synced_at=link.last_synced_at,
                is_waiting=link.due_at is not None,
                is_paused=link.connection.is_paused or not is_active,
                review=link.review,
                problems=[*_problems(link), *entries.get(link.id, [])],
                conflicts=[ConflictOut.model_validate(row) for row in link.conflicts],
            )
        )
    return result


async def get_external_link(
    session: AsyncSession, link_id: UUID, ticket: Ticket | None = None
) -> ExternalLink:
    """Locked. With `ticket`, only if it belongs to that one."""
    statement = select(ExternalLink).where(ExternalLink.id == link_id).with_for_update()
    if ticket is not None:
        statement = statement.where(ExternalLink.ticket_id == ticket.id)
    link = await session.scalar(statement)
    if link is None:
        raise _not_found("link")
    return link


async def sync_now(session: AsyncSession, link: ExternalLink) -> None:
    if link.review in _ENDED:
        raise _conflict("this link has ended")
    link.due_at = clock.now()
    link.requests += 1
    await session.flush()
    await wake_ticket(session, link.id, link.connection_id)


def _again() -> dict[str, Any]:
    """Forgets what was refused, so that it is tried again."""
    return {"problems": {}, "failures": 0, "error": None}


async def _forget_entries(session: AsyncSession, links: ColumnElement[bool]) -> None:
    ids = select(ExternalLink.id).where(links)
    for model in (ExternalComment, ExternalAttachment):
        await session.execute(
            delete(model)
            .where(model.external_link_id.in_(ids), model.error.is_not(None))
            .execution_options(synchronize_session=False)
        )


async def retry(session: AsyncSession, link: ExternalLink) -> None:
    """Also links a ticket again whose link was ended by a person."""
    if link.review is Review.DETACHED:
        link.review = None
    await _forget_entries(session, ExternalLink.id == link.id)
    for name, value in _again().items():
        setattr(link, name, value)
    await sync_now(session, link)


async def retry_all(session: AsyncSession, connection: Connection) -> None:
    """They are woken up within a minute."""
    affected = (
        ExternalLink.connection_id == connection.id,
        _has_issue(),
        or_(ExternalLink.review.is_(None), ExternalLink.review.not_in(_ENDED)),
    )
    ids = list(await session.scalars(select(ExternalLink.id).where(*affected)))
    await session.execute(
        update(ExternalLink)
        .where(ExternalLink.id.in_(ids))
        .values(due_at=clock.now(), requests=ExternalLink.requests + 1, **_again())
        .execution_options(synchronize_session=False)
    )
    await _forget_entries(session, ExternalLink.id.in_(ids))
    record(session, connection.id, f"Trying again: {len(ids)}")


async def detach(session: AsyncSession, link: ExternalLink) -> None:
    """End the synchronisation of one ticket. Both tickets stay."""
    link.review = Review.DETACHED
    link.due_at = link.error = None
    link.problems = {}
    await session.execute(delete(SyncConflict).where(SyncConflict.external_link_id == link.id))
    record(session, link.connection_id, "A person has ended the link", link=link)


async def list_issues(session: AsyncSession, connection_id: UUID | None) -> IssuesOut:
    conditions = [
        _has_issue(),
        _is_linked,
    ]
    if connection_id is not None:
        conditions.append(ExternalLink.connection_id == connection_id)
    total = await session.scalar(select(func.count()).select_from(ExternalLink).where(*conditions))
    links = list(
        await session.scalars(
            select(ExternalLink)
            .where(*conditions)
            .order_by(ExternalLink.id.desc())
            .limit(MAX_ISSUES)
            .options(
                joinedload(ExternalLink.connection),
                joinedload(ExternalLink.ticket).joinedload(Ticket.project),
            )
        )
    )
    entries = await _entry_problems(session, links)
    return IssuesOut(
        total=total or 0,
        items=[
            IssueOut(
                id=link.id,
                connection=Ref.model_validate(link.connection),
                ticket_key=link.ticket.key if link.ticket else None,
                remote_key=link.remote_key or link.remote_id,
                remote_url=link.remote_url,
                review=link.review,
                problems=[*_problems(link), *entries.get(link.id, [])],
                retry_at=link.due_at,
            )
            for link in links
        ],
    )


# Conflicts


async def list_conflicts(
    session: AsyncSession, connection_id: UUID | None
) -> list[TicketConflictOut]:
    statement = (
        select(SyncConflict)
        .join(SyncConflict.external_link)
        .order_by(SyncConflict.created_at)
        .limit(MAX_ISSUES)
        .options(
            contains_eager(SyncConflict.external_link).options(
                joinedload(ExternalLink.connection),
                joinedload(ExternalLink.ticket).joinedload(Ticket.project),
            )
        )
    )
    if connection_id is not None:
        statement = statement.where(ExternalLink.connection_id == connection_id)
    return [
        TicketConflictOut(
            **ConflictOut.model_validate(row).model_dump(),
            ticket_key=row.external_link.ticket.key if row.external_link.ticket else "",
            remote_key=row.external_link.remote_key,
            connection=row.external_link.connection.name,
        )
        for row in await session.scalars(statement)
    ]


async def choose_side(
    session: AsyncSession, ticket: Ticket, conflict_id: UUID, data: ConflictChoice
) -> None:
    link_id = await session.scalar(
        select(SyncConflict.external_link_id).where(SyncConflict.id == conflict_id)
    )
    if link_id is None:
        raise _not_found("conflict")
    link = await get_external_link(session, link_id, ticket)
    # Only now, because the synchronisation changes it while it holds the link.
    conflict = await session.scalar(
        select(SyncConflict)
        .where(SyncConflict.id == conflict_id)
        .execution_options(populate_existing=True)
    )
    if conflict is None:
        raise _not_found("conflict")
    if conflict.revision != data.revision:
        raise _conflict("one of the values has changed in the meantime")
    conflict.choice = data.side
    link.problems = {
        name: problem for name, problem in link.problems.items() if name != conflict.local_field
    }
    await sync_now(session, link)


# Log and people


async def list_log(
    session: AsyncSession,
    *,
    connection_id: UUID | None,
    level: LogLevel | None,
    key: str,
    cursor: UUID | None,
    limit: int,
) -> LogPage:
    statement = select(SyncLog).order_by(SyncLog.id.desc()).limit(limit + 1)
    if connection_id is not None:
        statement = statement.where(SyncLog.connection_id == connection_id)
    if level is not None:
        statement = statement.where(SyncLog.level == level)
    if key:
        statement = statement.where(
            or_(SyncLog.ticket_key == key.upper(), func.upper(SyncLog.remote_key) == key.upper())
        )
    if cursor is not None:
        statement = statement.where(SyncLog.id < cursor)
    rows = list(await session.scalars(statement))
    return LogPage(
        items=[LogOut.model_validate(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


async def list_people(session: AsyncSession, connection: Connection, q: str) -> list[PersonOut]:
    statement = (
        select(ExternalPerson)
        .where(ExternalPerson.connection_id == connection.id)
        .order_by(ExternalPerson.name, ExternalPerson.id)
        .limit(MAX_PEOPLE)
        .options(joinedload(ExternalPerson.user).lazyload(User.customer_org))
    )
    if q:
        statement = statement.where(
            or_(
                ExternalPerson.name.ilike(contains(q)),
                ExternalPerson.email.ilike(contains(q)),
            )
        )
    people = list(await session.scalars(statement))
    found = await session.scalars(
        select(User).where(
            User.email.in_([person.email for person in people if person.email]), ~User.is_system
        )
    )
    by_email = {user.email: user for user in found}
    result = []
    for person in people:
        user = person.user or by_email.get(person.email or "")
        result.append(
            PersonOut(
                id=person.id,
                name=person.name,
                email=person.email,
                user=Ref.model_validate(user) if user else None,
                is_chosen=person.user is not None,
            )
        )
    return result


async def choose_user(session: AsyncSession, person_id: UUID, user_id: UUID | None) -> None:
    """For what happens from now on."""
    person = await session.get(ExternalPerson, person_id)
    if person is None:
        raise _not_found("person")
    person.user_id = (await get_user(session, user_id)).id if user_id else None
