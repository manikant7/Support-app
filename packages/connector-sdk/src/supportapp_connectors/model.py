"""Tickets as every connector describes them. Texts are Markdown and times have a time zone."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

type FieldValue = str | int | float | bool | None
"""By kind of field: text and Markdown are strings, dates are ISO 8601 strings, a choice is the ID
of the option and a person the ID of the person. Empty is None, never ""."""


class FieldKind(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    CHOICE = "choice"
    PERSON = "person"


class FieldPurpose(StrEnum):
    """Which field of ours a remote field corresponds to, to suggest a mapping."""

    TITLE = "title"
    DESCRIPTION = "description"
    STATUS = "status"
    PRIORITY = "priority"
    TYPE = "type"
    ASSIGNEE = "assignee"
    REQUESTER = "requester"


@dataclass(frozen=True, slots=True)
class Account:
    """Who the connector is signed in as."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Scope:
    """A part of the remote system that can be linked to one of our projects, such as a Jira
    project or a ServiceNow table."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Choice:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class RemoteField:
    id: str
    name: str
    kind: FieldKind
    purpose: FieldPurpose | None = None
    writable: bool = True
    required: bool = False
    """When creating a ticket."""
    choices: tuple[Choice, ...] = ()
    """Only for choices."""


@dataclass(frozen=True, slots=True)
class RemotePerson:
    id: str
    name: str
    email: str | None = None
    """Many systems hide it."""


@dataclass(frozen=True, slots=True)
class RemoteTicket:
    id: str
    """Never changes, even if the ticket is moved or renamed."""
    key: str
    """What people call it, such as ABC-12."""
    url: str
    scope: str
    created_at: datetime
    updated_at: datetime
    fields: dict[str, FieldValue]
    """By field ID. Has every field of the scope's schema."""
    people: dict[str, RemotePerson] = field(default_factory=dict)
    """Everyone that `fields` refers to, by ID."""


@dataclass(frozen=True, slots=True)
class RemoteComment:
    id: str
    body: str
    internal: bool
    """True unless it is certain that customers may see it."""
    author: RemotePerson
    created_at: datetime
    is_own: bool
    """Written by the account that the connector is signed in as."""
    marker: str | None = None
    """The one given to `add_comment`, if the system can keep it."""


@dataclass(frozen=True, slots=True)
class RemoteAttachment:
    id: str
    filename: str
    content_type: str
    size: int
    author: RemotePerson
    created_at: datetime
    is_own: bool
    internal: bool = True
    """True unless it is certain that customers may see it."""
