"""Translates and compares the values of fields. Needs neither a database nor a connection.

A value is what JSON can hold. Empty is always None. Things with an ID, such as a status or a
person, are given by the ID as text.
"""

import dataclasses
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum, auto
from typing import Any

from supportapp.modules.integrations.models import ConflictRule, Side
from supportapp.modules.projects.models import FieldType
from supportapp.modules.projects.workflow import MAX_TEXT_VALUE
from supportapp_connectors import FieldKind, FieldPurpose, FieldValue

type Value = FieldValue

TITLE = "title"
DESCRIPTION = "description"
STATUS = "status"
PRIORITY = "priority"
IMPACT = "impact"
URGENCY = "urgency"
TYPE = "type"
ASSIGNEE = "assignee"
TEAM = "team"
REQUESTER = "requester"
CUSTOM = "custom:"

MAX_TITLE = 200
MAX_TEXT = 50_000
MIN_CUT = 50
"""Less is not enough to recognise a text that was cut off."""
MISSING = object()

STANDARD_FIELDS: dict[str, tuple[FieldKind, ...]] = {
    TITLE: (FieldKind.TEXT, FieldKind.MARKDOWN),
    DESCRIPTION: (FieldKind.MARKDOWN, FieldKind.TEXT),
    STATUS: (FieldKind.CHOICE,),
    PRIORITY: (FieldKind.CHOICE,),
    IMPACT: (FieldKind.CHOICE,),
    URGENCY: (FieldKind.CHOICE,),
    TYPE: (FieldKind.CHOICE,),
    ASSIGNEE: (FieldKind.PERSON,),
    TEAM: (FieldKind.CHOICE,),
    REQUESTER: (FieldKind.PERSON,),
}
CUSTOM_FIELDS: dict[FieldType, tuple[FieldKind, ...]] = {
    FieldType.TEXT: (FieldKind.TEXT, FieldKind.MARKDOWN),
    FieldType.NUMBER: (FieldKind.NUMBER,),
    FieldType.DATE: (FieldKind.DATE, FieldKind.DATETIME),
    FieldType.SELECT: (FieldKind.CHOICE,),
    FieldType.CHECKBOX: (FieldKind.BOOLEAN,),
}
PURPOSES = {
    FieldPurpose.TITLE: TITLE,
    FieldPurpose.DESCRIPTION: DESCRIPTION,
    FieldPurpose.STATUS: STATUS,
    FieldPurpose.PRIORITY: PRIORITY,
    FieldPurpose.TYPE: TYPE,
    FieldPurpose.ASSIGNEE: ASSIGNEE,
    FieldPurpose.REQUESTER: REQUESTER,
}
NEVER_EMPTY = {TITLE, STATUS, PRIORITY, TYPE}


class CannotTranslateError(Exception):
    """The message is for people."""


@dataclass(frozen=True, slots=True)
class Rule:
    """How one field is synchronised."""

    field: str
    label: str
    """What people call it."""
    remote_field: str
    kind: FieldKind
    custom_type: FieldType | None
    incoming: bool
    outgoing: bool
    conflict: ConflictRule
    to_local: Mapping[str, str] = dataclasses.field(default_factory=dict)
    to_remote: Mapping[str, str] = dataclasses.field(default_factory=dict)
    choice_names: Mapping[str, str] = dataclasses.field(default_factory=dict)
    """Of remote choices, by ID."""

    @property
    def limit(self) -> int:
        """How long a text can be here."""
        if self.field == TITLE:
            return MAX_TITLE
        return MAX_TEXT if self.field == DESCRIPTION else MAX_TEXT_VALUE

    @property
    def is_text(self) -> bool:
        return self.kind in (FieldKind.TEXT, FieldKind.MARKDOWN)


def same(one: object, other: object) -> bool:
    """Equality that does not take True for 1."""
    if isinstance(one, bool) is not isinstance(other, bool):
        return False
    return one == other


def clean_text(value: object) -> str:
    """Without what cannot be stored here."""
    text = str(value).replace("\x00", "").replace("\r\n", "\n").strip()
    return text.encode("utf-8", "replace").decode()


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def normalise(rule: Rule, remote: Value) -> Value:
    """A remote value in the form that is compared and stored."""
    if isinstance(remote, str):
        # PostgreSQL cannot store these.
        remote = remote.replace("\x00", "").encode("utf-8", "replace").decode()
    if rule.kind is FieldKind.BOOLEAN:
        return bool(remote)
    if rule.kind is FieldKind.NUMBER and isinstance(remote, float) and remote.is_integer():
        return int(remote)
    return None if remote == "" else remote


def to_local(rule: Rule, remote: Value, find_user: Callable[[str], str | None]) -> Value:
    """`find_user` gives the ID of the user here for the ID of a remote person, if there is one.
    Nobody is the right answer for a person without an account: whoever was there before is no
    longer responsible."""
    if remote is None:
        if rule.field in NEVER_EMPTY:
            raise CannotTranslateError("it is empty there, but must have a value here")
        return None
    match rule.kind:
        case FieldKind.CHOICE:
            local = rule.to_local.get(str(remote))
            if local is None:
                name = rule.choice_names.get(str(remote), str(remote))
                raise CannotTranslateError(f"“{name}” is not mapped to a value here")
            return local
        case FieldKind.PERSON:
            return find_user(str(remote))
        case FieldKind.DATETIME:
            return datetime.fromisoformat(str(remote)).astimezone(UTC).date().isoformat()
        case FieldKind.TEXT | FieldKind.MARKDOWN:
            text = clean_text(remote)
            if rule.field == TITLE:
                text = " ".join(text.split())
                if not text:
                    raise CannotTranslateError("it is empty there, but must have a value here")
            return shorten(text, rule.limit) or None
        case _:
            return remote


def to_remote(
    rule: Rule, local: Value, current: Value, find_person: Callable[[str], str | None]
) -> Value:
    """`current` is the value that would be replaced. `find_person` gives the ID of the remote
    person for the ID of a user, if there is one."""
    if rule.is_text and isinstance(current, str) and len(clean_text(current)) > rule.limit:
        raise CannotTranslateError("the text there is longer than fits here, and would be cut off")
    if local is None:
        return False if rule.kind is FieldKind.BOOLEAN else None
    match rule.kind:
        case FieldKind.CHOICE:
            remote = rule.to_remote.get(str(local))
            if remote is None:
                raise CannotTranslateError("the value here is not mapped to one there")
            return remote
        case FieldKind.PERSON:
            person = find_person(str(local))
            if person is None:
                raise CannotTranslateError("this person has no known account there")
            return person
        case FieldKind.DATETIME:
            day = date.fromisoformat(str(local))
            return datetime(day.year, day.month, day.day, tzinfo=UTC).isoformat()
        case _:
            return local


def essence(text: str) -> str:
    """What remains of a text whatever a system does with its formatting."""
    plain = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\W_]+", "", plain).casefold() or re.sub(r"\s+", "", plain)


def equivalent(rule: Rule, sent: Value, found: Value) -> bool:
    """Whether `found` can be what the remote system made of `sent`."""
    if rule.is_text and isinstance(sent, str) and isinstance(found, str):
        ours, theirs = essence(sent), essence(found)
        is_cut = found.rstrip().endswith(("…", "...")) and len(theirs) > MIN_CUT
        return ours == theirs or (is_cut and ours.startswith(theirs))
    return same(sent, normalise(rule, found))


class Action(Enum):
    NOTHING = auto()
    AGREE = auto()
    """Both sides already mean the same. Remember that."""
    PULL = auto()
    """Copy the remote value here."""
    PUSH = auto()
    ASK = auto()


def decide(
    rule: Rule,
    base: Mapping[str, Any] | None,
    local: Value,
    remote: Value,
    *,
    agree: bool,
    local_is_newer: bool,
    choice: Side | None = None,
) -> Action:
    """What to do about one field. `choice` is what a person has decided about these values."""
    base = base or {}
    local_changed = not same(base.get("local", MISSING), local)
    remote_changed = not same(base.get("remote", MISSING), remote)
    if not base:
        # Never compared before. An empty side gives way.
        if remote is None and local is not None:
            remote_changed = False
        elif local is None and remote is not None:
            local_changed = False
    if remote is None and rule.field in NEVER_EMPTY:
        remote_changed = False  # It says nothing.
    if not (local_changed or remote_changed):
        return Action.NOTHING
    if agree:
        return Action.AGREE
    if local_changed and remote_changed and rule.incoming and rule.outgoing:
        winner = choice
        if winner is None:
            match rule.conflict:
                case ConflictRule.ASK:
                    return Action.ASK
                case ConflictRule.LOCAL:
                    winner = Side.LOCAL
                case ConflictRule.REMOTE:
                    winner = Side.REMOTE
                case ConflictRule.NEWEST:
                    winner = Side.LOCAL if local_is_newer else Side.REMOTE
        return Action.PUSH if winner is Side.LOCAL else Action.PULL
    if remote_changed and rule.incoming:
        return Action.PULL
    if local_changed and rule.outgoing:
        return Action.PUSH
    return Action.NOTHING
