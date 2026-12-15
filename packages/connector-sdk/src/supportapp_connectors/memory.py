"""A remote system that exists only in this process, or in one file, and its connector.

For tests and demonstrations. It behaves like a difficult real system: it rewrites texts, invents
default values and can forbid changes of status. Nothing here is available in production unless the
application is told to offer it.
"""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar, Literal

import httpx
from pydantic import Field, SecretStr, TypeAdapter

from supportapp_connectors.base import (
    Capabilities,
    Changed,
    ChangePage,
    Connector,
    ConnectorConfig,
    WebhookEvent,
)
from supportapp_connectors.errors import (
    AuthenticationFailed,
    InvalidWebhook,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
)
from supportapp_connectors.model import (
    Account,
    Choice,
    FieldKind,
    FieldPurpose,
    FieldValue,
    RemoteAttachment,
    RemoteComment,
    RemoteField,
    RemotePerson,
    RemoteTicket,
    Scope,
)

SCOPE = "desk"
OWN_ID = "robot"
PAGE_SIZE = 50
SIGNATURE = "x-memory-signature"

PEOPLE = {
    person.id: person
    for person in (
        RemotePerson(OWN_ID, "Integration"),
        RemotePerson("p-agent", "Remote Agent", "agent@example.com"),
        RemotePerson("p-customer", "Remote Customer", "customer@example.com"),
        RemotePerson("p-stranger", "Remote Stranger", "stranger@example.net"),
        RemotePerson("p-hidden", "Remote Hidden"),
    )
}

FIELDS = [
    RemoteField("summary", "Summary", FieldKind.TEXT, FieldPurpose.TITLE, required=True),
    RemoteField("body", "Body", FieldKind.MARKDOWN, FieldPurpose.DESCRIPTION),
    RemoteField(
        "state",
        "State",
        FieldKind.CHOICE,
        FieldPurpose.STATUS,
        choices=(
            Choice("10", "New"),
            Choice("20", "Open"),
            Choice("30", "Waiting"),
            Choice("40", "Resolved"),
            Choice("50", "Closed"),
        ),
    ),
    RemoteField(
        "level",
        "Level",
        FieldKind.CHOICE,
        FieldPurpose.PRIORITY,
        choices=(
            Choice("p4", "Low"),
            Choice("p3", "Normal"),
            Choice("p2", "High"),
            Choice("p1", "Urgent"),
        ),
    ),
    RemoteField(
        "kind",
        "Kind",
        FieldKind.CHOICE,
        FieldPurpose.TYPE,
        choices=(Choice("r", "Request"), Choice("i", "Incident")),
    ),
    RemoteField("owner", "Owner", FieldKind.PERSON, FieldPurpose.ASSIGNEE),
    RemoteField("reporter", "Reporter", FieldKind.PERSON, FieldPurpose.REQUESTER),
    RemoteField("deadline", "Deadline", FieldKind.DATE),
    RemoteField("effort", "Effort", FieldKind.NUMBER),
    RemoteField("blocked", "Blocked", FieldKind.BOOLEAN),
    RemoteField("note", "Note", FieldKind.TEXT),
]
_BY_ID = {item.id: item for item in FIELDS}
_DEFAULTS: dict[str, FieldValue] = {"state": "10", "level": "p3", "kind": "r", "blocked": False}


class MemoryConfig(ConnectorConfig):
    site: str = Field(
        "demo",
        title="Site",
        description="Any name. Connections with the same one see the same tickets.",
        min_length=1,
        max_length=50,
        pattern=r"^[a-z0-9-]+$",
    )
    region: Literal["europe", "america"] = Field(
        "europe", title="Region", description="Has no effect."
    )
    compact: bool = Field(False, title="Compact", description="Has no effect.")
    token: SecretStr = Field(
        SecretStr("demo-token"), title="Token", description="Anything except “wrong”."
    )
    webhook_secret: SecretStr = Field(
        SecretStr("demo-secret"), title="Webhook secret", description="Signs webhooks."
    )


@dataclass
class StoredComment:
    id: str
    body: str
    internal: bool
    author: str
    created_at: datetime
    marker: str | None = None


@dataclass
class StoredFile:
    id: str
    filename: str
    content_type: str
    content: str
    """Latin 1, so that the state can be written as JSON."""
    author: str
    created_at: datetime
    internal: bool


@dataclass
class StoredTicket:
    id: str
    number: int
    created_at: datetime
    updated_at: datetime
    fields: dict[str, FieldValue]
    marker: str | None = None
    comments: list[StoredComment] = field(default_factory=list)
    files: list[StoredFile] = field(default_factory=list)


@dataclass
class State:
    tickets: dict[str, StoredTicket] = field(default_factory=dict)
    last_number: int = 0
    last_id: int = 0
    unsearchable: list[str] = field(default_factory=list)


_STATE = TypeAdapter(State)


@dataclass
class PlannedFailure:
    kind: str
    after_effect: bool
    writes: bool


def rewrite(text: str) -> str:
    """What this system makes of a text. The meaning stays, but not every character."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(
        f"* {line.removeprefix('- ')}" if line.startswith("- ") else line for line in lines
    ).strip()


class MemoryRemote:
    """The methods without an underscore are what other people do in the remote system."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        minimal: bool = False,
        strict_workflow: bool = False,
    ) -> None:
        """With `path`, several processes can share it. `minimal` leaves out everything that a
        connector does not have to support."""
        self.scope = SCOPE
        self.known_email = "agent@example.com"
        self.delayed_search = False
        self.minimal = minimal
        self.strict_workflow = strict_workflow
        self.requests: list[tuple[str, bool]] = []
        """Every request of the connector, and whether it could change something."""
        self._path = path
        self._state = State()
        self._failures: list[PlannedFailure] = []

    def connector(self) -> MemoryConnector:
        kind = MinimalMemoryConnector if self.minimal else MemoryConnector
        return kind(MemoryConfig(), httpx.AsyncClient(), self)

    @contextmanager
    def state(self) -> Generator[State]:
        if self._path is None:
            yield self._state
            return
        import fcntl  # Does not exist on Windows.

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a+b") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            file.seek(0)
            content = file.read()
            state = _STATE.validate_json(content) if content else State()
            yield state
            file.seek(0)
            file.truncate()
            file.write(_STATE.dump_json(state))

    @contextmanager
    def request(self, name: str, *, write: bool = False) -> Generator[State]:
        """One request by the connector, which can be made to fail."""
        self.requests.append((name, write))
        failure = next((item for item in self._failures if write or not item.writes), None)
        if failure is not None:
            self._failures.remove(failure)
        if failure is not None and not failure.after_effect:
            raise _ERRORS[failure.kind]("planned failure")
        with self.state() as state:
            yield state
        if failure is not None:
            raise _ERRORS[failure.kind]("planned failure, but it had an effect")

    def fail_next(
        self,
        failure: Literal["timeout", "server_error", "rate_limit", "unauthorized"],
        *,
        after_effect: bool = False,
        writes: bool = False,
    ) -> None:
        self._failures.append(PlannedFailure(failure, after_effect, writes))

    def create(self, fields: dict[str, FieldValue]) -> str:
        with self.state() as state:
            return self.new_ticket(state, fields, None).id

    def edit(self, ticket_id: str, fields: dict[str, FieldValue]) -> None:
        with self.state() as state:
            self.change(state, ticket_id, fields, by_person=True)

    def comment(
        self, ticket_id: str, body: str, *, internal: bool, email: str | None = None
    ) -> str:
        author = next((p.id for p in PEOPLE.values() if email and p.email == email), "p-hidden")
        with self.state() as state:
            return self.new_comment(state, ticket_id, body, internal, author, None).id

    def attach(self, ticket_id: str, filename: str, content: bytes) -> str:
        with self.state() as state:
            kind = "application/octet-stream"
            return self.new_file(state, ticket_id, filename, kind, content, "p-hidden").id

    def delete(self, ticket_id: str) -> None:
        with self.state() as state:
            del state.tickets[ticket_id]

    def count(self) -> int:
        with self.state() as state:
            return len(state.tickets)

    def sign_webhook(
        self, ticket_id: str, kind: Literal["changed", "deleted"] = "changed"
    ) -> SignedWebhook:
        body = json.dumps({"event": kind, "ticket": ticket_id}).encode()
        return SignedWebhook({SIGNATURE: _sign(MemoryConfig().webhook_secret, body)}, body)

    # What the connector and people have in common

    def new_ticket(
        self, state: State, fields: Mapping[str, FieldValue], marker: str | None
    ) -> StoredTicket:
        state.last_number += 1
        state.last_id += 1
        now = datetime.now(UTC)
        values = {item.id: _DEFAULTS.get(item.id) for item in FIELDS}
        ticket = StoredTicket(f"t-{state.last_id}", state.last_number, now, now, values, marker)
        ticket.fields |= self._checked(fields)
        if not ticket.fields["summary"]:
            raise RemoteRejected("Summary: a value is required")
        state.tickets[ticket.id] = ticket
        if self.delayed_search:
            state.unsearchable.append(ticket.id)
        return ticket

    def change(
        self,
        state: State,
        ticket_id: str,
        fields: Mapping[str, FieldValue],
        *,
        by_person: bool = False,
    ) -> StoredTicket:
        ticket = self.find(state, ticket_id)
        values = self._checked(fields)
        if values.get("summary", "x") is None:
            raise RemoteRejected("Summary: a value is required")
        if (
            self.strict_workflow
            and not by_person
            and ticket.fields["state"] == "50"
            and values.get("state", "50") != "50"
        ):
            raise RemoteRejected("State: a closed ticket cannot be reopened")
        ticket.fields |= values
        self._touch(ticket)
        return ticket

    def new_comment(
        self,
        state: State,
        ticket_id: str,
        body: str,
        internal: bool,
        author: str,
        marker: str | None,
    ) -> StoredComment:
        ticket = self.find(state, ticket_id)
        state.last_id += 1
        comment = StoredComment(
            f"c-{state.last_id}", rewrite(body), internal, author, datetime.now(UTC), marker
        )
        ticket.comments.append(comment)
        self._touch(ticket)
        return comment

    def new_file(
        self,
        state: State,
        ticket_id: str,
        filename: str,
        content_type: str,
        content: bytes,
        author: str,
    ) -> StoredFile:
        ticket = self.find(state, ticket_id)
        state.last_id += 1
        file = StoredFile(
            f"f-{state.last_id}",
            filename,
            content_type,
            content.decode("latin-1"),
            author,
            datetime.now(UTC),
            internal=self.minimal,
        )
        ticket.files.append(file)
        self._touch(ticket)
        return file

    def find(self, state: State, ticket_id: str) -> StoredTicket:
        if ticket_id not in state.tickets:
            raise RemoteNotFound(f"there is no ticket {ticket_id}")
        return state.tickets[ticket_id]

    def searchable(self, state: State) -> list[StoredTicket]:
        if not self.delayed_search:
            state.unsearchable.clear()
        return [item for item in state.tickets.values() if item.id not in state.unsearchable]

    def _touch(self, ticket: StoredTicket) -> None:
        ticket.updated_at = max(datetime.now(UTC), ticket.updated_at + timedelta(microseconds=1))

    def _checked(self, fields: Mapping[str, FieldValue]) -> dict[str, FieldValue]:
        result: dict[str, FieldValue] = {}
        for name, value in fields.items():
            item = _BY_ID.get(name)
            if item is None:
                raise RemoteRejected(f"there is no field {name}")
            if item.kind is FieldKind.CHOICE and value not in [c.id for c in item.choices]:
                raise RemoteRejected(f"{item.name}: there is no such choice")
            if item.kind is FieldKind.PERSON and value is not None and value not in PEOPLE:
                raise RemoteRejected(f"{item.name}: there is no such person")
            if isinstance(value, str):
                value = (rewrite(value) if item.kind is FieldKind.MARKDOWN else value) or None
            result[name] = value
        return result


@dataclass(frozen=True)
class SignedWebhook:
    headers: dict[str, str]
    body: bytes


def _sign(secret: SecretStr, body: bytes) -> str:
    return hmac.new(secret.get_secret_value().encode(), body, hashlib.sha256).hexdigest()


_ERRORS = {
    "timeout": RemoteUnavailable,
    "server_error": RemoteUnavailable,
    "rate_limit": RateLimited,
    "unauthorized": AuthenticationFailed,
}

_EXAMPLES: list[dict[str, FieldValue]] = [
    {
        "summary": "Printer on the second floor is offline",
        "body": "It has been offline since **this morning**.\n\n- Paper is fine\n- Network is fine",
        "level": "p2",
        "reporter": "p-customer",
    },
    {"summary": "New laptop for a colleague", "state": "20", "owner": "p-agent"},
    {"summary": "Old request", "state": "50", "level": "p4"},
]


class MemoryConnector(Connector[MemoryConfig]):
    name = "Demo system"
    config_model = MemoryConfig
    capabilities = Capabilities(
        webhooks=True, internal_comments=True, attachments=True, comment_markers=True
    )
    webhook_help = (
        "This system is only for demonstrations and sends no webhooks by itself. Its signature is "
        f"the HMAC-SHA256 of the body in the header `{SIGNATURE}`."
    )
    folder: ClassVar[Path | None] = None
    """Where connectors that are created without a remote keep their tickets."""

    def __init__(
        self, config: MemoryConfig, http: httpx.AsyncClient, remote: MemoryRemote | None = None
    ) -> None:
        super().__init__(config, http)
        self.remote = remote or self._shared(config.site)

    @classmethod
    def _shared(cls, site: str) -> MemoryRemote:
        if cls.folder is None:
            raise RemoteRejected("the demo system is not turned on")
        path = cls.folder / f"{site}.json"
        remote = MemoryRemote(path)
        with remote.state() as state:
            if state.last_number == 0:
                for fields in _EXAMPLES:
                    remote.new_ticket(state, fields, None)
        return remote

    def _check_token(self) -> None:
        if self.config.token.get_secret_value() == "wrong":
            raise AuthenticationFailed("the token is wrong")

    def _show(self, ticket: StoredTicket) -> RemoteTicket:
        key = f"DEMO-{ticket.number}"
        people = {
            value: PEOPLE[value]
            for name, value in ticket.fields.items()
            if _BY_ID[name].kind is FieldKind.PERSON and isinstance(value, str)
        }
        return RemoteTicket(
            id=ticket.id,
            key=key,
            url=f"https://demo.invalid/{key}",
            scope=SCOPE,
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            fields=dict(ticket.fields),
            people=people,
        )

    def _show_comment(self, comment: StoredComment) -> RemoteComment:
        return RemoteComment(
            id=comment.id,
            body=comment.body,
            internal=comment.internal,
            author=PEOPLE[comment.author],
            created_at=comment.created_at,
            is_own=comment.author == OWN_ID,
            marker=comment.marker if self.capabilities.comment_markers else None,
        )

    def _show_file(self, file: StoredFile) -> RemoteAttachment:
        return RemoteAttachment(
            id=file.id,
            filename=file.filename,
            content_type=file.content_type,
            size=len(file.content),
            author=PEOPLE[file.author],
            created_at=file.created_at,
            is_own=file.author == OWN_ID,
            internal=file.internal,
        )

    async def test_connection(self) -> Account:
        self._check_token()
        with self.remote.request("test_connection"):
            return Account(OWN_ID, PEOPLE[OWN_ID].name)

    async def list_scopes(self) -> list[Scope]:
        self._check_token()
        with self.remote.request("list_scopes"):
            return [Scope(SCOPE, "Service desk")]

    async def describe_fields(self, scope: str) -> list[RemoteField]:
        self._check_token()
        with self.remote.request("describe_fields"):
            return list(FIELDS)

    async def list_changed(self, scope: str, since: datetime, page: str | None) -> ChangePage:
        self._check_token()
        with self.remote.request("list_changed") as state:
            found = sorted(
                (
                    (item.updated_at, item.id)
                    for item in self.remote.searchable(state)
                    if item.updated_at >= since
                ),
            )
        start = int(page or 0)
        items = [Changed(id_, time) for time, id_ in found[start : start + PAGE_SIZE]]
        end = start + PAGE_SIZE
        return ChangePage(items, str(end) if end < len(found) else None)

    async def fetch_ticket(self, ticket_id: str) -> RemoteTicket:
        self._check_token()
        with self.remote.request("fetch_ticket") as state:
            return self._show(self.remote.find(state, ticket_id))

    async def list_comments(self, ticket_id: str) -> list[RemoteComment]:
        with self.remote.request("list_comments") as state:
            found = self.remote.find(state, ticket_id).comments
            return [self._show_comment(item) for item in found]

    async def list_attachments(self, ticket_id: str) -> list[RemoteAttachment]:
        with self.remote.request("list_attachments") as state:
            return [self._show_file(item) for item in self.remote.find(state, ticket_id).files]

    async def find_by_marker(self, scope: str, marker: str) -> str | None:
        with self.remote.request("find_by_marker") as state:
            found = self.remote.searchable(state)
            return next((item.id for item in found if item.marker == marker), None)

    async def find_person(self, email: str) -> RemotePerson | None:
        with self.remote.request("find_person"):
            return next((person for person in PEOPLE.values() if person.email == email), None)

    async def create_ticket(
        self, scope: str, fields: Mapping[str, FieldValue], marker: str
    ) -> RemoteTicket:
        self._check_token()
        with self.remote.request("create_ticket", write=True) as state:
            shown = self._show(self.remote.new_ticket(state, fields, marker))
        return shown

    async def update_ticket(self, ticket_id: str, fields: Mapping[str, FieldValue]) -> RemoteTicket:
        with self.remote.request("update_ticket", write=True) as state:
            shown = self._show(self.remote.change(state, ticket_id, fields))
        return shown

    async def add_comment(
        self, ticket_id: str, body: str, *, internal: bool, marker: str
    ) -> RemoteComment:
        if internal and not self.capabilities.internal_comments:
            raise RemoteRejected("there are no internal comments in this system")
        with self.remote.request("add_comment", write=True) as state:
            kept = marker if self.capabilities.comment_markers else None
            comment = self.remote.new_comment(state, ticket_id, body, internal, OWN_ID, kept)
            shown = self._show_comment(comment)
        return shown

    async def add_attachment(
        self, ticket_id: str, filename: str, content_type: str, content: bytes
    ) -> RemoteAttachment:
        with self.remote.request("add_attachment", write=True) as state:
            file = self.remote.new_file(state, ticket_id, filename, content_type, content, OWN_ID)
            shown = self._show_file(file)
        return shown

    async def download_attachment(self, ticket_id: str, attachment_id: str) -> AsyncIterator[bytes]:
        with self.remote.request("download_attachment") as state:
            files = self.remote.find(state, ticket_id).files
            content = next((item.content for item in files if item.id == attachment_id), None)
        if content is None:
            raise RemoteNotFound(f"there is no file {attachment_id}")
        data = content.encode("latin-1")
        for start in range(0, len(data), 64 * 1024):
            yield data[start : start + 64 * 1024]

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[WebhookEvent]:
        expected = _sign(self.config.webhook_secret, body).encode()
        if not hmac.compare_digest(headers.get(SIGNATURE, "").encode(), expected):
            raise InvalidWebhook("the signature is wrong")
        try:
            data = json.loads(body)
            return [WebhookEvent(data["event"], data["ticket"])]
        except (ValueError, KeyError, TypeError) as error:
            raise InvalidWebhook("the body cannot be read") from error


class MinimalMemoryConnector(MemoryConnector):
    """Has only what every connector must have."""

    name = "Simple demo system"
    capabilities = Capabilities(webhooks=False, internal_comments=False, attachments=True)

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[WebhookEvent]:
        raise NotImplementedError
