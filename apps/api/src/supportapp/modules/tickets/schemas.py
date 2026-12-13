from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from supportapp.core.types import LongText, Name, RequiredLongText, SearchText
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.projects.schemas import ProjectKey
from supportapp.modules.tickets.models import Priority, Status, TicketType, Visibility


class TicketSummary(FromModel):
    key: str
    title: str
    type: TicketType
    status: Status
    priority: Priority
    requester: Ref
    assignee: Ref | None
    team: Ref | None
    customer_org: Ref | None
    created_at: datetime
    updated_at: datetime


class TicketOut(TicketSummary):
    description: str
    resolved_at: datetime | None
    version: int


class TicketPage(BaseModel):
    items: list[TicketSummary]
    next_cursor: str | None
    """Pass as `cursor` to get the next page. Null on the last page."""


class TicketSort(StrEnum):
    """Newest or most urgent first."""

    UPDATED = "updated"
    CREATED = "created"
    PRIORITY = "priority"


class TicketFilters(BaseModel):
    project: ProjectKey | None = None
    status: list[Status] = []
    priority: list[Priority] = []
    assignee: Literal["me", "none"] | UUID | None = None
    team: UUID | None = None
    q: SearchText = ""


class TicketCreate(BaseModel):
    """Customers may only send project, title, description and type."""

    project: ProjectKey
    title: Name
    description: LongText = ""
    type: TicketType = TicketType.REQUEST
    priority: Priority = Priority.NORMAL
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
    type: TicketType = TicketType.REQUEST
    status: Status = Status.NEW
    priority: Priority = Priority.NORMAL
    assignee_id: UUID | None = None
    team_id: UUID | None = None


class CommentCreate(BaseModel):
    body: RequiredLongText
    visibility: Visibility
    """Has no default, so that an internal note is never published by omission."""


class CommentOut(FromModel):
    id: UUID
    author: Ref
    visibility: Visibility
    body: str
    created_at: datetime


class AttachmentOut(FromModel):
    id: UUID
    author: Ref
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
