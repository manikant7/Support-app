from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, JsonValue, StringConstraints

from supportapp.core.types import Name
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.integrations.models import (
    ConflictRule,
    Direction,
    ImportMode,
    LinkState,
    LogLevel,
    PauseReason,
    Review,
    Side,
)
from supportapp.modules.projects.schemas import ProjectKey
from supportapp_connectors import FieldKind, FieldPurpose


def _storable(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain null characters")
    return value


Id = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_storable)]

# Connections


class ConnectorOut(BaseModel):
    """An installed connector."""

    kind: str
    name: str
    config_schema: dict[str, Any]
    """JSON schema, from which the form is built."""
    secret_fields: list[str]
    webhooks: bool
    webhook_help: str
    """Markdown."""
    internal_comments: bool
    attachments: bool


class Health(StrEnum):
    UNUSED = "unused"
    """Never contacted."""
    OK = "ok"
    DEGRADED = "degraded"
    """The last attempt failed. It is tried again."""
    LIMITED = "limited"
    """The other system asked for a break."""
    PAUSED = "paused"


class ProjectRef(FromModel):
    key: str
    name: str


class ImportProgress(BaseModel):
    """Of the tickets that existed at the start."""

    is_listed: bool
    """Whether all of them have been found."""
    found: int
    waiting: int


class ProjectLinkOut(FromModel):
    id: UUID
    connection_id: UUID
    remote_scope: str
    remote_name: str
    project: ProjectRef
    direction: Direction
    state: LinkState
    sync_comments: bool
    sync_attachments: bool
    send_internal: bool
    """Whether internal notes are sent, as internal notes. Internal files never are."""
    poll_minutes: int
    import_mode: ImportMode
    started_at: datetime | None
    progress: ImportProgress


class ConnectionOut(BaseModel):
    id: UUID
    kind: str
    connector: str
    """Its name. The kind if it is not installed."""
    name: str
    config: dict[str, JsonValue]
    """Without secrets."""
    stored_secrets: list[str]
    """Names of the secret fields that have a value."""
    webhook_url: str | None
    health: Health
    pause_reason: PauseReason | None
    blocked_until: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    waiting: int
    """Tickets that have to be synchronised."""
    problems: int
    conflicts: int
    links: list[ProjectLinkOut]


class ConnectionCreate(BaseModel):
    kind: Annotated[str, StringConstraints(max_length=50)]
    name: Name
    config: dict[str, JsonValue]


class ConnectionUpdate(BaseModel):
    """Only the fields that are sent are changed. The defaults are never used."""

    name: Name = ""
    config: dict[str, JsonValue] = {}
    """Everything except secrets that stay as they are. If another text changes, such as an address,
    all secrets must be entered again, so that nobody can have them sent elsewhere."""
    clear_secrets: list[str] = []
    paused: bool = False


class TestResult(BaseModel):
    ok: bool
    message: str
    """The name of the account, or what went wrong."""


class ScopeOut(BaseModel):
    id: str
    name: str


class ScopesOut(BaseModel):
    items: list[ScopeOut]
    problem: str | None
    """Why they could not be read."""


# Project links


class ProjectLinkCreate(BaseModel):
    remote_scope: Id
    remote_name: Name
    project: ProjectKey
    direction: Direction = Direction.IN


class ProjectLinkUpdate(BaseModel):
    """Only the fields that are sent are changed. The defaults are never used."""

    direction: Direction = Direction.IN
    sync_comments: bool = True
    sync_attachments: bool = True
    send_internal: bool = False
    poll_minutes: Annotated[int, Field(ge=1, le=1440)] = 5
    paused: bool = False


class StartIn(BaseModel):
    import_mode: ImportMode


class MappingIn(BaseModel):
    local_field: Annotated[str, StringConstraints(min_length=1, max_length=50)]
    remote_field: Id
    direction: Direction = Direction.BOTH
    conflict: ConflictRule = ConflictRule.NEWEST
    to_local: dict[Id, Id] = {}
    """For choices: our value by remote value. Several remote values can have the same."""
    to_remote: dict[Id, Id] = {}


class MappingsIn(BaseModel):
    mappings: Annotated[list[MappingIn], Field(max_length=200)]


class ChoiceOut(BaseModel):
    id: str
    name: str


class LocalFieldOut(BaseModel):
    id: str
    name: str | None
    """Only for custom fields."""
    kinds: list[FieldKind]
    """Of remote fields that fit."""
    choices: list[ChoiceOut]


class RemoteFieldOut(BaseModel):
    id: str
    name: str
    kind: FieldKind
    purpose: FieldPurpose | None
    writable: bool
    """If not, values only come from there."""
    required: bool
    choices: list[ChoiceOut]


class MappingOut(BaseModel):
    local_fields: list[LocalFieldOut]
    remote_fields: list[RemoteFieldOut]
    mappings: list[MappingIn]
    suggestions: list[MappingIn]
    """For fields that are not mapped."""
    problem: str | None
    """Why the remote fields could not be read. Then they are the ones from the last time."""


class PreviewValue(BaseModel):
    field: str
    name: str | None
    value: str


class PreviewTicket(BaseModel):
    remote_key: str
    remote_url: str
    values: list[PreviewValue]
    problems: list[str]


class Unmapped(BaseModel):
    field: str
    name: str | None
    to_local: list[str]
    """Names of remote values without one of ours."""
    to_remote: list[str]


class PreviewOut(BaseModel):
    found: int
    is_more: bool
    """There are more than were counted."""
    examples: list[PreviewTicket]
    unmapped: list[Unmapped]
    missing_required: list[str]
    """Remote fields that new tickets there need, but do not get."""
    problem: str | None


# What happens


class ConflictOut(FromModel):
    id: UUID
    local_field: str
    label: str
    local_text: str
    remote_text: str
    choice: Side | None
    """What a person has decided, until it is carried out."""
    revision: int
    """Increases when one of the values changes."""
    created_at: datetime


class TicketConflictOut(ConflictOut):
    ticket_key: str
    remote_key: str | None
    connection: str


class ConflictChoice(BaseModel):
    side: Side
    revision: int
    """The one you have seen. If it is no longer current, the choice is refused."""


class TicketLinkOut(BaseModel):
    """Where a ticket also exists. Shown to all staff."""

    id: UUID
    connection: str
    connector: str
    remote_key: str | None
    """None until it has been created there."""
    remote_url: str | None
    remote_requester: str | None
    """Who asked, if that person has no account here."""
    last_synced_at: datetime | None
    is_waiting: bool
    is_paused: bool
    review: Review | None
    problems: list[str]
    conflicts: list[ConflictOut]


class IssueOut(BaseModel):
    """A ticket that could not be synchronised completely."""

    id: UUID
    connection: Ref
    ticket_key: str | None
    remote_key: str | None
    remote_url: str | None
    review: Review | None
    problems: list[str]
    retry_at: datetime | None


class IssuesOut(BaseModel):
    items: list[IssueOut]
    total: int


class LogOut(FromModel):
    id: UUID
    connection_id: UUID
    level: LogLevel
    ticket_key: str | None
    remote_key: str | None
    message: str
    created_at: datetime


class LogPage(BaseModel):
    items: list[LogOut]
    next_cursor: UUID | None


class PersonOut(BaseModel):
    id: UUID
    name: str
    email: str | None
    user: Ref | None
    is_chosen: bool
    """By an administrator. Otherwise the user was found by the email address."""


class PersonUpdate(BaseModel):
    user_id: UUID | None
    """None goes back to the email address."""
