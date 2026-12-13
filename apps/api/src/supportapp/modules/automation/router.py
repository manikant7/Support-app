from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from supportapp.core.db import SessionDep
from supportapp.modules.automation import runner, service
from supportapp.modules.automation.models import Rule
from supportapp.modules.automation.schemas import (
    ActionError,
    RuleEnabled,
    RuleIn,
    RuleOrder,
    RuleOut,
    RunOut,
    TrialIn,
    TrialOut,
    TriggerKind,
)
from supportapp.modules.identity.access import Manager
from supportapp.modules.projects.service import get_project
from supportapp.modules.tickets.access import get_ticket

router = APIRouter(tags=["automation"])


async def _show(session: SessionDep, rule: Rule) -> RuleOut:
    [shown] = await service.show_rules(session, rule.project_id, [rule])
    return shown


@router.get("/projects/{key}/automation-rules")
async def list_automation_rules(key: str, user: Manager, session: SessionDep) -> list[RuleOut]:
    """In the order in which they run."""
    project = await get_project(session, user, key)
    rules = await service.list_rules(session, project)
    return await service.show_rules(session, project.id, rules)


@router.post("/projects/{key}/automation-rules", status_code=status.HTTP_201_CREATED)
async def create_automation_rule(
    key: str, body: RuleIn, user: Manager, session: SessionDep
) -> RuleOut:
    """The rule runs after the existing ones."""
    project = await get_project(session, user, key, lock=True)
    return await _show(session, await service.create_rule(session, project, body))


@router.put("/projects/{key}/automation-rules/order")
async def order_automation_rules(
    key: str, body: RuleOrder, user: Manager, session: SessionDep
) -> list[RuleOut]:
    project = await get_project(session, user, key, lock=True)
    rules = await service.order_rules(session, project, body.ids)
    return await service.show_rules(session, project.id, rules)


@router.post("/projects/{key}/automation-rules/try")
async def try_automation_rule(
    key: str, body: TrialIn, user: Manager, session: SessionDep
) -> TrialOut:
    """Shows what a rule would do with a ticket. Changes nothing, and the rule need not be saved."""
    project = await get_project(session, user, key)
    await service.check_rule(session, project.id, body.rule)
    ticket = await get_ticket(session, user, body.ticket, lock=True)
    if ticket.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such ticket in this project")
    return await runner.try_rule(session, ticket, body.rule)


@router.put("/automation-rules/{rule_id}")
async def replace_automation_rule(
    rule_id: UUID, body: RuleIn, user: Manager, session: SessionDep
) -> RuleOut:
    rule = await service.get_rule(session, user, rule_id, lock=True)
    return await _show(session, await service.save_rule(session, rule, body))


@router.put("/automation-rules/{rule_id}/enabled")
async def enable_automation_rule(
    rule_id: UUID, body: RuleEnabled, user: Manager, session: SessionDep
) -> RuleOut:
    rule = await service.get_rule(session, user, rule_id, lock=True)
    await service.enable_rule(session, rule, body.is_enabled)
    return await _show(session, rule)


@router.delete("/automation-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_automation_rule(rule_id: UUID, user: Manager, session: SessionDep) -> None:
    await session.delete(await service.get_rule(session, user, rule_id))


@router.get("/automation-rules/{rule_id}/runs")
async def list_automation_runs(
    rule_id: UUID,
    user: Manager,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunOut]:
    """When the rule applied to a ticket in the last 30 days, latest first."""
    rule = await service.get_rule(session, user, rule_id)
    return [
        RunOut(
            id=run.id,
            ticket=run.ticket.key,
            event=TriggerKind(run.event),
            outcome=run.outcome,
            errors=[ActionError.model_validate(error) for error in run.errors],
            created_at=run.created_at,
        )
        for run in await service.list_runs(session, rule, limit)
    ]
