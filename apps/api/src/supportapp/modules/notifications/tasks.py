import json
from uuid import UUID, uuid7

from procrastinate import RetryStrategy
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.core.jobs import enqueue, job_app
from supportapp.modules.notifications import delivery, service
from supportapp.modules.notifications.delivery import Event
from supportapp.modules.tickets.models import Ticket

_QUEUED = "queued_notifications"
RETRY = RetryStrategy(max_attempts=5, exponential_wait=4)


async def queue_notifications(session: AsyncSession, ticket: Ticket, event: Event) -> None:
    """There is one job for everything that a transaction does to a ticket, so that people are only
    told once."""
    current = session.sync_session.get_transaction()
    queued: dict[UUID, int]
    known, queued = session.info.get(_QUEUED, (None, {}))
    if known is not current:
        queued = {}
        session.info[_QUEUED] = (current, queued)
    if (job_id := queued.get(ticket.id)) is not None:
        # Nobody else can see this job yet. If it is gone, a savepoint has been rolled back.
        added = await session.execute(
            text(
                "UPDATE procrastinate_jobs"
                " SET args = jsonb_set(args, '{events}', args->'events' || cast(:event AS jsonb))"
                " WHERE id = :id RETURNING id"
            ),
            {"event": json.dumps(event), "id": job_id},
        )
        if added.first() is not None:
            return
    queued[ticket.id] = await enqueue(
        session,
        deliver,
        lock=f"notify-{ticket.id}",
        ticket_id=str(ticket.id),
        source_id=str(uuid7()),
        events=[event],
    )


@job_app.task(name="notifications.deliver", retry=RETRY)
async def deliver(ticket_id: str, source_id: str, events: list[Event]) -> None:
    async with transaction() as session:
        await delivery.deliver(session, UUID(ticket_id), UUID(source_id), events)


@job_app.periodic(cron="* * * * *")
@job_app.task(name="notifications.warn_about_due_times", lock="notifications.due_times")
async def warn_about_due_times(timestamp: int) -> None:
    while True:
        async with transaction() as session:
            if await delivery.warn_about_due_times(session) < delivery.WARNINGS_AT_ONCE:
                return


@job_app.periodic(cron="41 3 * * *")
@job_app.task(name="notifications.delete_old", lock="notifications.delete_old")
async def delete_old(timestamp: int) -> None:
    last_id: UUID | None = UUID(int=0)
    while last_id is not None:
        # Small transactions, so that nobody has to wait for them.
        async with transaction() as session:
            last_id = await service.delete_old_notifications(session, last_id)
    while True:
        async with transaction() as session:
            if await service.delete_old_followers(session) < service.DELETE_AT_ONCE:
                return
