"""Brings one ticket here and its counterpart in another system to the same state.

`sync_ticket` can be interrupted anywhere and run again. These rules make that safe:

- What has to be done is a property of the row in `external_link`, not of a job.
- No transaction is open during a request to the remote system.
- The comparison happens in one transaction with the ticket locked, after everything has been read
  from the remote system. So nothing that people do here in the meantime is overlooked.
- Before something is written there, what is sent is recorded, and afterwards what came back. If
  only the first has happened, the next run looks for the result before it writes again.
"""

from collections.abc import Sequence
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from supportapp.core.db import transaction
from supportapp.modules.integrations.connectors import AnyConnector, open_connector
from supportapp.modules.integrations.creation import CreationHere, CreationThere
from supportapp.modules.integrations.entries import Comments, Files
from supportapp.modules.integrations.fields import Fields
from supportapp.modules.integrations.local import connection_user, remember_people
from supportapp.modules.integrations.models import (
    ExternalLink,
    LinkState,
    LogLevel,
    ProjectLink,
    Review,
)
from supportapp.modules.integrations.run import (
    LeaseLostError,
    Plan,
    PostponedError,
    Run,
    Steps,
    StoppedError,
    begin,
    call,
    failed,
    release,
)
from supportapp.modules.tickets.models import Ticket
from supportapp.modules.tickets.service import publish_change
from supportapp_connectors import (
    ConnectorError,
    RemoteAttachment,
    RemoteComment,
    RemoteNotFound,
    RemotePerson,
    RemoteTicket,
)

log = structlog.stdlib.get_logger(__name__)


async def sync_ticket(link_id: UUID) -> None:
    """Does nothing if nothing is due. Never raises because of one ticket: what has to happen next
    is then in its row."""
    run = await begin(link_id)
    if run is None:
        return
    try:
        async with open_connector(run.connection) as connector:
            await _Sync(run, connector).execute()
    except LeaseLostError:
        log.warning("sync_lease_lost", link_id=str(link_id))
    except StoppedError:
        await release(run)
    except PostponedError as error:
        await release(run, error.until)
    except Exception as error:
        if not isinstance(error, ConnectorError):
            log.exception("sync_failed", link_id=str(link_id))
        await failed(run, error)


def _mentioned(
    remote: RemoteTicket, comments: Sequence[RemoteComment], files: Sequence[RemoteAttachment]
) -> list[RemotePerson]:
    return [
        *remote.people.values(),
        *(comment.author for comment in comments),
        *(file.author for file in files),
    ]


class _Sync:
    def __init__(self, run: Run, connector: AnyConnector) -> None:
        self.run = run
        self.connector = connector
        self.steps = Steps(run, connector)
        self.fields = Fields(self.steps)
        self.comments = Comments(self.steps)
        self.files = Files(self.steps)
        self.there = CreationThere(self.steps, self.fields)
        self.here = CreationHere(self.steps, self.fields)

    async def execute(self) -> None:
        remote = await (self._read() if self.run.remote_id else self.there.create())
        if remote is None or not await self._is_in_place(remote):
            return
        if self.run.ticket_id is None:
            await self.here.check_foreign(remote)
        else:
            await self.fields.find_people(self.run.ticket_id)
        comments: list[RemoteComment] = []
        files: list[RemoteAttachment] = []
        if self.steps.project_link.sync_comments:
            comments = await call(self.connector.list_comments(remote.id))
        if self.steps.has_files:
            files = await call(self.connector.list_attachments(remote.id))
        people = _mentioned(remote, comments, files)
        async with transaction() as session:
            await remember_people(session, self.run.connection.id, people)

        plan = await self._compare(remote, comments, files)
        if plan is None:
            return
        await self.fields.write(plan)
        for comment_id in plan.comments:
            await self.comments.send(comment_id)
        for attachment_id in plan.uploads:
            await self.files.send(attachment_id)
        for file in plan.downloads:
            await self.files.fetch(file, remote)
        await self.steps.finish(plan.wait_until)

    async def _read(self) -> RemoteTicket | None:
        try:
            return await call(self.connector.fetch_ticket(self.steps.remote_id))
        except RemoteNotFound:
            pass
        if self.run.ticket_id is None:
            async with self.steps.link_step() as (session, link):
                await session.delete(link)
            return None
        message = "The ticket no longer exists there, or the account cannot see it"
        async with self.steps.ticket_step() as (session, link, ticket):
            await self._needs_review(session, link, ticket, Review.DELETED, message)
        return None

    async def _needs_review(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        review: Review,
        message: str,
    ) -> None:
        if link.review is not review:
            link.review = review
            self.steps.log(session, link, message, ticket, LogLevel.WARNING)
            await publish_change(session, ticket)
        link.error = None
        link.failures = 0
        self.steps.settle(link)

    async def _is_in_place(self, remote: RemoteTicket) -> bool:
        """Find out which project link is responsible, and remember where the ticket is."""
        current = self.run.project_link
        if current is not None and current.remote_scope == remote.scope:
            async with self.steps.link_step() as (_, link):
                self._remember(link, remote)
                link.review = None
            return True
        if self.run.ticket_id is not None:
            message = "The ticket was moved to another place there"
            async with self.steps.ticket_step() as (session, link, ticket):
                self._remember(link, remote)
                await self._needs_review(session, link, ticket, Review.MOVED, message)
            return False
        self.run.project_link = None
        async with self.steps.link_step() as (session, link):
            found = await session.scalar(
                select(ProjectLink)
                .where(
                    ProjectLink.connection_id == link.connection_id,
                    ProjectLink.remote_scope == remote.scope,
                    ProjectLink.state != LinkState.DRAFT,
                )
                .options(selectinload(ProjectLink.mappings))
            )
            if found is None or not found.direction.incoming:
                await session.delete(link)  # Not our business.
                return False
            link.project_link_id = found.id
            self._remember(link, remote)
            if found.state is not LinkState.ACTIVE:
                link.lease = link.lease_until = None  # It stays due until it is started again.
                return False
        self.run.project_link = found
        return True

    def _remember(self, link: ExternalLink, remote: RemoteTicket) -> None:
        link.remote_key = remote.key[:200]
        link.remote_url = remote.url
        link.read_at = self.steps.read_at
        if link.remote_updated_at != remote.updated_at:
            link.remote_updated_at = remote.updated_at
            link.remote_updated_seen_at = self.steps.read_at

    async def _compare(
        self,
        remote: RemoteTicket,
        comments: Sequence[RemoteComment],
        files: Sequence[RemoteAttachment],
    ) -> Plan | None:
        """Everything that changes here happens in one transaction. None if the ticket is not
        wanted here."""
        mentioned = _mentioned(remote, comments, files)
        plan = Plan()
        if self.run.ticket_id is not None:
            async with self.steps.ticket_step() as (session, link, ticket):
                actor = await connection_user(session, self.run.connection)
                rules, desk, people = await self.steps.context(session, ticket, mentioned)
                await self.fields.compare(
                    session, link, ticket, actor, remote, rules, desk, people, plan
                )
                await self.comments.compare(
                    session, link, ticket, actor, remote, comments, rules, people, plan
                )
                await self.files.compare(session, link, ticket, files, plan)
                link.sending = plan.fields
            return plan

        async with self.steps.link_step() as (session, link):
            actor = await connection_user(session, self.run.connection)
            rules, desk, people = await self.steps.context(session, None, mentioned)
            if not self.here.is_wanted(remote, rules, desk):
                link.error = None
                link.failures = 0
                self.steps.settle(link)
                return None
            await self.here.recheck(session, link)
            with self.steps.quiet(session, remote.created_at):
                ticket = await self.here.create(session, link, actor, remote, rules, desk, people)
                await self.comments.compare(
                    session, link, ticket, actor, remote, comments, rules, people, plan
                )
            await self.files.compare(session, link, ticket, files, plan)
            self.here.keep_times(ticket, remote)
            ticket_id = ticket.id
        self.run.ticket_id = ticket_id
        return plan
