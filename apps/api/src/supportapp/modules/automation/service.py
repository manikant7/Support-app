from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.modules.automation.matching import event_names
from supportapp.modules.automation.models import Outcome, Rule, RuleRun
from supportapp.modules.automation.references import References
from supportapp.modules.automation.runner import parse_rule
from supportapp.modules.automation.schemas import RuleIn, RuleOut
from supportapp.modules.automation.timed import find_timed, start_of_waiting
from supportapp.modules.identity.models import User
from supportapp.modules.projects.access import in_visible_project
from supportapp.modules.projects.models import Project
from supportapp.modules.tickets.models import Ticket

MAX_RULES = 100
FAILURES_IN_A_ROW = 3


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def _failing(session: AsyncSession, rules: Iterable[Rule]) -> set[UUID]:
    """Rules where something went wrong every time lately, since they were last changed."""
    latest = (
        select(RuleRun.outcome)
        .where(RuleRun.rule_id == Rule.id, RuleRun.created_at >= Rule.changed_at)
        .order_by(RuleRun.id.desc())
        .limit(FAILURES_IN_A_ROW)
        .correlate(Rule)
        .lateral()
    )
    statement = (
        select(Rule.id)
        .join_from(Rule, latest, Rule.id.in_([rule.id for rule in rules]))
        .group_by(Rule.id)
        .having(
            func.count() == FAILURES_IN_A_ROW,
            func.bool_and(latest.c.outcome != Outcome.DONE),
        )
    )
    return set(await session.scalars(statement))


async def show_rules(session: AsyncSession, project_id: UUID, rules: list[Rule]) -> list[RuleOut]:
    parsed = [parse_rule(rule) for rule in rules]
    references = await References.load(session, project_id, parsed)
    failing = await _failing(session, rules)
    return [
        RuleOut(
            id=rule.id,
            **content.model_dump(),
            problems=references.find_problems(content),
            is_failing=rule.id in failing,
        )
        for rule, content in zip(rules, parsed, strict=True)
    ]


async def list_rules(session: AsyncSession, project: Project) -> list[Rule]:
    statement = select(Rule).where(Rule.project_id == project.id).order_by(Rule.position, Rule.id)
    return list(await session.scalars(statement))


async def get_rule(session: AsyncSession, user: User, rule_id: UUID, *, lock: bool = False) -> Rule:
    statement = select(Rule).where(Rule.id == rule_id, in_visible_project(user, Rule.project_id))
    if lock:
        statement = statement.with_for_update()
    rule = await session.scalar(statement)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such rule")
    return rule


async def check_rule(session: AsyncSession, project_id: UUID, data: RuleIn) -> None:
    references = await References.load(session, project_id, [data])
    if problems := references.find_problems(data):
        where = ", ".join(f"{problem.part} {problem.index + 1}" for problem in problems)
        raise _unprocessable(f"these refer to something that does not exist or fit: {where}")


def _start_waiting(rule: Rule, data: RuleIn, *, restart: bool) -> None:
    """A rule that waits starts with the tickets that will have waited long enough from now on.
    Otherwise, switching it on could write to the customers of thousands of old tickets."""
    trigger = find_timed(data)
    if trigger is None or not rule.is_enabled:
        rule.checked_until = None
    elif restart or rule.checked_until is None:
        rule.checked_until = start_of_waiting(trigger, datetime.now(UTC))


async def save_rule(session: AsyncSession, rule: Rule, data: RuleIn) -> Rule:
    """`rule` is new, or was read with a lock. It belongs to a project."""
    await check_rule(session, rule.project_id, data)
    content = data.model_dump(mode="json")
    before = find_timed(parse_rule(rule)) if rule.triggers else None
    for field in ("name", "is_enabled", "triggers", "match_any", "conditions", "actions"):
        setattr(rule, field, content[field])
    rule.events = event_names(data)
    rule.changed_at = datetime.now(UTC)
    _start_waiting(rule, data, restart=before != find_timed(data))
    session.add(rule)
    await session.flush()
    return rule


async def create_rule(session: AsyncSession, project: Project, data: RuleIn) -> Rule:
    """`project` must have been read with a lock."""
    rules = await list_rules(session, project)
    if len(rules) >= MAX_RULES:
        raise _unprocessable(f"a project can have at most {MAX_RULES} rules")
    position = rules[-1].position + 1 if rules else 0
    return await save_rule(session, Rule(project_id=project.id, position=position), data)


async def enable_rule(session: AsyncSession, rule: Rule, is_enabled: bool) -> None:
    """Also works for a broken rule, which then is still skipped."""
    if rule.is_enabled is not is_enabled:
        rule.is_enabled = is_enabled
        _start_waiting(rule, parse_rule(rule), restart=True)
        await session.flush()


async def order_rules(session: AsyncSession, project: Project, ids: list[UUID]) -> list[Rule]:
    """`project` must have been read with a lock."""
    rules = {rule.id: rule for rule in await list_rules(session, project)}
    if len(ids) != len(rules) or set(ids) != rules.keys():
        raise HTTPException(
            status.HTTP_409_CONFLICT, "someone else added or deleted a rule in the meantime"
        )
    for position, rule_id in enumerate(ids):
        rules[rule_id].position = position
    await session.flush()
    return [rules[rule_id] for rule_id in ids]


async def list_runs(session: AsyncSession, rule: Rule, limit: int) -> list[RuleRun]:
    """Latest first."""
    statement = (
        select(RuleRun)
        .where(RuleRun.rule_id == rule.id)
        .order_by(RuleRun.id.desc())
        .limit(limit)
        .options(joinedload(RuleRun.ticket).joinedload(Ticket.project))
    )
    return list(await session.scalars(statement))
