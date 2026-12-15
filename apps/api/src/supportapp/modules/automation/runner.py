"""Carries out rules, in jobs that run after the change which set them off has been saved."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from fastapi import HTTPException
from psycopg import OperationalError
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.core.jobs import enqueue
from supportapp.modules.automation.matching import combine, is_met, is_set_off, matches
from supportapp.modules.automation.models import Outcome, PendingRun, Rule, RuleRun
from supportapp.modules.automation.references import References
from supportapp.modules.automation.schemas import (
    Action,
    ActionKind,
    RuleIn,
    TrialAction,
    TrialOut,
    TriggerKind,
)
from supportapp.modules.email.outbox import queue_email
from supportapp.modules.identity.models import User, team_member
from supportapp.modules.identity.service import system_user
from supportapp.modules.projects.access import works_in
from supportapp.modules.tickets.access import load_ticket
from supportapp.modules.tickets.activity import BY_AUTOMATION, BY_PERSON, caused_by
from supportapp.modules.tickets.models import Ticket, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, update_ticket
from supportapp.modules.tickets.templates import render, ticket_values

log = structlog.stdlib.get_logger(__name__)

RUN_RULES = "automation.run_rules"
KEEP_RUNS = timedelta(days=30)
DELETE_BATCH = 1000
# Rules cannot set off each other, but could play ping-pong with the machine of a customer that
# answers every message.
MAX_RUNS_PER_HOUR = 10
TOO_OFTEN = "stopped, because the rule ran too often for this ticket within an hour"


def parse_rule(rule: Rule) -> RuleIn:
    return RuleIn.model_validate(rule, from_attributes=True)


async def queue_run(
    session: AsyncSession,
    ticket_id: UUID,
    kind: TriggerKind,
    now: datetime,
    *,
    origin: str | None = None,
    changed_fields: list[str] | None = None,
    rule_id: UUID | None = None,
    since: datetime | None = None,
) -> None:
    pending = PendingRun(
        ticket_id=ticket_id,
        event=kind,
        origin=origin,
        changed_fields=changed_fields or [],
        rule_id=rule_id,
        since=since,
        created_at=now,
    )
    session.add(pending)
    await session.flush()
    # The lock keeps the order of what happened to the ticket.
    await enqueue(session, RUN_RULES, lock=f"automation-{ticket_id}", pending_id=str(pending.id))


@dataclass(frozen=True, slots=True)
class Result:
    error: str | None = None
    subject: str | None = None
    text: str | None = None


async def _recipients(session: AsyncSession, ticket: Ticket, action: Action) -> list[User]:
    """Never people who could not open the ticket."""
    statement = select(User).where(User.is_active, works_in(ticket.project_id)).order_by(User.id)
    if action.kind is ActionKind.EMAIL_ASSIGNEE:
        statement = statement.where(User.id == ticket.assignee_id)
    else:
        statement = statement.where(
            User.id.in_(select(team_member.c.user_id).where(team_member.c.team_id == action.target))
        )
    return list(await session.scalars(statement))


async def _change(session: AsyncSession, robot: User, ticket: Ticket, action: Action) -> None:
    update: dict[str, object]
    match action.kind:
        case ActionKind.PRIORITY:
            update = {"priority": action.value}
        case ActionKind.FIELD:
            update = {"custom_fields": {action.target: action.value}}
        case kind:
            update = {f"{kind}_id": action.target}
    data = TicketUpdate.model_validate({"version": ticket.version} | update)
    await update_ticket(session, robot, ticket, data)


async def _perform(session: AsyncSession, robot: User, ticket: Ticket, action: Action) -> Result:
    values = ticket_values(ticket)
    subject = render(action.subject, values, markdown=False)[:200] if action.subject else None
    text = render(action.text, values) if action.text else None
    if text is None:
        await _change(session, robot, ticket, action)
    elif action.kind in (ActionKind.NOTE, ActionKind.REPLY):
        is_note = action.kind is ActionKind.NOTE
        visibility = Visibility.INTERNAL if is_note else Visibility.PUBLIC
        comment = CommentCreate(body=text, visibility=visibility)
        await add_comment(session, robot, ticket, comment)
    elif subject is not None:
        for recipient in await _recipients(session, ticket, action):
            await queue_email(session, recipient, subject, text, ticket=ticket)
    return Result(subject=subject, text=text)


async def _perform_safely(
    session: AsyncSession, robot: User, ticket: Ticket, action: Action
) -> Result:
    """A failure undoes only this action."""
    ticket_id = ticket.id
    try:
        async with session.begin_nested():
            return await _perform(session, robot, ticket, action)
    except HTTPException as failure:
        error = str(failure.detail)
    except ValidationError:
        error = "the text is empty or too long"
    except Exception as failure:
        # A lost connection or a deadlock concerns everything, and the job is worth another try.
        if isinstance(failure, DBAPIError) and isinstance(failure.orig, OperationalError):
            raise
        log.exception("automation_action_failed", action=action.kind, ticket_id=str(ticket_id))
        error = "unexpected error"
    # Undoing has emptied everything that the action had changed, so `ticket` must be read again.
    await load_ticket(session, ticket_id, lock=True)
    return Result(error=error)


async def _ran_too_often(session: AsyncSession, rule: Rule, ticket: Ticket, now: datetime) -> bool:
    count = await session.scalar(
        select(func.count()).where(
            RuleRun.ticket_id == ticket.id,
            RuleRun.rule_id == rule.id,
            RuleRun.created_at > now - timedelta(hours=1),
        )
    )
    return (count or 0) >= MAX_RUNS_PER_HOUR


async def _apply_rule(
    session: AsyncSession,
    robot: User,
    ticket: Ticket,
    rule: Rule,
    actions: list[Action],
    event: str,
) -> None:
    now = datetime.now(UTC)
    if await _ran_too_often(session, rule, ticket, now):
        errors = [{"action": 0, "error": TOO_OFTEN}]
        outcome = Outcome.FAILED
    else:
        results = [await _perform_safely(session, robot, ticket, action) for action in actions]
        errors = [
            {"action": index, "error": result.error}
            for index, result in enumerate(results)
            if result.error is not None
        ]
        outcome = Outcome.PARTLY if errors else Outcome.DONE
        if len(errors) == len(actions):
            outcome = Outcome.FAILED
    session.add(
        RuleRun(
            rule_id=rule.id,
            ticket_id=ticket.id,
            event=event,
            outcome=outcome,
            errors=errors,
            created_at=now,
        )
    )


def _is_still_due(rule: RuleIn, ticket: Ticket, since: datetime, now: datetime) -> bool:
    """Whether the ticket has not left the state since it was found."""
    for trigger in rule.triggers:
        if trigger.hours is None or since > now - timedelta(hours=trigger.hours):
            continue
        if trigger.kind is TriggerKind.IN_CATEGORY:
            return ticket.status_category is trigger.category and ticket.category_since == since
        return not ticket.status_category.is_done and ticket.last_activity_at == since
    return False


async def run_pending(pending_id: str) -> None:
    async with transaction() as session:
        pending = (
            await session.execute(
                delete(PendingRun)
                .where(PendingRun.id == UUID(pending_id))
                .returning(*PendingRun.__table__.columns)
            )
        ).one_or_none()
        ticket = pending and await load_ticket(session, pending.ticket_id, lock=True)
        if not pending or not ticket:
            return  # Already done.
        statement = select(Rule).where(Rule.is_enabled).order_by(Rule.position, Rule.id)
        if pending.rule_id:
            statement = statement.where(Rule.id == pending.rule_id)
        else:
            statement = statement.where(Rule.project_id == ticket.project_id)
        rules = [(rule, parse_rule(rule)) for rule in await session.scalars(statement)]
        references = await References.load(
            session, ticket.project_id, [parsed for _, parsed in rules]
        )
        robot = await system_user(session, "automation", "Automation")
        with caused_by(session, BY_AUTOMATION):
            for rule, parsed in rules:
                if references.find_problems(parsed):
                    continue
                if pending.since:
                    is_due = _is_still_due(parsed, ticket, pending.since, datetime.now(UTC))
                else:
                    is_due = is_set_off(
                        parsed, pending.event, pending.changed_fields, references.fields
                    )
                if is_due and matches(parsed, ticket, pending.origin, references.fields):
                    await _apply_rule(session, robot, ticket, rule, parsed.actions, pending.event)


async def try_rule(session: AsyncSession, ticket: Ticket, rule: RuleIn) -> TrialOut:
    """Really carries it out, and then undoes everything. `ticket` must have been read with a lock,
    and must not be used afterwards."""
    references = await References.load(session, ticket.project_id, [rule])
    met = [is_met(item, ticket, BY_PERSON, references.fields) for item in rule.conditions]
    if not combine(rule, met):
        return TrialOut(matches=False, conditions=met, actions=[])
    attempt = await session.begin_nested()
    try:
        robot = await system_user(session, "automation", "Automation")
        with caused_by(session, BY_AUTOMATION):
            results = [
                await _perform_safely(session, robot, ticket, action) for action in rule.actions
            ]
    finally:
        await attempt.rollback()
    return TrialOut(
        matches=True,
        conditions=met,
        actions=[
            TrialAction(error=result.error, subject=result.subject, text=result.text)
            for result in results
        ],
    )


async def delete_old_runs() -> None:
    before = datetime.now(UTC) - KEEP_RUNS
    for model in (RuleRun, PendingRun):
        while True:
            async with transaction() as session:
                old = select(model.id).where(model.created_at < before).limit(DELETE_BATCH)
                deleted = await session.scalars(
                    delete(model).where(model.id.in_(old)).returning(model.id)
                )
                if len(deleted.all()) < DELETE_BATCH:
                    break
