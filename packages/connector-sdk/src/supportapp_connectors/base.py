from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict

from supportapp_connectors.model import (
    Account,
    FieldValue,
    RemoteAttachment,
    RemoteComment,
    RemoteField,
    RemotePerson,
    RemoteTicket,
    Scope,
)


class ConnectorConfig(BaseModel):
    """What an administrator enters to connect. The form is built from this model, so give every
    field a title and a description.

    All of it is stored encrypted. Fields of type SecretStr are never sent back to the browser.
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


@dataclass(frozen=True, slots=True)
class Capabilities:
    webhooks: bool
    """`parse_webhook` works. Without it, changes are only found by asking regularly."""
    internal_comments: bool
    """The remote system can hide comments from customers. Without it, internal notes are never
    sent."""
    attachments: bool
    comment_markers: bool = False
    """`RemoteComment.marker` is filled in."""


@dataclass(frozen=True, slots=True)
class Changed:
    ticket_id: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ChangePage:
    """Oldest change first."""

    items: list[Changed]
    next_page: str | None
    """Pass back for more. None on the last page."""


@dataclass(frozen=True, slots=True)
class WebhookEvent:
    kind: Literal["changed", "deleted"]
    ticket_id: str


class Connector[C: ConnectorConfig](ABC):
    """One is created for each job. Every method can raise a `ConnectorError`.

    `http` has timeouts, follows no redirects and must be used for all requests, because it also
    protects the network the server is in. The engine closes it.
    """

    name: ClassVar[str]
    """Shown to people, such as "Jira Cloud"."""
    config_model: ClassVar[type[ConnectorConfig]]
    capabilities: ClassVar[Capabilities]
    webhook_help: ClassVar[str] = ""
    """Markdown. How to set up the webhook in the remote system."""

    def __init__(self, config: C, http: httpx.AsyncClient) -> None:
        self.config = config
        self.http = http

    @abstractmethod
    async def test_connection(self) -> Account: ...

    @abstractmethod
    async def list_scopes(self) -> list[Scope]: ...

    @abstractmethod
    async def describe_fields(self, scope: str) -> list[RemoteField]:
        """Read from the remote system, because most are customised."""

    @abstractmethod
    async def list_changed(self, scope: str, since: datetime, page: str | None) -> ChangePage:
        """Tickets that changed at `since` or later, including new comments and files. May return
        more than that, and the same ticket twice, but must not miss any."""

    @abstractmethod
    async def fetch_ticket(self, ticket_id: str) -> RemoteTicket: ...

    @abstractmethod
    async def list_comments(self, ticket_id: str) -> list[RemoteComment]:
        """Oldest first."""

    @abstractmethod
    async def list_attachments(self, ticket_id: str) -> list[RemoteAttachment]: ...

    @abstractmethod
    async def find_by_marker(self, scope: str, marker: str) -> str | None:
        """The ID of the ticket that was created with this marker. Must also find one that was
        created a moment ago, or the engine would create it twice."""

    @abstractmethod
    async def find_person(self, email: str) -> RemotePerson | None: ...

    @abstractmethod
    async def create_ticket(
        self, scope: str, fields: Mapping[str, FieldValue], marker: str
    ) -> RemoteTicket:
        """`marker` is a short text of letters, digits and "-", which must be stored with the
        ticket. Fields that can only be set later, such as the status, are set afterwards; if
        that fails, the ticket is returned as it is."""

    @abstractmethod
    async def update_ticket(self, ticket_id: str, fields: Mapping[str, FieldValue]) -> RemoteTicket:
        """Change only these fields. Returns the ticket as it is afterwards."""

    @abstractmethod
    async def add_comment(
        self, ticket_id: str, body: str, *, internal: bool, marker: str
    ) -> RemoteComment:
        """Must fail rather than publish an internal comment."""

    @abstractmethod
    async def add_attachment(
        self, ticket_id: str, filename: str, content_type: str, content: bytes
    ) -> RemoteAttachment: ...

    @abstractmethod
    def download_attachment(self, ticket_id: str, attachment_id: str) -> AsyncIterator[bytes]: ...

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[WebhookEvent]:
        """Check that the request is genuine, in constant time, and say which tickets it is about.
        Names of headers are in lower case. Makes no requests. Raises InvalidWebhook."""
        raise NotImplementedError
