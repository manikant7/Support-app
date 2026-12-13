"""Which fields a table has. Tables inherit from others, such as incident from task, and most
instances have changed them."""

import re
from dataclasses import dataclass

from supportapp_connectors import (
    Choice,
    FieldKind,
    FieldPurpose,
    RemoteField,
    RemoteNotFound,
    RemoteRejected,
)
from supportapp_servicenow.client import Client, Row

HTML_TYPES = frozenset({"html", "translated_html"})
_KINDS = {
    **dict.fromkeys(("integer", "longint", "decimal", "float"), FieldKind.NUMBER),
    **dict.fromkeys(("glide_date_time", "due_date", "datetime"), FieldKind.DATETIME),
    **dict.fromkeys(HTML_TYPES, FieldKind.MARKDOWN),
    **dict.fromkeys(
        ("string", "string_full_utf8", "choice", "translated_text", "translated_field"),
        FieldKind.TEXT,
    ),
    **dict.fromkeys(("url", "email", "ph_number", "phone_number_e164"), FieldKind.TEXT),
    "boolean": FieldKind.BOOLEAN,
    "glide_date": FieldKind.DATE,
}
_PURPOSES = {
    "short_description": (FieldPurpose.TITLE, FieldKind.TEXT),
    "description": (FieldPurpose.DESCRIPTION, FieldKind.MARKDOWN),
    "state": (FieldPurpose.STATUS, FieldKind.CHOICE),
    "priority": (FieldPurpose.PRIORITY, FieldKind.CHOICE),
    "assigned_to": (FieldPurpose.ASSIGNEE, FieldKind.PERSON),
}
_REQUESTERS = ("caller_id", "requested_for", "requested_by")
# The key, what this connector uses itself, and old copies of "state".
_LEFT_OUT = frozenset(
    {"number", "correlation_id", "correlation_display", "incident_state", "problem_state"}
)
# ServiceNow sets these itself when something else changes.
_CALCULATED = frozenset(
    {
        *("active", "activity_due", "approval_set", "business_stc", "calendar_stc"),
        *("child_incidents", "closed_at", "closed_by", "escalation", "made_sla", "opened_at"),
        *("opened_by", "reassignment_count", "reopen_count", "reopened_by", "reopened_time"),
        *("resolved_at", "resolved_by", "sla_due"),
    }
)
# In these, priority lookup rules derive it from impact and urgency.
_CALCULATED_PRIORITY = frozenset({"incident", "problem"})


@dataclass(frozen=True, slots=True)
class Column:
    field: RemoteField
    type: str
    max_length: int


@dataclass(frozen=True, slots=True)
class Schema:
    columns: dict[str, Column]
    elements: frozenset[str]
    """All of the table's columns, also those that are not supported."""


def is_table_name(value: str) -> bool:
    return re.fullmatch(r"[a-z][a-z0-9_]{0,79}", value) is not None


async def _ancestry(client: Client, table: str) -> list[str]:
    """The table and those that it inherits from, up to task."""
    if not is_table_name(table):
        raise RemoteNotFound(f'"{table[:100]}" is not the name of a table')
    parents = [".".join(["super_class"] * depth + ["name"]) for depth in range(1, 8)]
    page = await client.page(
        "table/sys_db_object", f"name={table}", ",".join(["name", *parents]), limit=2
    )
    rows = [row for row in page.rows if row.get("name") == table]
    if not rows:
        raise RemoteNotFound(
            f'There is no table "{table}", or the integration user cannot read sys_db_object'
        )
    names = [table, *(str(rows[0].get(parent) or "") for parent in parents)]
    if "task" not in names:
        raise RemoteRejected(f'The table "{table}" does not extend task')
    return names[: names.index("task") + 1]


def _choices(rows: list[Row], tables: list[str]) -> dict[str, tuple[Choice, ...]]:
    """Choices for a table replace all that it would inherit, even if they are inactive."""
    found: dict[str, dict[str, Choice]] = {}
    for table in tables:
        own: dict[str, dict[str, Choice]] = {}
        for row in rows:
            if row.get("name") != table:
                continue
            choices = own.setdefault(row["element"], {})
            value = row.get("value") or ""
            if value not in ("", "NULL_OVERRIDE") and row.get("inactive") != "true":
                # One that depends on another field can occur several times.
                choices.setdefault(value, Choice(value, row.get("label") or value))
        found = {**own, **found}
    return {element: tuple(choices.values()) for element, choices in found.items()}


def _column(
    row: Row, tables: list[str], choices: tuple[Choice, ...], requester: str | None
) -> Column | None:
    name, type_ = row["element"], row.get("internal_type") or ""
    length = row.get("max_length") or ""
    max_length = int(length) if length.isdecimal() and int(length) > 0 else 40
    if type_ == "reference":
        if row.get("reference") != "sys_user":
            return None
        kind = FieldKind.PERSON
    elif type_ not in _KINDS:
        return None
    else:
        kind = _KINDS[type_]
        # 2 only suggests values.
        if choices and (row.get("choice") in ("1", "3") or type_ == "choice"):
            kind = FieldKind.CHOICE
        elif kind is FieldKind.TEXT and max_length > 255:
            kind = FieldKind.MARKDOWN
    if name == requester:
        purpose = FieldPurpose.REQUESTER if kind is FieldKind.PERSON else None
    else:
        expected = _PURPOSES.get(name)
        purpose = expected[0] if expected and expected[1] is kind else None
    calculated = name in _CALCULATED or (
        name == "priority" and not _CALCULATED_PRIORITY.isdisjoint(tables)
    )
    field = RemoteField(
        id=name,
        name=row.get("column_label") or name,
        kind=kind,
        purpose=purpose,
        writable=not calculated and "true" not in (row.get("read_only"), row.get("virtual")),
        required=row.get("mandatory") == "true" and not row.get("default_value"),
        choices=choices if kind is FieldKind.CHOICE else (),
    )
    return Column(field, type_, max_length)


async def read_schema(client: Client, table: str, language: str) -> Schema:
    tables = await _ancestry(client, table)
    names = ",".join(tables)
    entries = await client.all_rows(
        "table/sys_dictionary",
        f"nameIN{names}^active=true^ORDERBYsys_id",
        "name,element,column_label,internal_type,reference,max_length,mandatory,read_only,virtual,"
        "choice,default_value",
    )
    choice_rows = await client.all_rows(
        "table/sys_choice",
        f"nameIN{names}^language={language}^ORDERBYsequence^ORDERBYsys_id",
        "name,element,value,label,inactive",
    )
    nearest: dict[str, Row] = {}
    for parent in tables:
        for row in entries:
            if row.get("name") == parent and row.get("element"):
                nearest.setdefault(row["element"], row)
    if "short_description" not in nearest:
        raise RemoteRejected("The integration user is not allowed to read sys_dictionary")
    choices = _choices(choice_rows, tables)
    requester = next((name for name in _REQUESTERS if name in nearest), None)
    columns = {}
    for name, row in sorted(nearest.items()):
        if name in _LEFT_OUT or name.startswith("sys_"):
            continue
        column = _column(row, tables, choices.get(name, ()), requester)
        if column is not None:
            columns[name] = column
    if "state" not in columns or columns["state"].field.purpose is None:
        raise RemoteRejected(
            f'No choices for state were found in the language "{language}", or the integration '
            "user is not allowed to read sys_choice"
        )
    return Schema(columns, frozenset(nearest))
