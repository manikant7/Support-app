"""Settings of webhooks, and what they send.

A request is a POST with a `Payload` as JSON. It follows https://www.standardwebhooks.com, so its
libraries can check it:

- `webhook-id`: the ID of the event. If the same one comes twice, ignore the second.
- `webhook-timestamp`: when this attempt was made, in seconds since 1970. Refuse old ones.
- `webhook-signature`: "v1," and the Base64 of an HMAC-SHA256 over "{id}.{timestamp}.{body}". Its
  key is the part of the secret after "whsec_", decoded from Base64.

Every answer from 200 to 299 is a success. Events can arrive more than once and in another order.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from supportapp.core.types import Name
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.projects.models import Priority, StatusCategory
from supportapp.modules.projects.schemas import ProjectKey
from supportapp.modules.tickets.models import Level, Visibility
from supportapp.modules.webhooks.models import DeliveryError, DeliveryState, DisabledReason


class EventKind(StrEnum):
    TICKET_CREATED = "ticket.created"
    TICKET_CHANGED = "ticket.changed"
    COMMENT_CREATED = "comment.created"
    ATTACHMENT_CREATED = "attachment.created"


TEST_EVENT = "webhook.test"


# What is sent. Only add to it. Anything else needs a new version.


class TicketPayload(BaseModel):
    """The ticket after the event. Its description and custom fields are not included."""

    id: UUID
    key: str
    title: str
    url: str
    """For staff."""
    project: str
    """Its key."""
    type: Ref
    status: Ref
    status_category: StatusCategory
    priority: Priority
    impact: Level | None
    urgency: Level | None
    requester: Ref
    assignee: Ref | None
    team: Ref | None
    customer_org: Ref | None
    created_at: datetime
    updated_at: datetime


class ChangePayload(BaseModel):
    """As in the history of the ticket."""

    field: str
    """A name, or "custom:" and the name of a custom field."""
    old: str | None
    new: str | None
    old_id: str | None
    """Only for people, teams, statuses and types, like `new_id`."""
    new_id: str | None


class CommentPayload(BaseModel):
    id: UUID
    author: Ref
    author_name: str | None
    """Who really wrote it, if that person has no account."""
    visibility: Visibility
    body: str
    """Markdown."""
    created_at: datetime


class AttachmentPayload(BaseModel):
    """The file itself can be read through the API."""

    id: UUID
    author: Ref
    author_name: str | None
    visibility: Visibility
    filename: str
    size: int
    created_at: datetime


class EventData(BaseModel):
    ticket: TicketPayload
    actor: Ref
    origin: str
    """What caused it: "person", "automation", "email", or "sync:" and the ID of a connection."""
    changes: list[ChangePayload] | None = None
    """Only for ticket.changed."""
    comment: CommentPayload | None = None
    """Only for comment.created."""
    attachment: AttachmentPayload | None = None
    """Only for attachment.created."""


class Payload(BaseModel):
    version: Literal[1] = 1
    id: UUID
    """Equals the header webhook-id."""
    type: str
    """One of `EventKind`, or "webhook.test"."""
    timestamp: datetime
    """When it happened."""
    data: EventData | dict[str, str]
    """Only a message, for a test."""


# Settings


def _check_url(value: str) -> str:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as error:
        raise ValueError("not a valid address") from error
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError("must start with https:// or http://")
    if not 0 < (url.port or 443) < 2**16:
        raise ValueError("there is no such port")
    if url.userinfo:
        raise ValueError("must not contain a user name or password")
    if url.fragment:
        raise ValueError("must not contain a #")
    if len(str(url)) > 2000:  # Characters may have become longer.
        raise ValueError("is too long")
    return str(url)


class WebhookIn(BaseModel):
    name: Name
    url: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
        AfterValidator(_check_url),
    ]
    events: Annotated[list[EventKind], Field(min_length=1, max_length=20)]
    projects: Annotated[list[ProjectKey], Field(max_length=1000)] = []
    """Empty means all projects, including future ones."""
    include_internal: bool = False
    """Whether internal notes and files are sent too."""
    is_active: bool = True
    """Switching it on again forgets earlier failures."""


class WebhookOut(FromModel):
    id: UUID
    name: str
    url: str
    events: list[EventKind]
    projects: list[str]
    include_internal: bool
    is_active: bool
    disabled_reason: DisabledReason | None
    """Set if it was switched off by itself."""
    failing_since: datetime | None
    created_at: datetime


class WebhookSecret(BaseModel):
    webhook: WebhookOut
    secret: str
    """For checking signatures. It is never shown again."""


class DeliveryOut(FromModel):
    id: UUID
    event_id: UUID
    event: str
    ticket_key: str | None
    state: DeliveryState
    attempts: int
    next_attempt_at: datetime | None
    attempted_at: datetime | None
    duration_ms: int | None
    status_code: int | None
    error: DeliveryError | None
    detail: str
    """The beginning of the answer, or what went wrong."""
    created_at: datetime
