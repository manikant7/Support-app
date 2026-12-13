from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue, StringConstraints, model_validator

from supportapp.core.types import Name
from supportapp.modules.automation.models import Outcome
from supportapp.modules.identity.schemas import FromModel
from supportapp.modules.projects.models import Priority, StatusCategory
from supportapp.modules.tickets.models import Level
from supportapp.modules.tickets.templates import TemplateLine, TemplateText

CUSTOM = "custom:"
MAX_HOURS = 365 * 24
_CUSTOM_PATTERN = r"custom:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"


class TriggerKind(StrEnum):
    CREATED = "created"
    CHANGED = "changed"
    CUSTOMER_REPLY = "customer_reply"
    STAFF_REPLY = "staff_reply"
    NOTE = "note"
    IN_CATEGORY = "in_category"
    """The status has been of a category for some hours."""
    NO_UPDATE = "no_update"
    """An unfinished ticket has had no update for some hours. Automation itself does not count."""

    @property
    def is_timed(self) -> bool:
        return self in (TriggerKind.IN_CATEGORY, TriggerKind.NO_UPDATE)


class Trigger(BaseModel):
    kind: TriggerKind
    field: (
        Annotated[
            str,
            StringConstraints(
                pattern=r"^(title|description|type|status|priority|impact|urgency|assignee|team|"
                rf"{_CUSTOM_PATTERN})$"
            ),
        ]
        | None
    ) = None
    """Only for `changed`: a name, or "custom:" and the ID of a custom field. Null means any."""
    category: StatusCategory | None = None
    """Only for `in_category`."""
    hours: Annotated[int, Field(ge=1, le=MAX_HOURS)] | None = None
    """Only for the kinds that depend on time. They count all hours, not only working time."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.field is not None and self.kind is not TriggerKind.CHANGED:
            raise ValueError("only a change has a field")
        if (self.category is not None) != (self.kind is TriggerKind.IN_CATEGORY):
            raise ValueError("a category belongs to in_category, and only to it")
        if (self.hours is not None) != self.kind.is_timed:
            raise ValueError("hours belong to the kinds that depend on time, and only to them")
        return self


class Operator(StrEnum):
    IS = "is"
    """One of the values."""
    IS_NOT = "is_not"
    EMPTY = "empty"
    NOT_EMPTY = "not_empty"
    CONTAINS = "contains"
    """At least one of the values, as whole words. Upper and lower case are the same."""
    CONTAINS_NOT = "contains_not"


_IS = {Operator.IS, Operator.IS_NOT}
_EMPTY = {Operator.EMPTY, Operator.NOT_EMPTY}
_WORDS = {Operator.CONTAINS, Operator.CONTAINS_NOT}
OPERATORS = {
    "type": _IS,
    "status": _IS,
    "category": _IS,
    "priority": _IS,
    "impact": _IS | _EMPTY,
    "urgency": _IS | _EMPTY,
    "assignee": _IS | _EMPTY,
    "team": _IS | _EMPTY,
    "customer_org": _IS | _EMPTY,
    "title": _WORDS,
    "description": _WORDS,
    "origin": _IS,
}
_CHOICES: dict[str, set[str]] = {
    "category": set(StatusCategory),
    "priority": set(Priority),
    "impact": set(Level),
    "urgency": set(Level),
    "origin": {"person", "email", "sync"},
}
REFERENCES = ("type", "status", "assignee", "team", "customer_org")


class Condition(BaseModel):
    field: Annotated[
        str,
        StringConstraints(
            pattern=r"^(type|status|category|priority|impact|urgency|assignee|team|customer_org|"
            rf"title|description|origin|{_CUSTOM_PATTERN})$"
        ),
    ]
    """`origin` is how the change was made: by a "person", "email" or "sync" with another system.
    If time has set off the rule, there is none."""
    operator: Operator
    values: Annotated[
        list[Annotated[str, StringConstraints(max_length=2000)] | int | float | bool],
        Field(max_length=100),
    ] = []
    """IDs, names or words. None for `empty` and `not_empty`, otherwise at least one."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        allowed = OPERATORS.get(self.field, _IS | _EMPTY)
        if self.operator not in allowed:
            raise ValueError(f"{self.operator} cannot be used with this field")
        if bool(self.values) == (self.operator in _EMPTY):
            raise ValueError("there must be values, except for empty and not_empty")
        if self.field.startswith(CUSTOM):
            return self  # The type of the field decides.
        values = [value for value in self.values if isinstance(value, str) and value.strip()]
        if len(values) < len(self.values) or "\x00" in "".join(values):
            raise ValueError("these values must be texts")
        if self.field in _CHOICES and not set(values) <= _CHOICES[self.field]:
            raise ValueError("no such value")
        if self.field in REFERENCES:
            for value in values:
                UUID(value)
        return self


class ActionKind(StrEnum):
    STATUS = "status"
    PRIORITY = "priority"
    ASSIGNEE = "assignee"
    TEAM = "team"
    TYPE = "type"
    FIELD = "field"
    """Set a custom field."""
    NOTE = "note"
    """Add an internal note."""
    REPLY = "reply"
    """Add a public reply."""
    EMAIL_ASSIGNEE = "email_assignee"
    """Does nothing if the ticket has none."""
    EMAIL_TEAM = "email_team"
    """Everyone in the team who works in the project."""


_NEEDS_TARGET = {ActionKind.STATUS, ActionKind.TYPE, ActionKind.FIELD, ActionKind.EMAIL_TEAM}
_MAY_HAVE_TARGET = _NEEDS_TARGET | {ActionKind.ASSIGNEE, ActionKind.TEAM}
_EMAILS = {ActionKind.EMAIL_ASSIGNEE, ActionKind.EMAIL_TEAM}
_TEXTS = _EMAILS | {ActionKind.NOTE, ActionKind.REPLY}


class Action(BaseModel):
    kind: ActionKind
    target: UUID | None = None
    """The status, person, team, type or custom field. For assignee and team, null means nobody."""
    value: JsonValue = None
    """Only for `priority` and `field`. Null empties a field."""
    subject: TemplateLine | None = None
    """Only for emails. May contain placeholders, like `text`."""
    text: TemplateText | None = None
    """Markdown, for notes, replies and emails."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.target is None and self.kind in _NEEDS_TARGET:
            raise ValueError("target is missing")
        if self.target is not None and self.kind not in _MAY_HAVE_TARGET:
            raise ValueError("this action has no target")
        if self.kind is ActionKind.PRIORITY:
            if self.value not in list(Priority):
                raise ValueError("no such priority")
        elif self.value is not None and self.kind is not ActionKind.FIELD:
            raise ValueError("this action has no value")
        if (self.subject is not None) != (self.kind in _EMAILS):
            raise ValueError("emails need a subject, and nothing else has one")
        if (self.text is not None) != (self.kind in _TEXTS):
            raise ValueError("notes, replies and emails need a text, and nothing else has one")
        return self


class RuleIn(BaseModel):
    name: Name
    is_enabled: bool
    triggers: Annotated[list[Trigger], Field(min_length=1, max_length=20)]
    """Any of them sets off the rule."""
    match_any: bool = False
    """Whether one condition is enough. Otherwise, all must be met. Without conditions, the rule
    always applies."""
    conditions: Annotated[list[Condition], Field(max_length=30)] = []
    actions: Annotated[list[Action], Field(min_length=1, max_length=30)]
    """Carried out in this order. If one fails, the others still happen."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if sum(trigger.kind.is_timed for trigger in self.triggers) > 1:
            raise ValueError("a rule can only wait for one time")
        return self


class Problem(BaseModel):
    """Something that the rule uses does not exist any more, or does not fit any more."""

    part: Literal["triggers", "conditions", "actions"]
    index: int


class RuleOut(FromModel):
    id: UUID
    name: str
    is_enabled: bool
    triggers: list[Trigger]
    match_any: bool
    conditions: list[Condition]
    actions: list[Action]
    problems: list[Problem]
    """If there are any, the rule is skipped until someone corrects it."""
    is_failing: bool
    """Whether something went wrong the last few times."""


class RuleOrder(BaseModel):
    ids: Annotated[list[UUID], Field(max_length=1000)]
    """All rules of the project."""


class RuleEnabled(BaseModel):
    is_enabled: bool


class ActionError(BaseModel):
    action: int
    error: str


class RunOut(FromModel):
    id: UUID
    ticket: str
    """Its key."""
    event: TriggerKind
    outcome: Outcome
    errors: list[ActionError]
    created_at: datetime


class TrialIn(BaseModel):
    rule: RuleIn
    ticket: Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)]
    """The key of a ticket in this project."""


class TrialAction(BaseModel):
    error: str | None
    subject: str | None
    """With the values of the ticket, like `text`."""
    text: str | None


class TrialOut(BaseModel):
    """What would happen if the rule was set off now, by a person."""

    matches: bool
    conditions: list[bool]
    actions: list[TrialAction]
    """Empty if the conditions are not met."""
