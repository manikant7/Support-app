"""Tests that every connector must pass, and the fake remote system they need.

Subclass `ConnectorContract` in your test file and provide a `remote` fixture. The sync engine's own
tests use the same `FakeRemote`, so a connector that has one is also tested with the engine.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest

from supportapp_connectors.base import Connector
from supportapp_connectors.errors import (
    AuthenticationFailed,
    InvalidWebhook,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
)
from supportapp_connectors.memory import MemoryRemote
from supportapp_connectors.model import FieldKind, FieldPurpose, FieldValue, RemoteField

type Failure = Literal["timeout", "server_error", "rate_limit", "unauthorized"]


@dataclass(frozen=True)
class SignedRequest:
    headers: dict[str, str]
    """Names in lower case."""
    body: bytes


class FakeRemote(ABC):
    """A working imitation of the remote system's HTTP API, held in memory. Methods here are what
    other people do in that system, not what the connector does."""

    scope: str
    """One that exists, with at least the fields title, description, status, priority and
    assignee."""
    known_email: str
    """Of a person who can be assigned."""
    delayed_search: bool = False
    """Searching finds changes only later, as in some real systems."""
    whole_seconds: bool = False
    """Times have no fractions of a second."""

    @abstractmethod
    def connector(self) -> Connector[Any]:
        """A new connector that talks to this fake."""

    @abstractmethod
    def create(self, fields: dict[str, FieldValue]) -> str:
        """Returns the ticket's ID. Values are as in RemoteTicket.fields."""

    @abstractmethod
    def edit(self, ticket_id: str, fields: dict[str, FieldValue]) -> None: ...

    @abstractmethod
    def comment(
        self, ticket_id: str, body: str, *, internal: bool, email: str | None = None
    ) -> str: ...

    @abstractmethod
    def attach(self, ticket_id: str, filename: str, content: bytes) -> str: ...

    @abstractmethod
    def delete(self, ticket_id: str) -> None: ...

    @abstractmethod
    def count(self) -> int:
        """How many tickets exist."""

    @abstractmethod
    def webhook(
        self, ticket_id: str, kind: Literal["changed", "deleted"] = "changed"
    ) -> SignedRequest:
        """What the system would send, correctly signed."""

    @abstractmethod
    def fail_next(
        self, failure: Failure, *, after_effect: bool = False, writes: bool = False
    ) -> None:
        """Let one request fail. With `after_effect`, it takes effect and only the answer is lost.
        With `writes`, skip requests that only read."""


def field_for(fields: list[RemoteField], purpose: FieldPurpose) -> RemoteField:
    return next(field for field in fields if field.purpose is purpose)


class ConnectorContract:
    """Needs pytest-asyncio in auto mode."""

    @pytest.fixture
    def connector(self, remote: FakeRemote) -> Connector[Any]:
        return remote.connector()

    @pytest.fixture
    async def fields(self, remote: FakeRemote, connector: Connector[Any]) -> list[RemoteField]:
        return await connector.describe_fields(remote.scope)

    async def test_it_can_say_who_it_is(self, connector: Connector[Any]) -> None:
        account = await connector.test_connection()
        assert account.id
        assert account.name

    async def test_the_configuration_can_be_shown_as_a_form(
        self, connector: Connector[Any]
    ) -> None:
        for name, field in connector.config_model.model_fields.items():
            assert field.title, f"{name} has no title"
            assert field.description, f"{name} has no description"

    async def test_it_finds_scopes(self, remote: FakeRemote, connector: Connector[Any]) -> None:
        assert remote.scope in [scope.id for scope in await connector.list_scopes()]

    async def test_it_describes_fields(self, fields: list[RemoteField]) -> None:
        assert len({field.id for field in fields}) == len(fields)
        for purpose in (FieldPurpose.STATUS, FieldPurpose.PRIORITY):
            field = field_for(fields, purpose)
            assert field.kind is FieldKind.CHOICE
            assert len(field.choices) > 1
        assert field_for(fields, FieldPurpose.TITLE).kind is FieldKind.TEXT
        assert field_for(fields, FieldPurpose.DESCRIPTION).kind is FieldKind.MARKDOWN
        assert field_for(fields, FieldPurpose.ASSIGNEE).kind is FieldKind.PERSON

    async def test_create_and_fetch(
        self, remote: FakeRemote, connector: Connector[Any], fields: list[RemoteField]
    ) -> None:
        title, text = (
            field_for(fields, purpose).id
            for purpose in (FieldPurpose.TITLE, FieldPurpose.DESCRIPTION)
        )
        before = datetime.now(UTC) - timedelta(minutes=1)
        values = {title: 'Ümlaut & "quotes"', text: "First\n\n- **bold**\n- `code`"}
        created = await connector.create_ticket(remote.scope, values, "support-app-123")
        assert remote.count() == 1
        assert await connector.fetch_ticket(created.id) == created
        assert created.scope == remote.scope
        assert created.key
        assert created.url.startswith("https://")
        assert created.created_at > before
        assert created.fields.keys() == {field.id for field in fields}
        assert created.fields[title] == values[title]
        description = created.fields[text]
        assert isinstance(description, str)
        for part in ("First", "**bold**", "`code`"):
            assert part in description
        assert await connector.find_by_marker(remote.scope, "support-app-123") == created.id
        assert await connector.find_by_marker(remote.scope, "support-app-12") is None

    async def test_update_every_kind_of_field(
        self, remote: FakeRemote, connector: Connector[Any], fields: list[RemoteField]
    ) -> None:
        title = field_for(fields, FieldPurpose.TITLE).id
        ticket = await connector.fetch_ticket(remote.create({title: "Old"}))
        person = await connector.find_person(remote.known_email)
        assert person is not None
        assert await connector.find_person("nobody@example.invalid") is None
        for field in fields:
            if not field.writable:
                continue
            wanted: FieldValue
            match field.kind:
                case FieldKind.TEXT | FieldKind.MARKDOWN:
                    wanted = "New text"
                case FieldKind.NUMBER:
                    wanted = 42
                case FieldKind.BOOLEAN:
                    wanted = True
                case FieldKind.DATE:
                    wanted = "2027-03-01"
                case FieldKind.DATETIME:
                    wanted = "2027-03-01T12:00:00+00:00"
                case FieldKind.CHOICE:
                    wanted = next(c.id for c in field.choices if c.id != ticket.fields[field.id])
                case FieldKind.PERSON:
                    wanted = person.id
            updated = await connector.update_ticket(ticket.id, {field.id: wanted})
            assert updated.fields[field.id] == wanted, field.name
            assert updated.id == ticket.id
            if field.kind is FieldKind.PERSON:
                assert updated.people[person.id].name == person.name
            if not field.required and field.kind in (FieldKind.MARKDOWN, FieldKind.PERSON):
                emptied = await connector.update_ticket(ticket.id, {field.id: None})
                assert emptied.fields[field.id] is None, field.name

    async def test_status_can_be_set_when_creating(
        self, remote: FakeRemote, connector: Connector[Any], fields: list[RemoteField]
    ) -> None:
        title = field_for(fields, FieldPurpose.TITLE).id
        status = field_for(fields, FieldPurpose.STATUS)
        for number, choice in enumerate(status.choices):
            ticket = await connector.create_ticket(
                remote.scope, {title: "T", status.id: choice.id}, f"support-app-{number}"
            )
            assert ticket.fields[status.id] == choice.id

    async def test_comments(self, remote: FakeRemote, connector: Connector[Any]) -> None:
        ticket_id = remote.create(await self._minimal(remote, connector))
        assert await connector.list_comments(ticket_id) == []
        theirs = remote.comment(ticket_id, "From them", internal=False, email=remote.known_email)
        mine = await connector.add_comment(ticket_id, "**Hi**", internal=False, marker="m-1")
        comments = await connector.list_comments(ticket_id)
        assert [comment.id for comment in comments] == [theirs, mine.id]
        assert [comment.is_own for comment in comments] == [False, True]
        assert [comment.internal for comment in comments] == [False, False]
        assert comments[0].body == "From them"
        assert comments[0].author.name
        assert comments[1] == mine
        assert "**Hi**" in mine.body
        if connector.capabilities.comment_markers:
            assert mine.marker == "m-1"

    async def test_internal_comments_stay_internal(
        self, remote: FakeRemote, connector: Connector[Any]
    ) -> None:
        ticket_id = remote.create(await self._minimal(remote, connector))
        if not connector.capabilities.internal_comments:
            with pytest.raises(RemoteRejected):
                await connector.add_comment(ticket_id, "Secret", internal=True, marker="m-1")
            assert await connector.list_comments(ticket_id) == []
            return
        remote.comment(ticket_id, "Their secret", internal=True)
        mine = await connector.add_comment(ticket_id, "Secret", internal=True, marker="m-1")
        assert mine.internal
        assert all(comment.internal for comment in await connector.list_comments(ticket_id))

    async def test_attachments(self, remote: FakeRemote, connector: Connector[Any]) -> None:
        if not connector.capabilities.attachments:
            pytest.skip("not supported")
        ticket_id = remote.create(await self._minimal(remote, connector))
        content = bytes(range(256)) * 100
        theirs = remote.attach(ticket_id, "theirs.bin", content)
        mine = await connector.add_attachment(ticket_id, "Ünsere 1.txt", "text/plain", b"hello")
        files = {file.id: file for file in await connector.list_attachments(ticket_id)}
        assert files.keys() == {theirs, mine.id}
        assert (files[theirs].filename, files[theirs].size) == ("theirs.bin", len(content))
        assert (mine.filename, mine.size, mine.is_own) == ("Ünsere 1.txt", 5, True)
        assert not files[theirs].is_own
        for attachment_id, expected in ((theirs, content), (mine.id, b"hello")):
            chunks = [
                part async for part in connector.download_attachment(ticket_id, attachment_id)
            ]
            assert b"".join(chunks) == expected

    async def test_changes_are_found_page_by_page(
        self, remote: FakeRemote, connector: Connector[Any], fields: list[RemoteField]
    ) -> None:
        title = field_for(fields, FieldPurpose.TITLE).id
        start = datetime.now(UTC) - timedelta(minutes=2)
        created = [remote.create({title: f"Ticket {number}"}) for number in range(230)]
        found: list[str] = []
        page: str | None = None
        for _ in range(100):
            result = await connector.list_changed(remote.scope, start, page)
            assert [item.updated_at for item in result.items] == sorted(
                item.updated_at for item in result.items
            )
            found += [item.ticket_id for item in result.items]
            page = result.next_page
            if page is None:
                break
        assert set(found) == set(created)
        later = datetime.now(UTC) + timedelta(days=2)
        assert (await connector.list_changed(remote.scope, later, None)).items == []

    async def test_a_comment_counts_as_a_change(
        self, remote: FakeRemote, connector: Connector[Any]
    ) -> None:
        ticket_id = remote.create(await self._minimal(remote, connector))
        before = (await connector.fetch_ticket(ticket_id)).updated_at
        remote.comment(ticket_id, "Hello", internal=True)
        page = await connector.list_changed(remote.scope, before, None)
        assert [item.ticket_id for item in page.items] == [ticket_id]
        assert page.items[0].updated_at >= before

    async def test_missing_tickets(self, remote: FakeRemote, connector: Connector[Any]) -> None:
        ticket_id = remote.create(await self._minimal(remote, connector))
        remote.delete(ticket_id)
        with pytest.raises(RemoteNotFound):
            await connector.fetch_ticket(ticket_id)
        with pytest.raises(RemoteNotFound):
            await connector.add_comment(ticket_id, "Hi", internal=False, marker="m-1")

    async def test_failures_have_the_right_type(
        self, remote: FakeRemote, connector: Connector[Any]
    ) -> None:
        ticket_id = remote.create(await self._minimal(remote, connector))
        failures: dict[Failure, type[Exception]] = {
            "timeout": RemoteUnavailable,
            "server_error": RemoteUnavailable,
            "rate_limit": RateLimited,
            "unauthorized": AuthenticationFailed,
        }
        for failure, expected in failures.items():
            remote.fail_next(failure)
            with pytest.raises(expected):
                await connector.fetch_ticket(ticket_id)
        assert (await connector.fetch_ticket(ticket_id)).id == ticket_id

    async def test_a_lost_answer_can_be_recovered(
        self, remote: FakeRemote, connector: Connector[Any]
    ) -> None:
        remote.fail_next("timeout", after_effect=True, writes=True)
        with pytest.raises(RemoteUnavailable):
            await connector.create_ticket(
                remote.scope, await self._minimal(remote, connector), "support-app-9"
            )
        assert remote.count() == 1
        assert await connector.find_by_marker(remote.scope, "support-app-9") is not None

    async def test_webhooks(self, remote: FakeRemote, connector: Connector[Any]) -> None:
        if not connector.capabilities.webhooks:
            pytest.skip("not supported")
        assert connector.webhook_help
        ticket_id = remote.create(await self._minimal(remote, connector))
        for kind in ("changed", "deleted"):
            request = remote.webhook(ticket_id, kind)
            events = connector.parse_webhook(request.headers, request.body)
            assert [(event.kind, event.ticket_id) for event in events] == [(kind, ticket_id)]
        request = remote.webhook(ticket_id)
        for headers, body in [
            (request.headers, request.body + b" "),
            ({"content-type": "application/json"}, request.body),
            (dict.fromkeys(request.headers, "ü"), request.body),
        ]:
            with pytest.raises(InvalidWebhook):
                connector.parse_webhook(headers, body)

    async def _minimal(
        self, remote: FakeRemote, connector: Connector[Any]
    ) -> dict[str, FieldValue]:
        fields = await connector.describe_fields(remote.scope)
        return {field_for(fields, FieldPurpose.TITLE).id: "A ticket"}


class MemoryFakeRemote(MemoryRemote, FakeRemote):
    """For tests of the sync engine that do not need a real system's peculiarities."""

    def webhook(
        self, ticket_id: str, kind: Literal["changed", "deleted"] = "changed"
    ) -> SignedRequest:
        signed = self.sign_webhook(ticket_id, kind)
        return SignedRequest(signed.headers, signed.body)
