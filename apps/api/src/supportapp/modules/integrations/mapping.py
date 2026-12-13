"""Which fields belong together, suggestions for it, and a preview of the result."""

from collections.abc import Iterable
from dataclasses import asdict
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.integrations import clock
from supportapp.modules.integrations.connectors import AnyConnector
from supportapp.modules.integrations.incoming import BEGINNING
from supportapp.modules.integrations.local import Desk, load_desk, load_rules
from supportapp.modules.integrations.models import (
    ConflictRule,
    Direction,
    ExternalLink,
    FieldMapping,
    ProjectLink,
)
from supportapp.modules.integrations.run import call
from supportapp.modules.integrations.schemas import (
    ChoiceOut,
    LocalFieldOut,
    MappingIn,
    MappingOut,
    PreviewOut,
    PreviewTicket,
    PreviewValue,
    RemoteFieldOut,
    Unmapped,
)
from supportapp.modules.integrations.values import (
    CUSTOM,
    CUSTOM_FIELDS,
    PURPOSES,
    REQUESTER,
    STANDARD_FIELDS,
    CannotTranslateError,
    Rule,
    Value,
    normalise,
    shorten,
    to_local,
)
from supportapp.modules.projects.models import FieldType
from supportapp_connectors import FieldKind, RemoteField, RemoteTicket

EXAMPLES = 5
COUNTED_PAGES = 5
MAX_VALUE_LENGTH = 300


def pack_fields(fields: Iterable[RemoteField]) -> list[dict[str, Any]]:
    return [asdict(field) for field in fields]


def _local_fields(desk: Desk) -> list[LocalFieldOut]:
    def choices(name: str) -> list[ChoiceOut]:
        return [ChoiceOut(id=key, name=text) for key, text in desk.choices(name).items()]

    standard = [
        LocalFieldOut(id=name, name=None, kinds=list(kinds), choices=choices(name))
        for name, kinds in STANDARD_FIELDS.items()
    ]
    custom = [
        LocalFieldOut(
            id=name,
            name=row.name,
            kinds=list(CUSTOM_FIELDS[row.type]),
            choices=choices(name) if row.type is FieldType.SELECT else [],
        )
        for name, row in desk.fields.items()
    ]
    return standard + custom


def _by_name(one: Iterable[ChoiceOut], other: Iterable[ChoiceOut]) -> dict[str, str]:
    names = {choice.name.casefold(): choice.id for choice in other}
    return {
        choice.id: names[choice.name.casefold()]
        for choice in one
        if choice.name.casefold() in names
    }


def suggest(
    local_fields: list[LocalFieldOut], remote_fields: list[RemoteFieldOut], taken: set[str]
) -> list[MappingIn]:
    """By what the connector knows about a field, or the same name."""
    suggestions = []
    used = set(taken)
    by_purpose = {field.purpose: field for field in remote_fields if field.purpose}
    for local in local_fields:
        if local.id in used:
            continue
        purpose = next((key for key, name in PURPOSES.items() if name == local.id), None)
        remote = by_purpose.get(purpose) if purpose else None
        if remote is None and purpose is None:
            name = (local.name or local.id).casefold()
            remote = next((item for item in remote_fields if item.name.casefold() == name), None)
        if remote is None or remote.kind not in local.kinds or remote.id in used:
            continue
        used |= {local.id, remote.id}
        suggestions.append(
            MappingIn(
                local_field=local.id,
                remote_field=remote.id,
                direction=Direction.BOTH if remote.writable else Direction.IN,
                conflict=ConflictRule.NEWEST,
                to_local=_by_name(remote.choices, local.choices),
                to_remote=_by_name(local.choices, remote.choices),
            )
        )
    return suggestions


async def show_mapping(session: AsyncSession, link: ProjectLink, problem: str | None) -> MappingOut:
    desk = await load_desk(session, link.project_id)
    local_fields = _local_fields(desk)
    remote_fields = [RemoteFieldOut.model_validate(field) for field in link.remote_fields]
    known = {field.id for field in local_fields}
    mappings = [
        MappingIn.model_validate(row, from_attributes=True)
        for row in link.mappings
        if row.local_field in known
    ]
    taken = {row.local_field for row in mappings} | {row.remote_field for row in mappings}
    return MappingOut(
        local_fields=local_fields,
        remote_fields=remote_fields,
        mappings=mappings,
        suggestions=suggest(local_fields, remote_fields, taken),
        problem=problem,
    )


def _invalid(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def _check(mapping: MappingIn, local: LocalFieldOut | None, remote: RemoteFieldOut | None) -> None:
    if local is None:
        raise _invalid(f"there is no field {mapping.local_field} here")
    if remote is None:
        raise _invalid(f"there is no field {mapping.remote_field} in the other system")
    if remote.kind not in local.kinds:
        raise _invalid(f"{remote.name} does not fit {local.name or local.id}")
    ours, theirs = {row.id for row in local.choices}, {row.id for row in remote.choices}
    if not (
        mapping.to_local.keys() <= theirs
        and set(mapping.to_local.values()) <= ours
        and mapping.to_remote.keys() <= ours
        and set(mapping.to_remote.values()) <= theirs
    ):
        raise _invalid(f"{remote.name}: one of the values does not exist")


async def replace_mappings(
    session: AsyncSession, link: ProjectLink, mappings: list[MappingIn]
) -> None:
    """`link` must have been read with a lock."""
    desk = await load_desk(session, link.project_id)
    local_fields = {field.id: field for field in _local_fields(desk)}
    remote_fields = {
        field["id"]: RemoteFieldOut.model_validate(field) for field in link.remote_fields
    }
    for names in ([m.local_field for m in mappings], [m.remote_field for m in mappings]):
        if len(set(names)) != len(names):
            raise _invalid("each field can only be used once")
    before = {row.local_field: row.remote_field for row in link.mappings}
    rows = []
    for position, mapping in enumerate(mappings):
        remote = remote_fields.get(mapping.remote_field)
        _check(mapping, local_fields.get(mapping.local_field), remote)
        values = mapping.model_dump() | {"position": position}
        if remote is not None and not remote.writable:
            values["direction"] = Direction.IN
        rows.append(FieldMapping(**values))
    link.mappings = []
    await session.flush()
    link.mappings = rows
    await session.flush()

    linked = ExternalLink.project_link_id == link.id
    for mapping in mappings:
        if before.get(mapping.local_field, mapping.remote_field) != mapping.remote_field:
            # What was remembered belongs to another field there.
            values = {
                "bases": ExternalLink.bases.op("-")(mapping.local_field),
                "sending": ExternalLink.sending.op("-")(mapping.local_field),
            }
            await session.execute(update(ExternalLink).where(linked).values(values))
    # Perhaps these work now.
    await session.execute(
        update(ExternalLink)
        .where(linked, ExternalLink.problems != {})
        .values(due_at=clock.now(), requests=ExternalLink.requests + 1)
    )


# Preview


def find_unmapped(link: ProjectLink, rules: list[Rule], desk: Desk) -> list[Unmapped]:
    """Values that cannot be copied. Tickets that have one keep what they had before."""
    result = []
    for rule in rules:
        if rule.kind is not FieldKind.CHOICE:
            continue
        ours = desk.choices(rule.field)
        to_local_missing = [
            name for key, name in rule.choice_names.items() if key not in rule.to_local
        ]
        to_remote_missing = [name for key, name in ours.items() if key not in rule.to_remote]
        missing = Unmapped(
            field=rule.field,
            name=rule.label if rule.field.startswith(CUSTOM) else None,
            to_local=to_local_missing if rule.incoming else [],
            to_remote=to_remote_missing if rule.outgoing else [],
        )
        if missing.to_local or missing.to_remote:
            result.append(missing)
    return result


def find_missing_required(link: ProjectLink, rules: list[Rule]) -> list[str]:
    if not link.direction.outgoing:
        return []
    sent = {rule.remote_field for rule in rules if rule.outgoing}
    return [
        field["name"]
        for field in link.remote_fields
        if field["required"] and field["writable"] and field["id"] not in sent
    ]


def _show_value(rule: Rule, desk: Desk, remote: RemoteTicket, value: Value) -> str:
    if rule.kind is FieldKind.PERSON:
        person = remote.people.get(str(remote.fields.get(rule.remote_field)))
        return person.name if person else ""
    if value is None:
        return ""
    return shorten(desk.choices(rule.field).get(str(value), str(value)), MAX_VALUE_LENGTH)


def _example(remote: RemoteTicket, rules: list[Rule], desk: Desk) -> PreviewTicket:
    values, problems = [], []
    for rule in rules:
        if not rule.incoming:
            continue
        there = normalise(rule, remote.fields.get(rule.remote_field))
        try:
            value = to_local(rule, there, lambda person: None)
            if rule.field != REQUESTER and rule.kind is not FieldKind.PERSON:
                desk.check(rule, value)
        except CannotTranslateError as error:
            problems.append(f"{rule.label}: {error}")
            continue
        name = rule.label if rule.field.startswith(CUSTOM) else None
        text = _show_value(rule, desk, remote, value)
        values.append(PreviewValue(field=rule.field, name=name, value=text))
    return PreviewTicket(
        remote_key=remote.key, remote_url=remote.url, values=values, problems=problems
    )


async def read_examples(
    connector: AnyConnector, scope: str
) -> tuple[int, bool, list[RemoteTicket]]:
    """How many tickets there are, whether there are more, and a few of them. Only reads."""
    found: dict[str, datetime] = {}
    page: str | None = None
    for _ in range(COUNTED_PAGES):
        result = await call(connector.list_changed(scope, BEGINNING, page))
        found |= {item.ticket_id: item.updated_at for item in result.items}
        page = result.next_page
        if page is None:
            break
    newest = sorted(found, key=lambda ticket_id: found[ticket_id], reverse=True)[:EXAMPLES]
    examples = [await call(connector.fetch_ticket(ticket_id)) for ticket_id in newest]
    return len(found), page is not None, examples


async def make_preview(
    session: AsyncSession,
    link: ProjectLink,
    found: int,
    is_more: bool,
    examples: list[RemoteTicket],
    problem: str | None,
) -> PreviewOut:
    desk = await load_desk(session, link.project_id)
    rules = load_rules(link, desk)
    return PreviewOut(
        found=found,
        is_more=is_more,
        examples=[_example(remote, rules, desk) for remote in examples],
        unmapped=find_unmapped(link, rules, desk),
        missing_required=find_missing_required(link, rules),
        problem=problem,
    )
