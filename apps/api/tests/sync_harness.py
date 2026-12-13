"""Connects the test world to an imitation of another system, and lets time pass and things fail.

Uses nothing of the other system but the `FakeRemote` interface, so that every connector can be
tested with the engine.
"""

import inspect
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from httpx import Response
from pydantic import SecretStr
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import World
from supportapp.core import db
from supportapp.modules.integrations import (
    clock,
    connectors,
    creation,
    engine,
    entries,
    fields,
    incoming,
    run,
)
from supportapp.modules.integrations.models import (
    Connection,
    ExternalLink,
    LinkState,
    ProjectLink,
)
from supportapp_connectors import (
    Connector,
    FieldPurpose,
    FieldValue,
    RemoteComment,
    RemoteField,
    RemoteTicket,
)
from supportapp_connectors.testing import FakeRemote

WRITES = {"create_ticket", "update_ticket", "add_comment", "add_attachment"}
LINKS = "/api/v1/integrations/links"
CONNECTIONS = "/api/v1/integrations/connections"


class Killed(BaseException):
    """The worker has died. Nothing catches this."""


@dataclass
class Faults:
    """Where to die. A point is passed after every request and every commit of the engine."""

    calls: list[str] = field(default_factory=list)
    points: int = 0
    kill_at: int | None = None
    on_call: Callable[[str, tuple[Any, ...], bool], None] | None = None
    """Gets the name, arguments and whether it is internal. May raise what the connector would."""

    def passed(self, name: str) -> None:
        self.points += 1
        if self.points == self.kill_at:
            self.kill_at = None
            raise Killed(name)

    @property
    def writes(self) -> list[str]:
        return [name for name in self.calls if name in WRITES]


class Spy:
    """A connector that reports what is asked of it."""

    def __init__(self, inner: Connector[Any], faults: Faults) -> None:
        self._inner = inner
        self._faults = faults

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._inner, name)
        if not (inspect.iscoroutinefunction(value) or name == "download_attachment"):
            return value

        def before(*args: Any, internal: bool = False, **_: Any) -> None:
            self._faults.calls.append(name)
            if self._faults.on_call:
                self._faults.on_call(name, args, internal)

        if name == "download_attachment":

            async def stream(*args: Any) -> AsyncGenerator[bytes]:
                before(*args)
                async for chunk in value(*args):
                    yield chunk
                self._faults.passed(name)

            return stream

        async def wrapped(*args: Any, **kwargs: Any) -> Any:
            before(*args, **kwargs)
            result = await value(*args, **kwargs)
            self._faults.passed(name)
            return result

        return wrapped


class Lab:
    """The other systems by the kind of their connection, time, and faults."""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        self.world = world
        self.remotes: dict[str, FakeRemote] = {}
        self.faults = Faults()
        self.offset = timedelta()
        monkeypatch.setattr(clock, "now", lambda: datetime.now(UTC) + self.offset)
        kinds = self.remotes
        monkeypatch.setattr(
            connectors,
            "available",
            lambda: {kind: type(remote.connector()) for kind, remote in kinds.items()},
        )
        for module in ("service", "connectors"):
            monkeypatch.setattr(
                f"supportapp.modules.integrations.{module}.available", connectors.available
            )
        monkeypatch.setattr(
            connectors,
            "build",
            lambda kind, config, http: Spy(kinds[kind].connector(), self.faults),
        )

        @asynccontextmanager
        async def transaction() -> AsyncGenerator[AsyncSession]:
            async with db.transaction() as session:
                yield session
            self.faults.passed("commit")

        for module in (creation, engine, entries, fields, run):
            monkeypatch.setattr(module, "transaction", transaction)

    def later(self, **time: float) -> None:
        self.offset += timedelta(**time)

    async def connect(self, remote: FakeRemote, name: str = "Remote", **options: Any) -> Linked:
        kind = f"fake{len(self.remotes)}"
        self.remotes[kind] = remote
        config = {
            key: value.get_secret_value() if isinstance(value, SecretStr) else value
            for key, value in remote.connector().config
        }
        admin = self.world["admin"]
        body = {"kind": kind, "name": name, "config": config}
        response = await admin.post(CONNECTIONS, json=body)
        assert response.status_code == 201, response.text
        linked = Linked(self, remote, response.json()["id"])
        await linked.start(**options)
        return linked

    async def run_due(self) -> int:
        """Every ticket that is due now, once. Returns how many there were."""
        now = clock.now()
        async with db.transaction() as session:
            ids = list(
                await session.scalars(
                    select(ExternalLink.id)
                    .join(ExternalLink.connection)
                    .outerjoin(ExternalLink.project_link)
                    .where(
                        ExternalLink.due_at <= now,
                        or_(ExternalLink.lease_until.is_(None), ExternalLink.lease_until <= now),
                        Connection.pause_reason.is_(None),
                        or_(Connection.blocked_until.is_(None), Connection.blocked_until <= now),
                        or_(ProjectLink.id.is_(None), ProjectLink.state == LinkState.ACTIVE),
                    )
                    .order_by(ExternalLink.due_at)
                )
            )
        for link_id in ids:
            await engine.sync_ticket(link_id)
        return len(ids)

    async def settle(self, *, poll: bool = True, patience: int = 60) -> None:
        """Ask for changes and run until nothing is due any more, letting time pass if necessary."""
        if poll:
            await self.poll()
        for _ in range(patience):
            if await self.run_due():
                continue
            async with db.transaction() as session:
                next_due = await session.scalar(
                    select(ExternalLink.due_at)
                    .where(ExternalLink.due_at.is_not(None))
                    .order_by(ExternalLink.due_at)
                    .limit(1)
                )
            if next_due is None:
                return
            wait = next_due - clock.now()
            self.offset += max(wait, timedelta(seconds=30)) + timedelta(seconds=1)
        raise AssertionError("it does not come to rest")

    async def poll(self) -> None:
        async with db.transaction() as session:
            ids = list(await session.scalars(select(ProjectLink.id)))
        for link_id in ids:
            await incoming.poll(link_id)


@dataclass
class Linked:
    """One connection with one project link."""

    lab: Lab
    remote: FakeRemote
    connection_id: str
    link_id: str = ""
    fields: dict[FieldPurpose, RemoteField] = field(default_factory=dict)
    pairs: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    """By local field, values that mean the same on both sides: ours and theirs."""

    @property
    def world(self) -> World:
        return self.lab.world

    async def request(self, method: str, url: str, json: Any = None) -> Any:
        response = await self.world["admin"].request(method, url, json=json)
        assert response.is_success, response.text
        return response.json() if response.content else None

    async def start(
        self,
        *,
        direction: str = "both",
        conflict: str = "newest",
        import_mode: str = "new",
        project: str = "SUP",
        begin: bool = True,
        **settings: Any,
    ) -> None:
        body = {
            "remote_scope": self.remote.scope,
            "remote_name": "Their desk",
            "project": project,
            "direction": direction,
        }
        link = await self.request("POST", f"{CONNECTIONS}/{self.connection_id}/links", body)
        self.link_id = link["id"]
        if settings:
            await self.request("PATCH", f"{LINKS}/{self.link_id}", settings)
        await self.map(conflict)
        if begin:
            body = {"import_mode": import_mode}
            await self.request("POST", f"{LINKS}/{self.link_id}/start", body)

    async def map(self, conflict: str) -> None:
        schema = await self.remote.connector().describe_fields(self.remote.scope)
        self.fields = {item.purpose: item for item in schema if item.purpose}
        shown = await self.request("GET", f"{LINKS}/{self.link_id}/mapping")
        assert shown["problem"] is None
        ours = {item["id"]: item for item in shown["local_fields"]}
        wanted = ["title", "description", "status", "priority", "assignee", "requester"]
        mappings = []
        for mapping in shown["suggestions"]:
            name = mapping["local_field"]
            if name not in wanted:
                continue
            theirs = next(i for i in shown["remote_fields"] if i["id"] == mapping["remote_field"])
            if theirs["choices"]:
                local = [choice["id"] for choice in ours[name]["choices"]]
                remote = [choice["id"] for choice in theirs["choices"]]
                self.pairs[name] = list(zip(local, remote, strict=False))
                mapping["to_local"] = {
                    key: local[min(index, len(local) - 1)] for index, key in enumerate(remote)
                }
                mapping["to_remote"] = {
                    key: remote[min(index, len(remote) - 1)] for index, key in enumerate(local)
                }
            mappings.append(mapping | {"conflict": conflict})
        await self.request("PUT", f"{LINKS}/{self.link_id}/mapping", {"mappings": mappings})

    # Their side

    def field(self, purpose: FieldPurpose) -> str:
        return self.fields[purpose].id

    @property
    def title(self) -> str:
        return self.field(FieldPurpose.TITLE)

    @property
    def description(self) -> str:
        return self.field(FieldPurpose.DESCRIPTION)

    @property
    def status(self) -> str:
        return self.field(FieldPurpose.STATUS)

    def create_there(self, title: str = "From there", **fields: FieldValue) -> str:
        return self.remote.create({self.title: title, **fields})

    async def there(self, key: str) -> RemoteTicket:
        """The counterpart of a ticket here."""
        link = await self.external(key)
        assert link.remote_id is not None
        return await self.remote.connector().fetch_ticket(link.remote_id)

    async def comments_there(self, key: str) -> list[RemoteComment]:
        return await self.remote.connector().list_comments((await self.there(key)).id)

    async def send_webhook(self, remote_id: str, kind: Any = "changed") -> Response:
        signed = self.remote.webhook(remote_id, kind)
        return await self.world["customer"].post(
            f"{CONNECTIONS}/{self.connection_id}/webhook",
            content=signed.body,
            headers=signed.headers,
        )

    # Our side

    async def external(self, key: str) -> ExternalLink:
        project, number = key.split("-")
        async with db.transaction() as session:
            statement = (
                select(ExternalLink)
                .join(ExternalLink.ticket)
                .where(ExternalLink.connection_id == UUID(self.connection_id))
            )
            from supportapp.modules.projects.models import Project
            from supportapp.modules.tickets.models import Ticket

            statement = statement.join(Project, Project.id == Ticket.project_id).where(
                Project.key == project, Ticket.number == int(number)
            )
            return (await session.scalars(statement)).one()

    async def known_there(self) -> list[str]:
        async with db.transaction() as session:
            ids = await session.scalars(
                select(ExternalLink.remote_id).where(
                    ExternalLink.connection_id == UUID(self.connection_id),
                    ExternalLink.remote_id.is_not(None),
                )
            )
            return [remote_id for remote_id in ids if remote_id]

    async def keys_here(self) -> list[str]:
        response = await self.world["admin"].get("/api/v1/tickets", params={"limit": 100})
        return [item["key"] for item in response.json()["items"]]

    async def key_of(self, remote_id: str) -> str:
        from sqlalchemy.orm import joinedload

        from supportapp.modules.tickets.models import Ticket

        async with db.transaction() as session:
            link = (
                await session.scalars(
                    select(ExternalLink)
                    .where(ExternalLink.remote_id == remote_id)
                    .where(ExternalLink.connection_id == UUID(self.connection_id))
                    .options(joinedload(ExternalLink.ticket).joinedload(Ticket.project))
                )
            ).one()
        assert link.ticket is not None
        return link.ticket.key

    async def mark_due(self, key: str) -> None:
        link = await self.external(key)
        await self.request("POST", f"/api/v1/tickets/{key}/links/{link.id}/sync")


async def here(world: World, key: str) -> dict[str, Any]:
    response = await world["admin"].get(f"/api/v1/tickets/{key}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def edit_here(world: World, key: str, by: str = "agent", **change: Any) -> None:
    version = (await here(world, key))["version"]
    response = await world[by].patch(f"/api/v1/tickets/{key}", json={"version": version, **change})
    assert response.status_code == 200, response.text


async def comment_here(
    world: World, key: str, body: str, *, internal: bool = False, by: str = "agent"
) -> str:
    response = await world[by].post(
        f"/api/v1/tickets/{key}/comments",
        json={"body": body, "visibility": "internal" if internal else "public"},
    )
    assert response.status_code == 201, response.text
    comment_id: str = response.json()["id"]
    return comment_id


async def attach_here(
    world: World, key: str, name: str, content: bytes, *, internal: bool = False
) -> None:
    response = await world["agent"].post(
        f"/api/v1/tickets/{key}/attachments",
        files={"file": (name, content, "text/plain")},
        data={"visibility": "internal" if internal else "public"},
    )
    assert response.status_code == 201, response.text


async def comments_here(world: World, key: str, by: str = "admin") -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = (await world[by].get(f"/api/v1/tickets/{key}/comments")).json()
    return data


async def files_here(world: World, key: str, by: str = "admin") -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = (await world[by].get(f"/api/v1/tickets/{key}/attachments")).json()
    return data
