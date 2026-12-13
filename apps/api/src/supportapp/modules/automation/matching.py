"""Whether a rule applies to a ticket."""

import re
from uuid import UUID

from supportapp.modules.automation.references import field_id
from supportapp.modules.automation.schemas import CUSTOM, Condition, Operator, RuleIn, TriggerKind
from supportapp.modules.projects.models import CustomField, FieldType
from supportapp.modules.tickets.models import Ticket

type Value = str | int | float | bool | None


def event_names(rule: RuleIn) -> list[str]:
    """What can set off the rule, as compared by `changed_names` and the subscriber. All custom
    fields have the same name here."""
    names = set()
    for trigger in rule.triggers:
        if trigger.kind is TriggerKind.CHANGED and trigger.field:
            custom = trigger.field.startswith(CUSTOM)
            names.add(f"changed:{CUSTOM if custom else trigger.field}")
        elif not trigger.kind.is_timed:
            names.add(trigger.kind.value)
    return sorted(names)


def changed_names(changed_fields: list[str]) -> list[str]:
    """`changed_fields` are named as in the history."""
    names = {f"changed:{CUSTOM if field.startswith(CUSTOM) else field}" for field in changed_fields}
    return [TriggerKind.CHANGED.value, *sorted(names)]


def is_set_off(
    rule: RuleIn, event: str, changed_fields: list[str], fields: dict[UUID, CustomField]
) -> bool:
    """By something that happened. Time is checked elsewhere."""
    for trigger in rule.triggers:
        if trigger.kind != event:
            continue
        if trigger.field is None:
            return True
        name = trigger.field
        if custom := field_id(name):
            # The history has the names of custom fields, and not their IDs.
            name = f"{CUSTOM}{fields[custom].name}"
        if name in changed_fields:
            return True
    return False


def _current(
    ticket: Ticket, name: str, origin: str | None, fields: dict[UUID, CustomField]
) -> Value:
    """The value to compare. IDs are texts."""
    if custom := field_id(name):
        value: Value = ticket.custom_fields.get(str(custom))
        is_checkbox = fields[custom].type is FieldType.CHECKBOX
        return False if value is None and is_checkbox else value
    match name:
        case "origin":
            return origin.partition(":")[0] if origin else None
        case "category":
            return ticket.status_category
        case "type" | "status" | "assignee" | "team" | "customer_org":
            related = getattr(ticket, name)
            return None if related is None else str(related.id)
        case _:
            found: Value = getattr(ticket, name)
            return found


def _same(current: Value, wanted: Value) -> bool:
    if isinstance(current, str) and isinstance(wanted, str):
        return current.casefold() == wanted.strip().casefold()
    return current is not None and current == wanted


def _has_words(text: str, words: str) -> bool:
    pattern = r"\s+".join(re.escape(word) for word in words.casefold().split())
    return re.search(rf"(?<!\w){pattern}(?!\w)", text.casefold()) is not None


def is_met(
    condition: Condition, ticket: Ticket, origin: str | None, fields: dict[UUID, CustomField]
) -> bool:
    current = _current(ticket, condition.field, origin, fields)
    match condition.operator:
        case Operator.IS:
            return any(_same(current, value) for value in condition.values)
        case Operator.IS_NOT:
            return not any(_same(current, value) for value in condition.values)
        case Operator.EMPTY:
            return current is None
        case Operator.NOT_EMPTY:
            return current is not None
        case Operator.CONTAINS:
            return any(_has_words(str(current), str(value)) for value in condition.values)
        case Operator.CONTAINS_NOT:
            return not any(_has_words(str(current), str(value)) for value in condition.values)


def combine(rule: RuleIn, results: list[bool]) -> bool:
    if not results:
        return True
    return any(results) if rule.match_any else all(results)


def matches(
    rule: RuleIn, ticket: Ticket, origin: str | None, fields: dict[UUID, CustomField]
) -> bool:
    return combine(rule, [is_met(item, ticket, origin, fields) for item in rule.conditions])
