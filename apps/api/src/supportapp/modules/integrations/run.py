"""One run of the synchronisation of one ticket: who may do it, its transactions and its failures.

A run takes a lease on the row in `external_link`, and every transaction checks that it still holds
it. If a worker dies, the lease runs out and another one starts again.

Tickets are always locked before rows of `external_link`, and those in the order of their
connections. Everything else that locks both must do the same.
"""

import asyncio
import random
from collections.abc import AsyncGenerator, Awaitable, Iterable
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import Select, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.db import transaction
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.connectors import AnyConnector
from supportapp.modules.integrations.local import Desk, People, load_desk, load_people, load_rules
from supportapp.modules.integrations.log import record
from supportapp.modules.integrations.models import (
    Connection,
    ExternalLink,
    LinkState,
    LogLevel,
    PauseReason,
    ProjectLink,
    Review,
)
from supportapp.modules.integrations.queue import wake_ticket
from supportapp.modules.integrations.values import Rule, Value
from supportapp.modules.tickets.access import load_ticket
from supportapp.modules.tickets.activity import caused_by, importing
from supportapp.modules.tickets.models import Ticket
from supportapp.modules.tickets.service import publish_change
from supportapp_connectors import (
    AuthenticationFailed,
    ConnectorError,
    RateLimited,
    RemoteAttachment,
    RemotePerson,
    RemoteRejected,
    RemoteUnavailable,
)

SETTLE = timedelta(minutes=2)
"""How long to wait after a lost answer until something that cannot be found does not exist. Some
systems find new things only after a while."""
CALL_SECONDS = 120
LONG_CALL_SECONDS = 240
LEASE = timedelta(minutes=5)
"""Longer than any single request may take."""
MAX_BLOCK = timedelta(days=1)


class LeaseLostError(Exception):
    """Another run has taken over, or the link is gone."""


class StoppedError(Exception):
    """The connection or project link has been paused."""


class PostponedError(Exception):
    def __init__(self, until: datetime) -> None:
        self.until = until


@dataclass
class Run:
    link_id: UUID
    ticket_id: UUID | None
    remote_id: str | None
    connection: Connection
    project_link: ProjectLink | None
    """With `mappings`."""
    token: UUID
    requests: int


@dataclass
class Plan:
    """What is left to do after the comparison."""

    fields: dict[str, dict[str, Value]] = field(default_factory=dict)
    """By local field, as in `ExternalLink.sending`."""
    comments: list[UUID] = field(default_factory=list)
    uploads: list[UUID] = field(default_factory=list)
    downloads: list[RemoteAttachment] = field(default_factory=list)
    wait_until: datetime | None = None

    def wait(self, until: datetime) -> None:
        self.wait_until = min(self.wait_until or until, until)


async def call[T](request: Awaitable[T], seconds: float = CALL_SECONDS) -> T:
    """A request to the remote system. Never make one while a transaction is open."""
    try:
        async with asyncio.timeout(seconds):
            return await request
    except TimeoutError as error:
        raise RemoteUnavailable("there was no answer in time") from error


def locked_links(ticket_id: UUID) -> Select[ExternalLink]:
    """The one way to lock the links of a ticket, which must itself be locked already."""
    return (
        select(ExternalLink)
        .where(ExternalLink.ticket_id == ticket_id)
        .order_by(ExternalLink.connection_id)
        .with_for_update()
    )


def backoff(failures: int, longest: timedelta) -> timedelta:
    seconds = min(60 * 2.0 ** min(failures - 1, 20), longest.total_seconds())
    return timedelta(seconds=seconds * random.uniform(1, 1.3))  # noqa: S311 - not for security


# Beginning and ending


async def begin(link_id: UUID) -> Run | None:
    """None if nothing is due or allowed now."""
    async with transaction() as session:
        link = await session.scalar(
            select(ExternalLink)
            .where(ExternalLink.id == link_id)
            .options(
                joinedload(ExternalLink.connection),
                joinedload(ExternalLink.project_link).selectinload(ProjectLink.mappings),
            )
            .with_for_update(of=ExternalLink)
        )
        now = clock.now()
        if link is None or link.due_at is None or link.due_at > now:
            return None
        if link.review in (Review.DETACHED, Review.DUPLICATE):
            link.due_at = None
            return None
        # All of these leave it due, so that it is found again later.
        connection, project_link = link.connection, link.project_link
        if connection.is_paused or (connection.blocked_until and connection.blocked_until > now):
            return None
        if project_link and project_link.state is not LinkState.ACTIVE:
            return None
        if link.lease_until is not None and link.lease_until > now:
            return None
        link.lease = uuid4()
        link.lease_until = now + LEASE
        return Run(
            link_id=link.id,
            ticket_id=link.ticket_id,
            remote_id=link.remote_id,
            connection=connection,
            project_link=project_link,
            token=link.lease,
            requests=link.requests,
        )


async def _lock_own(session: AsyncSession, run: Run) -> ExternalLink | None:
    return await session.scalar(
        select(ExternalLink)
        .where(ExternalLink.id == run.link_id, ExternalLink.lease == run.token)
        .with_for_update()
    )


async def release(run: Run, due_at: datetime | None = None) -> None:
    """Stop in the middle. Without `due_at`, it stays due."""
    async with transaction() as session:
        if link := await _lock_own(session, run):
            link.lease = link.lease_until = None
            if due_at is not None and link.requests == run.requests:
                link.due_at = due_at


async def failed(run: Run, error: Exception) -> None:
    """Decide when to try again, and tell people what is wrong."""
    async with transaction() as session:
        link = await _lock_own(session, run)
        if link is None:
            return
        link.lease = link.lease_until = None
        if isinstance(error, RateLimited | AuthenticationFailed):
            # It stays due, and continues when the connection does.
            await connection_failed(session, run.connection.id, error)
            return
        link.failures += 1
        longest = timedelta(hours=1)
        if isinstance(error, ConnectorError):
            text = str(error) or type(error).__name__
        elif isinstance(error, HTTPException):
            text = str(error.detail)
        else:
            # Its message could contain anything.
            text = f"unexpected error ({type(error).__name__}), see the log of the worker"
            longest = timedelta(hours=6)
        link.due_at = clock.now() + backoff(link.failures, longest)
        if (
            isinstance(error, RemoteRejected)
            and link.create_started_at is None
            and link.requests == run.requests
        ):
            link.due_at = None  # It would be refused again.
        if isinstance(error, RemoteUnavailable):
            await connection_failed(session, run.connection.id, error)
        if link.error != text:
            link.error = text
            record(session, link.connection_id, text, level=LogLevel.ERROR, link=link)
            await tell_viewers(session, link)


async def tell_viewers(session: AsyncSession, link: ExternalLink) -> None:
    """Pages that show the ticket also show its links."""
    if link.ticket_id and (ticket := await load_ticket(session, link.ticket_id)):
        await publish_change(session, ticket)


async def connection_failed(
    session: AsyncSession, connection_id: UUID, error: ConnectorError
) -> None:
    """Remember what is wrong with a whole connection, and stop using it if that is of no use."""
    connection = await session.scalar(
        select(Connection).where(Connection.id == connection_id).with_for_update()
    )
    if connection is None:
        return
    now = clock.now()
    text = str(error) or type(error).__name__
    if isinstance(error, RateLimited):
        until = now + min(timedelta(seconds=max(error.retry_after, 1)), MAX_BLOCK)
        if connection.blocked_until is None or connection.blocked_until < now:
            message = f"The other system asked for a break: {text}"
            record(session, connection_id, message, level=LogLevel.WARNING)
        connection.blocked_until = max(connection.blocked_until or until, until)
        return
    connection.last_error_at = now
    connection.last_error = text
    if isinstance(error, AuthenticationFailed) and not connection.is_paused:
        connection.pause_reason = PauseReason.AUTHENTICATION
        message = f"Paused, because the other system refuses the account: {text}"
        record(session, connection_id, message, level=LogLevel.ERROR)


async def connection_worked(session: AsyncSession, connection_id: UUID) -> None:
    now = clock.now()
    # Not every time, because all tickets share this row.
    await session.execute(
        update(Connection)
        .where(
            Connection.id == connection_id,
            or_(
                Connection.last_success_at.is_(None),
                Connection.last_success_at < now - timedelta(minutes=1),
                Connection.last_success_at <= Connection.last_error_at,
            ),
        )
        .values(last_success_at=now)
        .execution_options(synchronize_session=False)
    )


# In between


class Steps:
    """What the parts of a run share."""

    def __init__(self, run: Run, connector: AnyConnector) -> None:
        self.run = run
        self.connector = connector
        self.connection = run.connection
        self.read_at = clock.now()
        """Everything that is read from the remote system is at least as new as this."""
        self.again = False
        """Something was noticed that needs another run."""
        self.looked_up: set[str] = set()
        """IDs of users that were searched for in the remote system."""

    @property
    def project_link(self) -> ProjectLink:
        assert self.run.project_link is not None  # noqa: S101 - known after reading the ticket
        return self.run.project_link

    @property
    def remote_id(self) -> str:
        assert self.run.remote_id is not None  # noqa: S101 - known after creating it
        return self.run.remote_id

    @property
    def has_files(self) -> bool:
        return self.project_link.sync_attachments and self.connector.capabilities.attachments

    @asynccontextmanager
    async def link_step(self) -> AsyncGenerator[tuple[AsyncSession, ExternalLink]]:
        """A transaction with the link locked, if this run may go on."""
        async with transaction() as session:
            with caused_by(session, f"sync:{self.connection.id}"):
                link = await _lock_own(session, self.run)
                yield session, await self._check(session, link)

    @asynccontextmanager
    async def ticket_step(self) -> AsyncGenerator[tuple[AsyncSession, ExternalLink, Ticket]]:
        """The same with the ticket, which must exist here."""
        async with transaction() as session:
            with caused_by(session, f"sync:{self.connection.id}"):
                yield session, *(await self.lock_ticket(session))

    async def lock_ticket(self, session: AsyncSession) -> tuple[ExternalLink, Ticket]:
        assert self.run.ticket_id is not None  # noqa: S101
        ticket = await load_ticket(session, self.run.ticket_id, lock=True)
        assert ticket is not None  # noqa: S101 - tickets are never deleted
        links = await session.scalars(locked_links(ticket.id))
        link = next((link for link in links if link.id == self.run.link_id), None)
        return await self._check(session, link), ticket

    async def _check(self, session: AsyncSession, link: ExternalLink | None) -> ExternalLink:
        if link is None or link.lease != self.run.token:
            raise LeaseLostError
        paused = await session.scalar(
            select(Connection.pause_reason).where(Connection.id == self.connection.id)
        )
        if paused:
            raise StoppedError
        if self.run.project_link is not None:
            state = await session.scalar(
                select(ProjectLink.state).where(ProjectLink.id == self.run.project_link.id)
            )
            if state is not LinkState.ACTIVE:
                raise StoppedError
        link.lease_until = clock.now() + LEASE
        return link

    def settle(self, link: ExternalLink, wait_until: datetime | None = None) -> None:
        """Nothing more to do now, unless something has happened since the beginning."""
        link.lease = link.lease_until = None
        if link.requests != self.run.requests or self.again:
            link.due_at = clock.now()
        else:
            link.due_at = wait_until
            link.is_bulk = False

    async def finish(self, wait_until: datetime | None = None) -> None:
        async with self.link_step() as (session, link):
            had_error = link.error is not None
            link.failures = 0
            link.error = None
            link.last_synced_at = clock.now()
            self.settle(link, wait_until)
            if link.due_at is not None and link.due_at <= clock.now():
                await session.flush()
                await wake_ticket(session, link.id, link.connection_id)
            if had_error:
                await tell_viewers(session, link)
            await connection_worked(session, self.connection.id)

    def log(
        self,
        session: AsyncSession,
        link: ExternalLink,
        message: str,
        ticket: Ticket | None = None,
        level: LogLevel = LogLevel.INFO,
    ) -> None:
        key = ticket.key if ticket else None
        record(session, link.connection_id, message, level=level, link=link, ticket_key=key)

    async def context(
        self,
        session: AsyncSession,
        ticket: Ticket | None,
        remote_people: Iterable[RemotePerson] = (),
    ) -> tuple[list[Rule], Desk, People]:
        desk = await load_desk(session, self.project_link.project_id)
        users = [ticket.assignee, ticket.requester] if ticket else []
        people = await load_people(
            session,
            self.connection.id,
            self.project_link.project_id,
            remote_ids=[person.id for person in remote_people],
            users=[user for user in users if user is not None and not user.is_system],
        )
        return load_rules(self.project_link, desk), desk, people

    def is_old(self, happened_at: datetime) -> bool:
        """Whether it happened there before the link was started."""
        started_at = self.project_link.started_at
        return started_at is not None and happened_at < started_at

    def quiet(self, session: AsyncSession, happened_at: datetime) -> AbstractContextManager[None]:
        """Nobody must be told about old things."""
        return importing(session) if self.is_old(happened_at) else nullcontext()
