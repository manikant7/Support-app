"""Whether everything that a rule uses still exists."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.automation.schemas import (
    CUSTOM,
    REFERENCES,
    Action,
    ActionKind,
    Condition,
    Operator,
    Problem,
    RuleIn,
    Trigger,
)
from supportapp.modules.identity.models import CustomerOrg, Team, User
from supportapp.modules.projects.access import works_in
from supportapp.modules.projects.models import CustomField, FieldType, Status, TicketType
from supportapp.modules.projects.workflow import check_values


def field_id(name: str) -> UUID | None:
    """For the names of custom fields."""
    return UUID(name.removeprefix(CUSTOM)) if name.startswith(CUSTOM) else None


@dataclass(frozen=True, slots=True)
class References:
    """What rules of a project can refer to."""

    by_kind: dict[str, set[UUID]]
    """By the name of the condition. People include those who have left, because tickets can still
    be assigned to them."""
    assignable: set[UUID]
    fields: dict[UUID, CustomField]

    @classmethod
    async def load(cls, session: AsyncSession, project_id: UUID, rules: Iterable[RuleIn]) -> Self:
        """People, teams and organisations only as far as the rules use them."""
        wanted: dict[str, set[UUID]] = {name: set() for name in REFERENCES}
        for rule in rules:
            for condition in rule.conditions:
                if condition.field in REFERENCES:
                    wanted[condition.field] |= {UUID(str(value)) for value in condition.values}
            for action in rule.actions:
                if action.target is None:
                    continue
                if action.kind is ActionKind.ASSIGNEE:
                    wanted["assignee"].add(action.target)
                elif action.kind in (ActionKind.TEAM, ActionKind.EMAIL_TEAM):
                    wanted["team"].add(action.target)
        by_kind = {
            "status": set(
                await session.scalars(select(Status.id).where(Status.project_id == project_id))
            ),
            "type": set(
                await session.scalars(
                    select(TicketType.id).where(TicketType.project_id == project_id)
                )
            ),
        }
        for name, model in (("assignee", User), ("team", Team), ("customer_org", CustomerOrg)):
            ids = wanted[name]
            statement = select(model.id).where(model.id.in_(ids))
            by_kind[name] = set(await session.scalars(statement)) if ids else set()
        assignable: set[UUID] = set()
        if wanted["assignee"]:
            assignable = set(
                await session.scalars(
                    select(User.id).where(
                        User.id.in_(wanted["assignee"]), User.is_active, works_in(project_id)
                    )
                )
            )
        fields = await session.scalars(
            select(CustomField).where(CustomField.project_id == project_id)
        )
        return cls(by_kind, assignable, {field.id: field for field in fields})

    def _trigger_works(self, trigger: Trigger) -> bool:
        custom = field_id(trigger.field or "")
        return custom is None or custom in self.fields

    def _condition_works(self, condition: Condition) -> bool:
        if condition.field in REFERENCES:
            return {UUID(str(value)) for value in condition.values} <= self.by_kind[condition.field]
        custom = field_id(condition.field)
        if custom is None:
            return True
        field = self.fields.get(custom)
        if field is None:
            return False
        if condition.operator in (Operator.EMPTY, Operator.NOT_EMPTY):
            return True
        return all(_fits(field, value) for value in condition.values)

    def _action_works(self, action: Action) -> bool:
        if action.kind is ActionKind.FIELD:
            field = self.fields.get(action.target) if action.target else None
            if field is None:
                return False
            empty = action.value is None or action.value == ""
            return not field.required if empty else _fits(field, action.value)
        if action.target is None:
            return True
        match action.kind:
            case ActionKind.STATUS | ActionKind.TYPE:
                return action.target in self.by_kind[action.kind]
            case ActionKind.ASSIGNEE:
                return action.target in self.assignable
            case _:
                return action.target in self.by_kind["team"]

    def find_problems(self, rule: RuleIn) -> list[Problem]:
        return [
            *(
                Problem(part="triggers", index=index)
                for index, trigger in enumerate(rule.triggers)
                if not self._trigger_works(trigger)
            ),
            *(
                Problem(part="conditions", index=index)
                for index, condition in enumerate(rule.conditions)
                if not self._condition_works(condition)
            ),
            *(
                Problem(part="actions", index=index)
                for index, action in enumerate(rule.actions)
                if not self._action_works(action)
            ),
        ]


def _fits(field: CustomField, value: object) -> bool:
    """Whether it is a value that the field could have, other than none."""
    if isinstance(value, bool) != (field.type is FieldType.CHECKBOX):
        return False
    if not isinstance(value, str | int | float):
        return False
    try:
        [found] = check_values([field], {field.id: value}, complete=False).values()
    except HTTPException:
        return False
    return found is not None
