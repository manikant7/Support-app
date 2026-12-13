from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, JsonValue

from supportapp.core.types import LongText, Name, RequiredLongText, SearchText
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.projects.models import Priority, StatusCategory
from supportapp.modules.projects.schemas import ProjectKey, StatusOut
from supportapp.modules.tickets.models import Level, Metric, TimerState, Visibility


class TimerOut(FromModel):
    metric: Metric
    state: TimerState
    target_minutes: int
    due_at: datetime | None
    """Only while running."""
    remaining_seconds: int
    """Working time left when the timer last stopped. Negative if it took too long."""


class TicketSummary(FromModel):
    key: str
    title: str
    type: Ref
    status: StatusOut
    priority: Priority
    requester: Ref
    assignee: Ref | None
    team: Ref | None
    customer_org: Ref | None
    created_at: datetime
    updated_at: datetime
    timers: list[TimerOut]
    """Only those with a target. Always empty for customers."""


class TicketOut(TicketSummary):
    description: str
    impact: Level | None
    urgency: Level | None
    custom_fields: dict[UUID, JsonValue]
    """Values by field ID. Customers only get the fields that are open to them."""
    resolved_at: datetime | None
    version: int


class TicketPage(BaseModel):
    items: list[TicketSummary]
    next_cursor: str | None
    """Pass as `cursor` to get the next page. Null on the last page."""


class TicketSort(StrEnum):
    """Newest, most urgent or due soonest first."""

    UPDATED = "updated"
    CREATED = "created"
    PRIORITY = "priority"
    DUE = "due"


class TicketFilters(BaseModel):
    project: ProjectKey | None = None
    status: list[StatusCategory] = []
    type: UUID | None = None
    priority: list[Priority] = []
    assignee: Literal["me", "none"] | UUID | None = None
    team: UUID | None = None
    q: SearchText = ""


class TicketCreate(BaseModel):
    """Customers may only send project, title, description and custom_fields."""

    project: ProjectKey
    title: Name
    description: LongText = ""
    type_id: UUID | None = None
    """Defaults to the project's first type."""
    impact: Level | None = None
    urgency: Level | None = None
    priority: Priority = Priority.NORMAL
    """Ignored if both impact and urgency are given, because they determine it."""
    custom_fields: dict[UUID, JsonValue] = {}
    """Values by field ID. All required fields that you can see must be included."""
    requester_id: UUID | None = None
    """Defaults to you."""
    assignee_id: UUID | None = None
    team_id: UUID | None = None


class TicketUpdate(BaseModel):
    """Only the fields that are sent are changed. Apart from null, defaults are never used."""

    version: int
    """The version you are editing. If it is no longer current, the edit is refused."""
    title: Name = ""
    description: LongText = ""
    type_id: UUID = UUID(int=0)
    status_id: UUID = UUID(int=0)
    impact: Level | None = None
    urgency: Level | None = None
    priority: Priority = Priority.NORMAL
    """Cannot be changed while impact and urgency are both set, because they determine it."""
    custom_fields: dict[UUID, JsonValue] = {}
    """Only the fields that are included are changed. Null empties one."""
    assignee_id: UUID | None = None
    team_id: UUID | None = None


class CommentCreate(BaseModel):
    body: RequiredLongText
    """Markdown. `[@Name](mention:ID)` mentions someone, at most 20 people. It becomes plain text if
    that person cannot read the comment."""
    visibility: Visibility
    """Has no default, so that an internal note is never published by omission."""


class CommentOut(FromModel):
    id: UUID
    author: Ref
    author_name: str | None
    """Show this instead, if it is set. The author then is what brought it, such as a connection."""
    visibility: Visibility
    body: str
    created_at: datetime


class Mentionable(FromModel):
    id: UUID
    name: str
    email: str | None
    """Only shown to staff."""


class MentionableOut(BaseModel):
    people: list[Mentionable]
    is_complete: bool
    """Whether these are all who match. If so, a longer text needs no new request."""


class AttachmentOut(FromModel):
    id: UUID
    author: Ref
    author_name: str | None
    """Show this instead, if it is set. The author then is what brought it, such as a connection."""
    visibility: Visibility
    filename: str
    size: int
    is_image: bool
    created_at: datetime


class FieldChange(BaseModel):
    field: str
    old: str | None
    new: str | None


class HistoryEntryOut(FromModel):
    id: UUID
    actor: Ref
    changes: list[FieldChange]
    """Empty when the ticket was created."""
    created_at: datetime
