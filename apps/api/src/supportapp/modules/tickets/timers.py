"""Service level timers.

A timer is started, paused and finished by what happens to its ticket. While it runs, only the
moment it started is stored, so nothing has to be updated as time passes.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.modules.projects.models import Priority, StatusCategory
from supportapp.modules.sla.business_time import add_working_seconds, working_seconds
from supportapp.modules.sla.models import SlaPolicy
from supportapp.modules.sla.service import find_policy
from supportapp.modules.tickets.models import Metric, SlaTimer, Ticket


def _target(policy: SlaPolicy, priority: Priority, metric: Metric) -> int | None:
    return policy.targets.get(priority.value, {}).get(metric.value)


def set_due_times(ticket: Ticket, timers: list[SlaTimer]) -> None:
    for timer in timers:
        remaining = timer.remaining_seconds
        timer.due_at = (
            add_working_seconds(timer.calendar, timer.running_since, remaining)
            if timer.running_since is not None and remaining is not None
            else None
        )
    ticket.next_due_at = min((timer.due_at for timer in timers if timer.due_at), default=None)


def _stop(timer: SlaTimer, now: datetime) -> None:
    if timer.running_since is not None:
        timer.consumed_seconds += working_seconds(timer.calendar, timer.running_since, now)
        timer.running_since = None


async def start_timers(session: AsyncSession, ticket: Ticket, now: datetime) -> None:
    """For a new ticket. Does nothing if no service levels apply to it."""
    policy = await find_policy(session, ticket.project_id, ticket.customer_org_id)
    ticket.timers = []
    if policy is None:
        return
    ticket.timers = [
        SlaTimer(
            metric=metric,
            policy=policy,
            calendar=policy.calendar,
            target_minutes=_target(policy, ticket.priority, metric),
            consumed_seconds=0,
            running_since=now,
            due_at=None,
            completed_at=None,
        )
        for metric in Metric
    ]
    set_due_times(ticket, ticket.timers)


async def load_timers(session: AsyncSession, ticket: Ticket) -> list[SlaTimer]:
    """With everything needed to change them."""
    statement = (
        select(SlaTimer)
        .where(SlaTimer.ticket_id == ticket.id)
        .options(joinedload(SlaTimer.policy), joinedload(SlaTimer.calendar))
    )
    return list(await session.scalars(statement))


async def update_timers(
    session: AsyncSession,
    ticket: Ticket,
    now: datetime,
    *,
    responded: bool = False,
    priority_changed: bool = False,
) -> None:
    """Call after any change to a locked ticket's status or priority, and after staff answered."""
    timers = await load_timers(session, ticket)
    category = ticket.status_category
    for timer in timers:
        if timer.metric is Metric.FIRST_RESPONSE:
            if timer.completed_at is not None:
                continue
            finished, paused = responded or category.is_done, False
        else:
            finished, paused = category.is_done, category is StatusCategory.WAITING

        reopened = timer.completed_at is not None and not finished
        if finished or paused:
            _stop(timer, now)
        elif timer.running_since is None:
            timer.running_since = now
        if not finished:
            timer.completed_at = None
        elif timer.completed_at is None:
            timer.completed_at = now
        if timer.policy and (reopened or (priority_changed and not finished)):
            timer.target_minutes = _target(timer.policy, ticket.priority, timer.metric)
    set_due_times(ticket, timers)
