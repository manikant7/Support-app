from uuid import UUID

from sqlalchemy import select

from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.tickets.models import SlaTimer, Ticket
from supportapp.modules.tickets.timers import load_timers, set_due_times

BATCH_SIZE = 200


@job_app.task(name="tickets.recalculate_due_times")
async def recalculate_due_times(calendar_id: str) -> None:
    """After a change to a calendar. Time that was already counted stays as it is."""
    last_id = UUID(int=0)
    while True:
        # Small transactions, because each locks its tickets.
        async with transaction() as session:
            tickets = list(
                await session.scalars(
                    select(Ticket)
                    .where(
                        Ticket.id > last_id,
                        Ticket.id.in_(
                            select(SlaTimer.ticket_id).where(
                                SlaTimer.calendar_id == UUID(calendar_id),
                                SlaTimer.running_since.is_not(None),
                            )
                        ),
                    )
                    .order_by(Ticket.id)
                    .limit(BATCH_SIZE)
                    .with_for_update()
                )
            )
            for ticket in tickets:
                set_due_times(ticket, await load_timers(session, ticket))
            if len(tickets) < BATCH_SIZE:
                return
            last_id = tickets[-1].id
