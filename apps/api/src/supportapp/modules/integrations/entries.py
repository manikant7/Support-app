"""Copies comments and files, each once, and internal ones only where they stay internal.

Changes and deletions of comments and files that exist already are not copied.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import structlog
from sqlalchemy import ColumnElement, and_, false, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.storage import get_store
from supportapp.modules.identity.models import User
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.local import People, connection_user, load_people
from supportapp.modules.integrations.models import (
    ExternalAttachment,
    ExternalComment,
    ExternalLink,
    LogLevel,
    ProjectLink,
)
from supportapp.modules.integrations.run import LONG_CALL_SECONDS, SETTLE, Plan, Steps, call
from supportapp.modules.integrations.texts import incoming_comment, marker, outgoing_comment
from supportapp.modules.integrations.values import REQUESTER, Rule, essence, shorten
from supportapp.modules.tickets.access import load_person, load_ticket
from supportapp.modules.tickets.activity import caused_by
from supportapp.modules.tickets.attachments import store_attachment
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility
from supportapp.modules.tickets.schemas import CommentCreate
from supportapp.modules.tickets.service import add_comment
from supportapp_connectors import (
    RemoteAttachment,
    RemoteComment,
    RemoteNotFound,
    RemoteRejected,
    RemoteTicket,
)

log = structlog.stdlib.get_logger(__name__)

MIN_CUT_LENGTH = 1000
"""A system that cuts long texts off does so later than this."""


def _visibility(internal: bool) -> Visibility:
    return Visibility.INTERNAL if internal else Visibility.PUBLIC


class Comments:
    def __init__(self, steps: Steps) -> None:
        self.steps = steps

    async def compare(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        actor: User,
        remote: RemoteTicket,
        comments: Sequence[RemoteComment],
        rules: list[Rule],
        people: People,
        plan: Plan,
    ) -> None:
        """Adds new ones here at once, and plans which to send."""
        steps = self.steps
        rows = list(
            await session.scalars(
                select(ExternalComment)
                .where(ExternalComment.external_link_id == link.id)
                .options(
                    joinedload(ExternalComment.comment)
                    .joinedload(Comment.author)
                    .lazyload(User.customer_org)
                )
                .order_by(ExternalComment.started_at, ExternalComment.id)
            )
        )
        known = {row.remote_id for row in rows}
        unclear = [row for row in rows if row.started_at is not None]
        reporter = next((rule.remote_field for rule in rules if rule.field == REQUESTER), "")
        added = 0
        for item in comments:
            if item.id in known:
                continue
            if item.is_own and unclear:
                row = next((row for row in unclear if _is_same_comment(row, item)), None)
                if row is not None:
                    row.remote_id, row.started_at = item.id, None
                    unclear.remove(row)
                    continue
                if not steps.connector.capabilities.comment_markers:
                    continue  # Could be ours. That is certain once nothing is unclear any more.
            if steps.project_link.direction.incoming:
                is_requester = item.author.id == remote.fields.get(reporter)
                await self._add_here(session, link, ticket, actor, item, people, is_requester)
                added += 1
        if added:
            steps.log(session, link, f"Comments copied here: {added}", ticket)
        if steps.project_link.direction.outgoing:
            await self._plan_sending(session, link, ticket, unclear, plan)

    async def _add_here(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        actor: User,
        item: RemoteComment,
        people: People,
        is_requester: bool,
    ) -> None:
        user = people.users.get(item.author.id)
        with self.steps.quiet(session, item.created_at):
            # The connection acts, not the author: a customer's comment would reopen the ticket,
            # but whether it is open is for the other system to say.
            comment = await add_comment(
                session,
                actor,
                ticket,
                CommentCreate(
                    body=incoming_comment(item.body), visibility=_visibility(item.internal)
                ),
                author=user,
                author_name=None if user else _name(item.author.name),
                answers=user.role.is_staff if user else not is_requester,
            )
        comment.created_at = min(item.created_at, comment.created_at)
        session.add(
            ExternalComment(external_link_id=link.id, comment_id=comment.id, remote_id=item.id)
        )

    async def _plan_sending(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        unclear: list[ExternalComment],
        plan: Plan,
    ) -> None:
        waiting = [
            row.started_at + SETTLE
            for row in unclear
            if row.started_at and self.steps.read_at < row.started_at + SETTLE
        ]
        if waiting:
            plan.wait(min(waiting))  # Others wait too, to keep the order.
            return
        await session.flush()
        link_settings = self.steps.project_link
        allowed = _is_outgoing(link_settings, Comment)
        if may_send_internal(link_settings, self.steps):
            times = (link_settings.internal_since, link_settings.outgoing_since)
            since = max(time for time in times if time)
            allowed = or_(
                allowed,
                and_(Comment.visibility == Visibility.INTERNAL, _arrived_since(Comment, since)),
            )
        is_known = (
            select(ExternalComment.id)
            .where(
                ExternalComment.external_link_id == link.id,
                ExternalComment.comment_id == Comment.id,
            )
            .exists()
        )
        new = await session.scalars(
            select(Comment.id)
            .where(Comment.ticket_id == ticket.id, allowed, ~is_known)
            .order_by(Comment.created_at, Comment.id)
        )
        plan.comments = [*(row.comment_id for row in unclear), *new]

    async def send(self, comment_id: UUID) -> None:
        steps = self.steps
        async with steps.link_step() as (session, link):
            # Read again, because an administrator may have turned it off since.
            settings = await session.get_one(ProjectLink, steps.project_link.id)
            comment = await session.get_one(
                Comment, comment_id, options=[load_person(Comment.author)]
            )
            internal = comment.visibility is not Visibility.PUBLIC
            if (
                not settings.direction.outgoing
                or not settings.sync_comments
                or (internal and not may_send_internal(settings, steps))
            ):
                return
            body = outgoing_comment(comment)
            row = await self._row(session, link, comment_id)
            if row is None:
                row = ExternalComment(external_link_id=link.id, comment_id=comment_id)
                session.add(row)
            row.started_at = clock.now()

        error: str | None = None
        result: RemoteComment | None = None
        try:
            result = await call(
                steps.connector.add_comment(
                    steps.remote_id, body, internal=internal, marker=marker(comment_id)
                )
            )
        except RemoteRejected as refusal:
            error = str(refusal)

        async with steps.ticket_step() as (session, link, ticket):
            row = await self._row(session, link, comment_id)
            assert row is not None  # noqa: S101 - added above
            row.started_at = None
            row.error = error
            if result is None:
                message = f"A comment was refused: {error}"
                steps.log(session, link, message, ticket, LogLevel.ERROR)
                return
            row.remote_id = result.id
            steps.log(session, link, "Comment copied there", ticket)
            if internal and not result.internal:
                await self._stop_internal(session, link, ticket)

    async def _row(
        self, session: AsyncSession, link: ExternalLink, comment_id: UUID
    ) -> ExternalComment | None:
        return await session.scalar(
            select(ExternalComment).where(
                ExternalComment.external_link_id == link.id,
                ExternalComment.comment_id == comment_id,
            )
        )

    async def _stop_internal(
        self, session: AsyncSession, link: ExternalLink, ticket: Ticket
    ) -> None:
        """Cannot happen with a correct connector. If it does, it must not happen twice."""
        await session.execute(
            update(ProjectLink)
            .where(ProjectLink.connection_id == link.connection_id)
            .values(send_internal=False)
        )
        message = (
            "An internal note may have become visible to customers there. Please check that. "
            "Internal notes are no longer sent through this connection"
        )
        self.steps.log(session, link, message, ticket, LogLevel.ERROR)
        log.error("internal_note_became_public", connector=self.steps.connection.kind)


class Files:
    def __init__(self, steps: Steps) -> None:
        self.steps = steps

    async def compare(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        files: Sequence[RemoteAttachment],
        plan: Plan,
    ) -> None:
        if not self.steps.has_files:
            return
        rows = list(
            await session.scalars(
                select(ExternalAttachment)
                .where(ExternalAttachment.external_link_id == link.id)
                .options(joinedload(ExternalAttachment.attachment))
                .order_by(ExternalAttachment.started_at, ExternalAttachment.id)
            )
        )
        known = {row.remote_id for row in rows}
        unclear = [row for row in rows if row.started_at is not None]
        for item in files:
            if item.id in known:
                continue
            if item.is_own and unclear:
                row = next((row for row in unclear if _is_same_file(row, item)), None)
                if row is None:
                    continue  # As for comments.
                row.remote_id, row.started_at = item.id, None
                unclear.remove(row)
            elif self.steps.project_link.direction.incoming:
                if item.size > _size_limit():
                    self._skip(session, link, ticket, item, "it is too large")
                else:
                    plan.downloads.append(item)
        if self.steps.project_link.direction.outgoing:
            await self._plan_sending(session, link, ticket, unclear, plan)

    async def _plan_sending(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        unclear: list[ExternalAttachment],
        plan: Plan,
    ) -> None:
        waiting = [
            row.started_at + SETTLE
            for row in unclear
            if row.started_at and self.steps.read_at < row.started_at + SETTLE
        ]
        if waiting:
            plan.wait(min(waiting))
            return
        is_known = (
            select(ExternalAttachment.id)
            .where(
                ExternalAttachment.external_link_id == link.id,
                ExternalAttachment.attachment_id == Attachment.id,
            )
            .exists()
        )
        # Internal files are never sent, because no connector can promise that they stay internal.
        new = await session.scalars(
            select(Attachment.id)
            .where(
                Attachment.ticket_id == ticket.id,
                _is_outgoing(self.steps.project_link, Attachment),
                ~is_known,
            )
            .order_by(Attachment.created_at, Attachment.id)
        )
        plan.uploads = [*(row.attachment_id for row in unclear if row.attachment_id), *new]

    def _skip(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        item: RemoteAttachment,
        reason: str,
    ) -> None:
        session.add(
            ExternalAttachment(
                external_link_id=link.id,
                remote_id=item.id,
                filename=shorten(item.filename.replace("\x00", ""), 255) or "file",
                error=f"not copied here, because {reason}",
            )
        )
        message = f"A file was not copied here, because {reason}"
        self.steps.log(session, link, message, ticket, LogLevel.WARNING)

    async def send(self, attachment_id: UUID) -> None:
        steps = self.steps
        async with steps.link_step() as (session, link):
            settings = await session.get_one(ProjectLink, steps.project_link.id)
            file = await session.get_one(Attachment, attachment_id)
            if (
                file.visibility is not Visibility.PUBLIC
                or not settings.direction.outgoing
                or not settings.sync_attachments
            ):
                return
            row = await self._row(session, link, attachment_id)
            if row is None:
                row = ExternalAttachment(
                    external_link_id=link.id, attachment_id=file.id, filename=file.filename
                )
                session.add(row)
            row.started_at = clock.now()

        error: str | None = None
        result: RemoteAttachment | None = None
        try:
            stored = await get_store().get_async(file.storage_path)
            content = bytes(await stored.bytes_async())
            result = await call(
                steps.connector.add_attachment(
                    steps.remote_id, file.filename, file.content_type, content
                ),
                LONG_CALL_SECONDS,
            )
        except RemoteRejected as refusal:
            error = str(refusal)
        except FileNotFoundError:
            error = "it is missing in the storage"

        async with steps.ticket_step() as (session, link, ticket):
            row = await self._row(session, link, attachment_id)
            assert row is not None  # noqa: S101 - added above
            row.started_at = None
            row.error = error
            if result is None:
                message = f"A file was refused: {error}"
                steps.log(session, link, message, ticket, LogLevel.ERROR)
                return
            row.remote_id = result.id
            steps.log(session, link, "File copied there", ticket)

    async def _row(
        self, session: AsyncSession, link: ExternalLink, attachment_id: UUID
    ) -> ExternalAttachment | None:
        return await session.scalar(
            select(ExternalAttachment).where(
                ExternalAttachment.external_link_id == link.id,
                ExternalAttachment.attachment_id == attachment_id,
            )
        )

    async def _download(self, item: RemoteAttachment) -> bytes | None:
        """None if it is larger than it said."""
        content = bytearray()
        async for chunk in self.steps.connector.download_attachment(self.steps.remote_id, item.id):
            content += chunk
            if len(content) > _size_limit():
                return None
        return bytes(content)

    async def fetch(self, item: RemoteAttachment, remote: RemoteTicket) -> None:
        steps = self.steps
        reason = "it is too large"
        content: bytes | None = None
        try:
            content = await call(self._download(item), LONG_CALL_SECONDS)
        except RemoteNotFound:
            reason = "it no longer exists"
        except RemoteRejected as error:
            reason = f"the other system refused that: {error}"
        if content is None:
            async with steps.ticket_step() as (session, link, ticket):
                self._skip(session, link, ticket, item, reason)
            return

        async with transaction() as session:
            assert steps.run.ticket_id is not None  # noqa: S101
            current = await load_ticket(session, steps.run.ticket_id)
            assert current is not None  # noqa: S101
            updated_at = current.updated_at
            actor = await connection_user(session, steps.connection)
            people = await load_people(
                session,
                steps.connection.id,
                steps.project_link.project_id,
                remote_ids=[item.author.id],
                users=[],
            )
            user = people.users.get(item.author.id)
            with (
                caused_by(session, f"sync:{steps.connection.id}"),
                steps.quiet(session, item.created_at),
            ):
                # Stores the content and only then locks the ticket.
                attachment = await store_attachment(
                    session,
                    actor,
                    current,
                    content,
                    filename=item.filename,
                    content_type=item.content_type,
                    size=len(content),
                    visibility=_visibility(item.internal),
                    author=user,
                    author_name=None if user else _name(item.author.name),
                    answers=False,
                )
            link, ticket = await steps.lock_ticket(session)
            if steps.is_old(item.created_at) and steps.is_old(remote.created_at):
                ticket.updated_at = updated_at
            attachment.created_at = min(item.created_at, attachment.created_at)
            session.add(
                ExternalAttachment(
                    external_link_id=link.id,
                    attachment_id=attachment.id,
                    remote_id=item.id,
                    filename=attachment.filename,
                )
            )
            steps.log(session, link, "File copied here", ticket)


def _size_limit() -> int:
    return get_settings().max_attachment_mb * 1024 * 1024


def _name(name: str) -> str:
    return shorten(" ".join(name.replace("\x00", "").split()), 200) or "?"


def _is_outgoing(link: ProjectLink, model: type[Comment] | type[Attachment]) -> ColumnElement[bool]:
    """What customers see here may be seen by customers there."""
    if link.outgoing_since is None:
        return false()
    return and_(model.visibility == Visibility.PUBLIC, _arrived_since(model, link.outgoing_since))


def _arrived_since(model: type[Comment] | type[Attachment], time: datetime) -> ColumnElement[bool]:
    """By the time in the ID. `created_at` can be older, if it came here from a third system."""
    milliseconds = int(time.timestamp() * 1000)
    return model.id >= UUID(int=milliseconds << 80)


def may_send_internal(link: ProjectLink, steps: Steps) -> bool:
    return (
        link.send_internal
        and link.internal_since is not None
        and steps.connector.capabilities.internal_comments
    )


def _is_same_comment(row: ExternalComment, item: RemoteComment) -> bool:
    """Whether a comment from our account is the one whose answer was lost."""
    if item.marker is not None:
        return item.marker == marker(row.comment_id)
    ours, theirs = essence(outgoing_comment(row.comment)), essence(item.body)
    return ours == theirs or (len(theirs) > MIN_CUT_LENGTH and ours.startswith(theirs))


def _is_same_file(row: ExternalAttachment, item: RemoteAttachment) -> bool:
    file = row.attachment
    return (
        file is not None
        and file.size == item.size
        and essence(file.filename) == essence(item.filename)
    )
