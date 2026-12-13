"""Which fields of a Jira project can be exchanged, and how Jira writes their values."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from supportapp_connectors import (
    Choice,
    FieldKind,
    FieldPurpose,
    FieldValue,
    RemoteField,
    RemotePerson,
    RemoteRejected,
)
from supportapp_jira.to_adf import clean, to_adf
from supportapp_jira.to_markdown import to_markdown

_STANDARD: dict[str, tuple[FieldKind, FieldPurpose | None]] = {
    "summary": (FieldKind.TEXT, FieldPurpose.TITLE),
    "description": (FieldKind.MARKDOWN, FieldPurpose.DESCRIPTION),
    "environment": (FieldKind.MARKDOWN, None),
    "priority": (FieldKind.CHOICE, FieldPurpose.PRIORITY),
    "assignee": (FieldKind.PERSON, FieldPurpose.ASSIGNEE),
    "reporter": (FieldKind.PERSON, FieldPurpose.REQUESTER),
    "duedate": (FieldKind.DATE, None),
}
_CUSTOM_TYPES = "com.atlassian.jira.plugin.system.customfieldtypes:"
_CUSTOM = {
    ("string", "textfield"): FieldKind.TEXT,
    ("string", "url"): FieldKind.TEXT,
    ("string", "textarea"): FieldKind.MARKDOWN,
    ("number", "float"): FieldKind.NUMBER,
    ("date", "datepicker"): FieldKind.DATE,
    ("datetime", "datetime"): FieldKind.DATETIME,
    ("option", "select"): FieldKind.CHOICE,
    ("option", "radiobuttons"): FieldKind.CHOICE,
    ("user", "userpicker"): FieldKind.PERSON,
    ("array", "multicheckboxes"): FieldKind.BOOLEAN,
}


@dataclass(frozen=True, slots=True)
class Field:
    remote: RemoteField
    types: frozenset[str]
    """The types of ticket that have it when they are created."""
    checkbox: str | None = None
    """The only option of a field with checkboxes, which makes it a yes or no."""


@dataclass(frozen=True, slots=True)
class Schema:
    fields: dict[str, Field]
    types: frozenset[str]
    default_type: str
    types_with_labels: frozenset[str]
    """The types whose tickets can have labels when they are created."""


def _kind(field: Mapping[str, Any]) -> FieldKind | None:
    if standard := _STANDARD.get(field["fieldId"]):
        return standard[0]
    schema = field.get("schema") or {}
    custom = str(schema.get("custom") or "")
    if custom and not custom.startswith(_CUSTOM_TYPES):
        # Those of apps have rules of their own. Numbers are the same everywhere, such as points.
        return FieldKind.NUMBER if schema.get("type") == "number" else None
    return _CUSTOM.get((str(schema.get("type")), custom.removeprefix(_CUSTOM_TYPES)))


def merge_fields(by_type: Mapping[str, list[dict[str, Any]]], default_type: str) -> list[Field]:
    """Each type of ticket in Jira has fields of its own. A project here has one list."""
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for type_id, metadata in by_type.items():
        for item in metadata:
            found.setdefault(item["fieldId"], {})[type_id] = item

    result = []
    for field_id, uses in found.items():
        any_use = next(iter(uses.values()))
        kind = _kind(any_use)
        if kind is None:
            continue
        options = {
            str(option["id"]): str(option.get("name") or option.get("value") or option["id"])
            for use in uses.values()
            for option in use.get("allowedValues") or []
            if isinstance(option, dict) and "id" in option
        }
        if kind is FieldKind.BOOLEAN and len(options) != 1:
            continue
        # The type that is used if nothing else is chosen decides what must be given.
        usual = uses.get(default_type, {})
        required = bool(usual.get("required")) and not usual.get("hasDefaultValue")
        standard = _STANDARD.get(field_id)
        remote = RemoteField(
            id=field_id,
            name=any_use.get("name") or field_id,
            kind=kind,
            purpose=standard[1] if standard else None,
            writable=any("set" in (use.get("operations") or []) for use in uses.values()),
            # Jira uses the account if no reporter is given.
            required=required and field_id != "reporter",
            choices=tuple(Choice(id=key, name=name) for key, name in options.items())
            if kind is FieldKind.CHOICE
            else (),
        )
        checkbox = next(iter(options)) if kind is FieldKind.BOOLEAN else None
        result.append(Field(remote, frozenset(uses), checkbox))
    return result


def unique_choices(items: Iterable[Mapping[str, Any]]) -> tuple[Choice, ...]:
    names = {str(item["id"]): str(item["name"]) for item in items}
    return tuple(Choice(id=key, name=name) for key, name in names.items())


def person(user: object) -> RemotePerson:
    if not isinstance(user, dict) or not user.get("accountId"):
        return RemotePerson(id="", name="Anonymous")
    account_id = str(user["accountId"])
    return RemotePerson(
        id=account_id,
        name=user.get("displayName") or account_id,
        email=user.get("emailAddress") or None,
    )


def read_value(field: Field, value: Any) -> FieldValue:
    if field.remote.kind is FieldKind.BOOLEAN:
        return bool(value)
    if value is None or value == "":
        return None
    match field.remote.kind:
        case FieldKind.MARKDOWN:
            return to_markdown(value) or None
        case FieldKind.NUMBER:
            return int(value) if float(value).is_integer() else float(value)
        case FieldKind.DATETIME:
            return datetime.fromisoformat(value).astimezone(UTC).isoformat()
        case FieldKind.CHOICE:
            return str(value["id"])
        case FieldKind.PERSON:
            return str(value["accountId"])
        case _:
            return clean(str(value))


def write_value(field: Field, value: FieldValue) -> Any:
    if not field.remote.writable:
        raise RemoteRejected(f"{field.remote.name} cannot be changed in Jira.")
    if field.remote.kind is FieldKind.BOOLEAN:
        return [{"id": field.checkbox}] if value else []
    if value is None:
        return None
    text = clean(str(value))
    try:
        match field.remote.kind:
            case FieldKind.MARKDOWN:
                document = to_adf(text)
                return document if document["content"] else None
            case FieldKind.NUMBER:
                return float(text)
            case FieldKind.DATE:
                return date.fromisoformat(text).isoformat()
            case FieldKind.DATETIME:
                time = datetime.fromisoformat(text)
                time = time.replace(tzinfo=UTC) if time.tzinfo is None else time.astimezone(UTC)
                return time.strftime("%Y-%m-%dT%H:%M:%S.000+0000")
            case FieldKind.CHOICE:
                return {"id": text}
            case FieldKind.PERSON:
                return {"accountId": text}
            case _:
                return " ".join(text.splitlines()) or None  # Jira refuses a second line.
    except ValueError as error:
        raise RemoteRejected(f"{text[:50]} is not a value for {field.remote.name}.") from error
