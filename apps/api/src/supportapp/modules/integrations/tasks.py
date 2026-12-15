import random
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.integrations import clock, engine, incoming
from supportapp.modules.integrations.models import (
    Connection,
    ExternalLink,
    LinkState,
    ProjectLink,
    SyncLog,
)
from supportapp.modules.integrations.queue import POLL, SYNC_TICKET, wake_poll, wake_ticket

MAX_WAKE = 600
"""Tickets that are woken up at once. The others follow a minute later."""
KEEP_LOG = timedelta(days=30)
DELETE_BATCH = 5000


@job_app.task(name=SYNC_TICKET)
async def sync_ticket(link_id: str) -> None:
    await engine.sync_ticket(UUID(link_id))


@job_app.task(name=POLL)
async def poll(project_link_id: str) -> None:
    await incoming.poll(UUID(project_link_id))


@job_app.periodic(cron="* * * * *")
@job_app.task(name="integrations.wake_up")
async def wake_up(timestamp: int) -> None:
    """Finds everything that is due: after a pause or failure, in an import, or if a job was
    lost."""
    async with transaction() as session:
        await _wake_polls(session)
    async with transaction() as session:
        await _wake_tickets(session)


async def _wake_polls(session: AsyncSession) -> None:
    now = clock.now()
    due = await session.scalars(
        select(ProjectLink)
        .join(ProjectLink.connection)
        .where(
            ProjectLink.state == LinkState.ACTIVE,
            ProjectLink.direction.in_(["in", "both"]),
            ProjectLink.poll_at <= now,
            Connection.pause_reason.is_(None),
            or_(Connection.blocked_until.is_(None), Connection.blocked_until <= now),
        )
        .with_for_update(of=ProjectLink, skip_locked=True)
    )
    for project_link in list(due):
        # An import that was interrupted goes on soon.
        minutes = project_link.poll_minutes if project_link.listed_at else 1
        wait = minutes * random.uniform(0.8, 1.2)  # noqa: S311 - not for security
        project_link.poll_at = now + timedelta(minutes=wait)
        await wake_poll(session, project_link.id)


async def _wake_tickets(session: AsyncSession) -> None:
    now = clock.now()
    due = await session.scalars(
        select(ExternalLink)
        .join(ExternalLink.connection)
        .outerjoin(ExternalLink.project_link)
        .where(
            ExternalLink.due_at <= now,
            or_(ExternalLink.lease_until.is_(None), ExternalLink.lease_until <= now),
            or_(ProjectLink.id.is_(None), ProjectLink.state == LinkState.ACTIVE),
            Connection.pause_reason.is_(None),
            or_(Connection.blocked_until.is_(None), Connection.blocked_until <= now),
        )
        .order_by(ExternalLink.is_bulk, ExternalLink.due_at)
        .limit(MAX_WAKE)
        .options(joinedload(ExternalLink.project_link))
        .with_for_update(of=ExternalLink, skip_locked=True)
    )
    for link in list(due):
        await wake_ticket(session, link.id, link.connection_id, is_bulk=link.is_bulk)


@job_app.periodic(cron="43 3 * * *")
@job_app.task(name="integrations.delete_old_log")
async def delete_old_log(timestamp: int) -> None:
    before = clock.now() - KEEP_LOG
    while True:
        async with transaction() as session:
            old = select(SyncLog.id).where(SyncLog.created_at < before).limit(DELETE_BATCH)
            deleted = await session.scalars(
                delete(SyncLog).where(SyncLog.id.in_(old)).returning(SyncLog.id)
            )
            if len(list(deleted)) < DELETE_BATCH:
                return
