"""Notices changes in other systems, through webhooks and by asking regularly.

Both only mark tickets as due. What has changed is read when the ticket is synchronised, so it does
not matter if a webhook is repeated, late or missing.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import structlog
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.db import transaction
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.connectors import AnyConnector, open_connector
from supportapp.modules.integrations.log import record
from supportapp.modules.integrations.models import (
    Connection,
    ExternalLink,
    ImportMode,
    LinkState,
    ProjectLink,
    Review,
)
from supportapp.modules.integrations.queue import wake_ticket
from supportapp.modules.integrations.run import call, connection_failed, connection_worked
from supportapp_connectors import (
    Changed,
    ConnectorError,
    InvalidWebhook,
    RateLimited,
    WebhookEvent,
)

log = structlog.stdlib.get_logger(__name__)

OVERLAP = timedelta(minutes=10)
"""Asked for again each time, because some systems find changes only after a while, and changes
that took long to save can have an older time."""
SAME_TIME = timedelta(minutes=1)
"""Some systems store times without seconds. Two changes within this can have the same one."""
BEGINNING = datetime(2000, 1, 1, tzinfo=UTC)
MAX_PAGES = 10_000
WAKE_AT_ONCE = 50
BATCH = 100


async def note_changes(
    session: AsyncSession,
    connection_id: UUID,
    changes: Iterable[tuple[str, datetime | None]],
    *,
    project_link_id: UUID | None = None,
    is_bulk: bool = False,
) -> list[UUID]:
    """Mark remote tickets as due, by ID and time of the change. A time that is already dealt with
    is ignored. Returns the links that are now due."""
    now = clock.now()
    due = []
    # Sorted, so that two of these cannot wait for each other.
    for remote_id, updated_at in sorted({item[0]: item for item in changes}.values()):
        if not remote_id or len(remote_id) > 255:
            continue
        is_settled = and_(
            ExternalLink.remote_updated_at == updated_at,
            ExternalLink.read_at >= ExternalLink.remote_updated_seen_at + SAME_TIME,
        )
        link_id = await session.scalar(
            insert(ExternalLink)
            .values(
                id=uuid7(),
                connection_id=connection_id,
                project_link_id=project_link_id,
                remote_id=remote_id,
                bases={},
                sending={},
                problems={},
                create_attempts=0,
                failures=0,
                requests=1,
                due_at=now,
                is_bulk=is_bulk,
                first_seen_at=now,
            )
            .on_conflict_do_update(
                index_elements=[ExternalLink.connection_id, ExternalLink.remote_id],
                set_={
                    "due_at": now,
                    "requests": ExternalLink.requests + 1,
                    "project_link_id": func.coalesce(ExternalLink.project_link_id, project_link_id),
                },
                where=and_(
                    or_(
                        ExternalLink.review.is_(None),
                        ExternalLink.review.not_in([Review.DETACHED, Review.DUPLICATE]),
                    ),
                    not_(func.coalesce(is_settled, False)),
                ),
            )
            .returning(ExternalLink.id)
        )
        if link_id is not None:
            due.append(link_id)
    return due


# Webhooks


async def read_webhook(
    connection_id: UUID, headers: dict[str, str], body: bytes
) -> list[WebhookEvent] | None:
    """None if it is not genuine, or there is no such connection."""
    async with transaction() as session:
        connection = await session.get(Connection, connection_id)
    if connection is None:
        return None
    try:
        async with open_connector(connection) as connector:
            return connector.parse_webhook(headers, body)
    except InvalidWebhook, NotImplementedError:
        return None
    except ConnectorError as error:  # Its settings cannot be read. The connection is paused then.
        async with transaction() as session:
            await connection_failed(session, connection_id, error)
    except Exception:
        log.exception("webhook_cannot_be_read", connection_id=str(connection_id))
    return None


async def accept_webhook(
    session: AsyncSession, connection_id: UUID, events: list[WebhookEvent]
) -> None:
    """Also while the connection is paused. What to do then waits until it continues. A deletion is
    treated like a change, because only the remote system knows the truth."""
    changes: list[tuple[str, datetime | None]] = [(event.ticket_id, None) for event in events]
    for link_id in await note_changes(session, connection_id, changes):
        await wake_ticket(session, link_id, connection_id)


# Asking regularly


async def poll(project_link_id: UUID) -> None:
    async with transaction() as session:
        project_link = await session.scalar(
            select(ProjectLink)
            .where(ProjectLink.id == project_link_id)
            .options(joinedload(ProjectLink.connection))
        )
    if project_link is None:
        return
    connection = project_link.connection
    if (
        project_link.state is not LinkState.ACTIVE
        or not project_link.direction.incoming
        or connection.is_paused
        or (connection.blocked_until and connection.blocked_until > clock.now())
    ):
        return
    try:
        async with open_connector(connection) as connector:
            await _poll(connector, project_link)
    except ConnectorError as error:
        async with transaction() as session:
            await connection_failed(session, connection.id, error)
            if not isinstance(error, RateLimited):
                record(session, connection.id, f"Looking for changes failed: {error}")


async def _poll(connector: AnyConnector, project_link: ProjectLink) -> None:
    cursor = project_link.cursor or BEGINNING
    since = max(cursor - OVERLAP, BEGINNING)
    page: str | None = None
    for _ in range(MAX_PAGES):
        result = await call(connector.list_changed(project_link.remote_scope, since, page))
        if not await _keep(project_link.id, result.items, is_last=result.next_page is None):
            return
        if result.next_page is None or result.next_page == page:
            return
        page = result.next_page
    log.error("poll_has_too_many_pages", project_link_id=str(project_link.id))


async def _keep(project_link_id: UUID, items: list[Changed], *, is_last: bool) -> bool:
    """Remember the changes of one page. Only then may the next poll begin after them. False if it
    was paused in the meantime."""
    for start in range(0, len(items), BATCH):
        batch = items[start : start + BATCH]
        async with transaction() as session:
            project_link = await session.get(ProjectLink, project_link_id)
            if project_link is None or project_link.state is not LinkState.ACTIVE:
                return False
            is_bulk = (
                project_link.listed_at is None and project_link.import_mode is not ImportMode.NEW
            )
            due = await note_changes(
                session,
                project_link.connection_id,
                [(item.ticket_id, item.updated_at) for item in batch],
                project_link_id=project_link.id,
                is_bulk=is_bulk,
            )
            if not is_bulk and len(due) <= WAKE_AT_ONCE:
                for link_id in due:
                    await wake_ticket(session, link_id, project_link.connection_id)
    async with transaction() as session:
        project_link = await session.scalar(
            select(ProjectLink).where(ProjectLink.id == project_link_id).with_for_update()
        )
        if project_link is None or project_link.state is not LinkState.ACTIVE:
            return False
        if items:
            # Never our own clock, which can be ahead of the remote one.
            latest = max(item.updated_at for item in items)
            project_link.cursor = max(project_link.cursor or latest, latest)
        if is_last:
            if project_link.listed_at is None:
                project_link.listed_at = clock.now()
                message = f"Everything in {project_link.remote_name} has been found"
                record(session, project_link.connection_id, message)
            await connection_worked(session, project_link.connection_id)
    return True
