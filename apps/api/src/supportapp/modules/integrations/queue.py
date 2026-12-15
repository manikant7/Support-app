"""Wakes up jobs. What has to be done is in our own tables, so a missing or double job does no
harm: `integrations.wake_up` finds everything that is due once a minute."""

from typing import Any
from uuid import UUID

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.jobs import job_app

SYNC_TICKET = "integrations.sync_ticket"
POLL = "integrations.poll"

SLOTS = 4
"""How many tickets of one connection are synchronised at the same time, so that a slow system does
not occupy all workers."""


async def _defer(
    session: AsyncSession, task: str, *, lock: str, key: str, priority: int = 0, **kwargs: Any
) -> None:
    """At most one job with this key waits. One that runs already does not count, because it may
    have read what has changed since."""
    waiting = text(
        "SELECT 1 FROM procrastinate_jobs WHERE queueing_lock = :key AND status = 'todo'"
    )
    if await session.scalar(waiting, {"key": key}):
        return
    connection = await session.connection()
    raw = await connection.get_raw_connection()
    deferrer = job_app.configure_task(
        task,
        connection=raw.driver_connection,
        lock=lock,
        queueing_lock=key,
        priority=priority,
    )
    try:
        async with session.begin_nested():
            await deferrer.defer_async(**kwargs)
    except AlreadyEnqueued:
        pass


async def wake_ticket(
    session: AsyncSession, link_id: UUID, connection_id: UUID, *, is_bulk: bool = False
) -> None:
    """The caller must have locked the link's row in this transaction. A job that already waits
    then cannot begin before this commits."""
    await _defer(
        session,
        SYNC_TICKET,
        lock=f"sync:{connection_id}:{link_id.int % SLOTS}",
        key=f"sync-ticket:{link_id}",
        priority=-10 if is_bulk else 0,
        link_id=str(link_id),
    )


async def wake_poll(session: AsyncSession, project_link_id: UUID) -> None:
    key = f"sync-poll:{project_link_id}"
    await _defer(
        session, POLL, lock=key, key=key, priority=-5, project_link_id=str(project_link_id)
    )
