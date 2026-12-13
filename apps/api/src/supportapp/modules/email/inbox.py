"""Turns received email into tickets and comments.

Anyone can write anything into the sender field, so an address proves little. These are the rules:

- A customer's address is enough for what that customer may do: open a ticket, and answer in tickets
  they can see. Whatever results is sent to the real owner of the address.
- Staff are only believed if they answer an email of ours and name its Message-ID, which is random
  and was sent to nobody else. Then it is their reply or note. Otherwise the application adds an
  internal note that says who it claims to be from.
- Anyone else who names a message of the thread, such as a colleague in copy, is quoted in an
  internal note too. Staff decide what to do with it.
- The key of a ticket in the subject only counts for people who can see the ticket.
"""

import asyncio
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.modules.email.compose import one_line, own_message_id
from supportapp.modules.email.connection import Imap, MailServerError
from supportapp.modules.email.models import (
    IncomingEmail,
    IncomingState,
    Mailbox,
    OutgoingEmail,
    OutgoingState,
)
from supportapp.modules.email.notices import ticket_url
from supportapp.modules.email.oauth import forget_tokens
from supportapp.modules.email.parse import File, Received, parse
from supportapp.modules.email.quotes import strip_repetition
from supportapp.modules.email.service import imap_server, log_in
from supportapp.modules.email.text import escape_markdown
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.schemas import UserCreate
from supportapp.modules.identity.service import create_user, system_user
from supportapp.modules.projects.models import Priority, Project, StatusCategory
from supportapp.modules.projects.workflow import first_status
from supportapp.modules.tickets.access import TICKET_KEY, get_ticket, load_ticket
from supportapp.modules.tickets.activity import BY_EMAIL, caused_by
from supportapp.modules.tickets.attachments import store_attachment
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, open_ticket, update_ticket

log = structlog.stdlib.get_logger(__name__)

BATCH_SIZE = 50
"""Messages for each run. The next one is a minute later."""
MAX_ATTEMPTS = 10  # Several hours.
MAX_DELAY = timedelta(hours=1)
MAX_PER_SENDER_PER_HOUR = 50
MAX_FILES = 50
MAX_TEXT = 40_000
MAX_RAW = 60 * 1024 * 1024
"""Of a larger message, only the beginning is read, which holds the text."""
BEGINNING = 1024 * 1024
LOOK_BACK = timedelta(days=30)

_ANSWER_PREFIX = re.compile(
    r"^(?:(?:re|aw|sv|antw|r|res|rif|回复|答复|返信)\s*[:\uff1a]\s*)+", re.I
)
_KEY_IN_SUBJECT = re.compile(rf"\[({TICKET_KEY.pattern})\]")


class RefusedError(Exception):
    """The sender may not write here. An administrator may want to change that."""


@dataclass(frozen=True, slots=True)
class _Result:
    state: IncomingState
    reason: str | None = None
    ticket_id: UUID | None = None
    comment_id: UUID | None = None


# Who writes about what


async def _system(session: AsyncSession) -> User:
    return await system_user(session, "email", "Email")


@dataclass(frozen=True, slots=True)
class _Thread:
    ticket: Ticket
    proven: bool
    """Whether the sender has an email that was sent only to them."""


async def _find_thread(
    session: AsyncSession, received: Received, sender: User | None
) -> _Thread | None:
    ids = [own_message_id(reference) for reference in received.references]
    if not ids:
        return None
    sent = {
        row.message_id: row
        for row in await session.execute(
            select(
                OutgoingEmail.message_id, OutgoingEmail.ticket_id, OutgoingEmail.recipient_id
            ).where(OutgoingEmail.message_id.in_(ids), OutgoingEmail.ticket_id.is_not(None))
        )
    }
    known = {
        row.message_id: row.ticket_id
        for row in await session.execute(
            select(IncomingEmail.message_id, IncomingEmail.ticket_id).where(
                IncomingEmail.message_id.in_(ids), IncomingEmail.ticket_id.is_not(None)
            )
        )
    }
    for message_id in ids:
        ticket_id = sent[message_id].ticket_id if message_id in sent else known.get(message_id)
        if ticket_id is None:
            continue
        ticket = await load_ticket(session, ticket_id)
        if ticket is None:
            continue
        proven = sender is not None and any(
            row.ticket_id == ticket_id and row.recipient_id == sender.id for row in sent.values()
        )
        return _Thread(ticket, proven)
    return None


async def _visible(session: AsyncSession, user: User | None, key: str) -> Ticket | None:
    if user is None:
        return None
    try:
        return await get_ticket(session, user, key)
    except HTTPException:
        return None


async def _find_ticket(
    session: AsyncSession, received: Received, sender: User | None
) -> _Thread | None:
    if thread := await _find_thread(session, received, sender):
        return thread
    for match in _KEY_IN_SUBJECT.finditer(received.subject):
        if ticket := await _visible(session, sender, match[1]):
            return _Thread(ticket, proven=False)
    return None


async def _check_rate(session: AsyncSession, row: IncomingEmail, sender: str) -> None:
    recent = await session.scalar(
        select(func.count())
        .select_from(IncomingEmail)
        .where(
            IncomingEmail.sender == sender,
            IncomingEmail.state == IncomingState.DONE,
            IncomingEmail.created_at > datetime.now(UTC) - timedelta(hours=1),
            IncomingEmail.id != row.id,
        )
    )
    if (recent or 0) >= MAX_PER_SENDER_PER_HOUR:
        raise RefusedError("this sender has written too often within an hour")


async def _find_or_add_sender(
    session: AsyncSession, mailbox: Mailbox, received: Received, sender: User | None
) -> User:
    if sender is None:
        if not mailbox.accept_unknown:
            raise RefusedError(
                "the sender has no account, and this mailbox accepts only known people"
            )
        sender = await create_user(
            session,
            UserCreate(email=received.sender or "", name=received.sender_name, role=Role.CUSTOMER),
        )
    return sender


# Writing


def _describe_left_out(received: Received, *, cut: bool) -> str:
    limit = get_settings().max_attachment_mb * 1024 * 1024
    names = [file.name for file in received.files if len(file.content) > limit]
    names += [file.name for file in received.files[MAX_FILES:]]
    lines = []
    if cut:
        lines.append("*The email was too large. Its files are missing.*")
    elif names:
        shown = ", ".join(escape_markdown(name[:100]) for name in names[:20])
        lines.append(f"*Too large or too many, and therefore missing: {shown}*")
    return "\n\n".join(lines)


def _full_text(received: Received, text: str, *, cut: bool) -> str:
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n\n*The rest of this text is in the file email.md.*"
    missing = _describe_left_out(received, cut=cut)
    return "\n\n".join(part for part in (text, missing) if part) or "*This email has no text.*"


def _wanted_files(received: Received) -> list[File]:
    limit = get_settings().max_attachment_mb * 1024 * 1024
    files = [file for file in received.files[:MAX_FILES] if len(file.content) <= limit]
    if len(received.text) > MAX_TEXT:
        files.append(File("email.md", "text/markdown", received.text.encode(), inline=False))
    return files


async def _add_comment(
    session: AsyncSession,
    received: Received,
    sender: User | None,
    thread: _Thread,
    mailbox: Mailbox,
    *,
    cut: bool,
) -> _Result | None:
    """None if it must become a new ticket, because this one is closed."""
    system = await _system(session)
    ticket = await load_ticket(session, thread.ticket.id, lock=True)
    if ticket is None:
        return None
    visible = await _visible(session, sender, ticket.key) is not None
    closed = ticket.status_category is StatusCategory.CLOSED
    text = _full_text(received, strip_repetition(received.text), cut=cut)

    actor, author_name, visibility = system, None, Visibility.INTERNAL
    if sender and visible and not sender.role.is_staff:
        if closed:
            return None
        actor, visibility = sender, Visibility.PUBLIC
    elif sender and visible and thread.proven:
        actor = sender
        if sender.id == ticket.requester_id or mailbox.staff_can_reply:
            visibility = Visibility.PUBLIC
    else:
        author_name = one_line(f"{received.sender_name} <{received.sender}>", 200)

    comment = await add_comment(
        session,
        actor,
        ticket,
        CommentCreate(body=text, visibility=visibility),
        author_name=author_name,
    )
    if actor is system and ticket.status_category in (
        StatusCategory.WAITING,
        StatusCategory.RESOLVED,
    ):
        # Somebody must look at it, as after an answer by the customer.
        reopened = await first_status(session, ticket.project_id, StatusCategory.OPEN)
        await update_ticket(
            session, system, ticket, TicketUpdate(version=ticket.version, status_id=reopened.id)
        )
    return _Result(IncomingState.DONE, ticket_id=ticket.id, comment_id=comment.id)


async def _open_ticket(
    session: AsyncSession,
    received: Received,
    sender: User,
    mailbox: Mailbox,
    closed: Ticket | None,
    *,
    cut: bool,
) -> _Result:
    project = closed.project if closed and not closed.project.is_archived else None
    if project is None and mailbox.project_id:
        project = await session.get(Project, mailbox.project_id)
    if project is None:
        raise RefusedError("this mailbox has no project for new tickets")
    if not sender.role.is_staff and not project.customer_visible:
        raise RefusedError(f"the project {project.key} is not open to customers")
    text = _full_text(received, received.text, cut=cut)
    if closed:
        text = f"Continues [{closed.key}]({ticket_url(closed, sender)}).\n\n{text}"
    title = _ANSWER_PREFIX.sub("", received.subject)
    if closed:
        title = _ANSWER_PREFIX.sub("", title.replace(f"[{closed.key}]", "").strip())
    ticket = await open_ticket(
        session,
        await _system(session) if sender.role.is_staff else sender,
        project,
        title=one_line(title, 200) or "(no subject)",
        description=text,
        type_id=None,
        priority=Priority.NORMAL,
        form=[],
        values={},
        requester=sender,
    )
    return _Result(IncomingState.DONE, ticket_id=ticket.id)


async def _note_bounces(session: AsyncSession, received: Received) -> None:
    if received.bounced:
        await session.execute(
            update(OutgoingEmail)
            .where(
                OutgoingEmail.message_id.in_(received.bounced),
                OutgoingEmail.state == OutgoingState.SENT,
            )
            .values(
                state=OutgoingState.FAILED,
                error="another mail server could not deliver it, see the message in the mailbox",
            )
        )


async def _handle(
    session: AsyncSession, row: IncomingEmail, mailbox: Mailbox, received: Received, *, cut: bool
) -> _Result:
    # The same message can arrive in two mailboxes, which are read at the same time.
    key = func.hashtextextended(received.message_id, 0)
    await session.execute(select(func.pg_advisory_xact_lock(key)))
    seen = await session.scalar(
        select(IncomingEmail.id)
        .where(
            IncomingEmail.message_id == received.message_id,
            IncomingEmail.id != row.id,
            (IncomingEmail.state == IncomingState.DONE) | IncomingEmail.ticket_id.is_not(None),
        )
        .limit(1)
    )
    if seen:
        return _Result(IncomingState.IGNORED, "it has been received before")
    await _note_bounces(session, received)
    if received.automatic or received.sender is None:
        return _Result(IncomingState.IGNORED, received.automatic)
    ours = select(OutgoingEmail.id).where(OutgoingEmail.message_id == received.message_id)
    if await session.scalar(ours):
        return _Result(IncomingState.IGNORED, "it is an email of ours")

    sender = await session.scalar(select(User).where(User.email == received.sender))
    if sender and not sender.is_active:
        raise RefusedError("the account of the sender is deactivated")
    await _check_rate(session, row, received.sender)
    thread = await _find_ticket(session, received, sender)
    if thread:
        result = await _add_comment(session, received, sender, thread, mailbox, cut=cut)
        if result:
            return result
    sender = await _find_or_add_sender(session, mailbox, received, sender)
    closed = thread.ticket if thread else None
    return await _open_ticket(session, received, sender, mailbox, closed, cut=cut)


# Files, each in a transaction of its own, because storing them can take long


async def _is_repeated(session: AsyncSession, ticket: Ticket, file: File) -> bool:
    """Whether the ticket has this picture already. Signatures bring theirs with every answer."""
    if not file.inline:
        return False
    same = select(Attachment.id).where(
        Attachment.ticket_id == ticket.id,
        Attachment.filename == file.name,
        Attachment.size == len(file.content),
    )
    return await session.scalar(same.limit(1)) is not None


async def _store_file(row_id: UUID, index: int, file: File) -> None:
    async with transaction() as session:
        row = await session.get_one(IncomingEmail, row_id, with_for_update=True)
        if row.files_done != index or row.ticket_id is None:
            return  # Another worker was faster.
        row.files_done = index + 1
        ticket = await load_ticket(session, row.ticket_id)
        if ticket is None or await _is_repeated(session, ticket, file):
            return
        author_name, visibility = None, Visibility.PUBLIC
        if row.comment_id:
            comment = await session.get_one(Comment, row.comment_id)
            actor = await session.get_one(User, comment.author_id)
            author_name, visibility = comment.author_name, comment.visibility
        elif ticket.requester.role.is_staff:
            actor, author_name = await _system(session), ticket.requester.name
        else:
            actor = ticket.requester
        with caused_by(session, BY_EMAIL):
            await store_attachment(
                session,
                actor,
                ticket,
                file.content,
                filename=file.name,
                content_type=file.content_type,
                size=len(file.content),
                visibility=visibility,
                author_name=author_name,
            )


# Messages


async def _process(row_id: UUID, raw: bytes, *, cut: bool) -> None:
    async with transaction() as session:
        own = list(await session.scalars(select(Mailbox.address)))
    received = await asyncio.to_thread(parse, raw, own)
    if cut:
        received = replace(received, files=[])
    files = _wanted_files(received)

    async with transaction() as session:
        row = await session.get(IncomingEmail, row_id, with_for_update=True)
        if row is None or row.state is not IncomingState.PENDING:
            return
        row.message_id, row.sender = received.message_id, received.sender
        row.subject = received.subject
        if row.ticket_id is None:
            mailbox = await session.get_one(Mailbox, row.mailbox_id)
            try:
                with caused_by(session, BY_EMAIL):
                    result = await _handle(session, row, mailbox, received, cut=cut)
            except RefusedError as refusal:
                result = _Result(IncomingState.REFUSED, str(refusal))
            row.reason = result.reason
            row.ticket_id, row.comment_id = result.ticket_id, result.comment_id
            if result.ticket_id is None or not files:
                row.state = result.state
                return

    problems = []
    for index in range(row.files_done, len(files)):
        try:
            await _store_file(row_id, index, files[index])
        except HTTPException as error:  # Such as a ticket that was closed in the meantime.
            problems.append(f"{files[index].name}: {error.detail}")
            async with transaction() as session:
                await session.execute(
                    update(IncomingEmail)
                    .where(IncomingEmail.id == row_id, IncomingEmail.files_done == index)
                    .values(files_done=index + 1)
                )
    async with transaction() as session:
        row = await session.get_one(IncomingEmail, row_id, with_for_update=True)
        if row.state is IncomingState.PENDING and row.files_done >= len(files):
            row.state = IncomingState.DONE
            row.reason = "; ".join(problems) or None


async def _start_attempt(row_id: UUID) -> bool:
    """Counted before it begins, in case the message kills the worker."""
    async with transaction() as session:
        row = await session.get(IncomingEmail, row_id, with_for_update=True)
        now = datetime.now(UTC)
        if row is None or row.state is not IncomingState.PENDING or row.next_attempt_at > now:
            return False
        if row.attempts >= MAX_ATTEMPTS:
            row.state = IncomingState.FAILED
            row.reason = row.reason or "reading it was interrupted too often"
            return False
        row.next_attempt_at = now + min(timedelta(minutes=2**row.attempts), MAX_DELAY)
        row.attempts += 1
    return True


async def _finish(row_id: UUID, state: IncomingState, reason: str) -> None:
    async with transaction() as session:
        row = await session.get(IncomingEmail, row_id, with_for_update=True)
        if row and row.state is IncomingState.PENDING:
            row.state, row.reason = state, reason


async def _receive_message(inbox: Imap, row_id: UUID, uid: int) -> None:
    if not await _start_attempt(row_id):
        return
    size = await asyncio.to_thread(inbox.size, uid)
    raw = None
    cut = size is not None and size > MAX_RAW
    if size is not None:
        raw = await asyncio.to_thread(inbox.fetch, uid, BEGINNING if cut else MAX_RAW)
    if raw is None:
        await _finish(row_id, IncomingState.FAILED, "it is no longer in the mailbox")
        return
    try:
        await _process(row_id, raw, cut=cut)
    except Exception as error:
        # Other messages must not wait for this one.
        log.exception("email_not_received", id=str(row_id))
        detail = error.detail if isinstance(error, HTTPException) else "see the log of the worker"
        async with transaction() as session:
            row = await session.get(IncomingEmail, row_id, with_for_update=True)
            if row and row.state is IncomingState.PENDING:
                row.reason = f"an unexpected error: {detail}"
                if row.attempts >= MAX_ATTEMPTS:
                    row.state = IncomingState.FAILED
        return
    await asyncio.to_thread(inbox.mark_read, uid)


# Mailboxes


async def _note_new(mailbox: Mailbox, inbox: Imap) -> bool:
    """List messages that have arrived, so that none is forgotten whatever happens to it. False if
    someone changed the settings in the meantime."""
    if mailbox.uid_validity == inbox.uid_validity:
        uids = await asyncio.to_thread(inbox.uids_after, mailbox.last_uid)
        last = max([mailbox.last_uid, *uids])
    else:
        # The first time, or the server has numbered all messages anew. Those that were received
        # before are then recognised by their Message-ID.
        start = mailbox.receive_since
        if mailbox.uid_validity is not None:
            start = max(start, datetime.now(UTC) - LOOK_BACK)
        uids = await asyncio.to_thread(inbox.uids_since, start)
        last = max([inbox.uid_next - 1, 0, *uids])
    now = datetime.now(UTC)
    async with transaction() as session:
        row = await session.get(Mailbox, mailbox.id, with_for_update=True)
        if row is None or (row.uid_validity, row.last_uid, row.receive_since) != (
            mailbox.uid_validity, mailbox.last_uid, mailbox.receive_since,
        ):  # fmt: skip
            return False
        for uid in uids:
            await session.execute(
                insert(IncomingEmail)
                .values(
                    mailbox_id=mailbox.id,
                    uid_validity=inbox.uid_validity,
                    uid=uid,
                    subject="",
                    state=IncomingState.PENDING,
                    attempts=0,
                    files_done=0,
                    next_attempt_at=now,
                    created_at=now,
                )
                .on_conflict_do_nothing()
            )
        row.uid_validity, row.last_uid = inbox.uid_validity, last
        # The old numbers now mean nothing, or other messages. The search has found them again.
        await session.execute(
            update(IncomingEmail)
            .where(
                IncomingEmail.mailbox_id == mailbox.id,
                IncomingEmail.uid_validity != inbox.uid_validity,
                IncomingEmail.state == IncomingState.PENDING,
            )
            .values(state=IncomingState.IGNORED, reason="the mailbox has been numbered anew")
        )
    return True


async def _due(mailbox_id: UUID, uid_validity: int) -> list[tuple[UUID, int]]:
    async with transaction() as session:
        rows = await session.execute(
            select(IncomingEmail.id, IncomingEmail.uid)
            .where(
                IncomingEmail.mailbox_id == mailbox_id,
                IncomingEmail.uid_validity == uid_validity,
                IncomingEmail.state == IncomingState.PENDING,
                IncomingEmail.next_attempt_at <= datetime.now(UTC),
            )
            .order_by(IncomingEmail.uid)
            .limit(BATCH_SIZE)
        )
        return [(row.id, row.uid) for row in rows]


async def receive(mailbox_id: UUID) -> None:
    """Read what is new in a mailbox. Never delete anything there."""
    async with transaction() as session:
        mailbox = await session.get(Mailbox, mailbox_id)
    if mailbox is None or not mailbox.imap_host:
        return
    problem = None
    try:
        inbox = await asyncio.to_thread(
            Imap.open, imap_server(mailbox), await log_in(mailbox), mailbox.imap_folder
        )
        try:
            if await _note_new(mailbox, inbox):
                for row_id, uid in await _due(mailbox_id, inbox.uid_validity):
                    await _receive_message(inbox, row_id, uid)
        finally:
            await asyncio.to_thread(inbox.close)
    except MailServerError as error:
        forget_tokens()
        problem = str(error)
        log.warning("mailbox_not_read", mailbox_id=str(mailbox_id), reason=problem)
    async with transaction() as session:
        row = await session.get(Mailbox, mailbox_id)
        if row:
            row.receiving_checked_at, row.receiving_error = datetime.now(UTC), problem
