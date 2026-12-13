"""Rules that wait for time to pass.

A rule looks at every ticket once for each time it enters the state that the rule waits for: when it
has been there for long enough. For that, a rule remembers up to which moment it has looked, and
then only reads the few tickets between that and the next moment, from an index.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from supportapp.core.db import transaction
from supportapp.modules.automation.models import Rule
from supportapp.modules.automation.runner import parse_rule, queue_run
from supportapp.modules.automation.schemas import RuleIn, Trigger, TriggerKind
from supportapp.modules.projects.models import StatusCategory
from supportapp.modules.tickets.models import Ticket

BATCH_SIZE = 200
_UNFINISHED = [category for category in StatusCategory if not category.is_done]


def find_timed(rule: RuleIn) -> Trigger | None:
    return next((trigger for trigger in rule.triggers if trigger.kind.is_timed), None)


def start_of_waiting(trigger: Trigger, now: datetime) -> datetime:
    """Tickets that have been in the state since before this moment have waited long enough."""
    return now - timedelta(hours=trigger.hours or 0)


def due_tickets(
    project_id: UUID, trigger: Trigger, after: datetime, until: datetime
) -> Select[UUID, datetime]:
    """With the moment when each entered the state. Tickets of the same moment stay together."""
    since: InstrumentedAttribute[datetime]
    is_in_state: ColumnElement[bool]
    if trigger.kind is TriggerKind.IN_CATEGORY:
        since, is_in_state = Ticket.category_since, Ticket.status_category == trigger.category
    else:
        since, is_in_state = Ticket.last_activity_at, Ticket.status_category.in_(_UNFINISHED)
    return (
        select(Ticket.id, since)
        .where(Ticket.project_id == project_id, is_in_state, since > after, since <= until)
        .order_by(since)
        .fetch(BATCH_SIZE, with_ties=True)
    )


async def _queue_batch(session: AsyncSession, rule_id: UUID) -> bool:
    """Whether there may be more."""
    rule = await session.scalar(
        select(Rule)
        .where(Rule.id == rule_id, Rule.is_enabled, Rule.checked_until.is_not(None))
        .with_for_update()
    )
    trigger = find_timed(parse_rule(rule)) if rule else None
    if rule is None or rule.checked_until is None or trigger is None:
        return False
    now = datetime.now(UTC)
    until = start_of_waiting(trigger, now)
    if until <= rule.checked_until:
        return False
    found = (
        await session.execute(due_tickets(rule.project_id, trigger, rule.checked_until, until))
    ).all()
    for ticket_id, since in found:
        await queue_run(session, ticket_id, trigger.kind, now, rule_id=rule.id, since=since)
    has_more = len(found) >= BATCH_SIZE
    rule.checked_until = found[-1][1] if has_more else until
    return has_more


async def queue_due() -> None:
    async with transaction() as session:
        rule_ids = list(
            await session.scalars(
                select(Rule.id).where(Rule.is_enabled, Rule.checked_until.is_not(None))
            )
        )
    for rule_id in rule_ids:
        has_more = True
        while has_more:
            # Small transactions, so that a manager who saves the rule does not wait for long.
            async with transaction() as session:
                has_more = await _queue_batch(session, rule_id)
