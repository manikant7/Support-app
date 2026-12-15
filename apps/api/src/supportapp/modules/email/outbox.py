"""How other modules send email."""

import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

import structlog
from sqlalchemy import select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.jobs import enqueue
from supportapp.modules.email.compose import build_message, new_message_id, one_line
from supportapp.modules.email.connection import MailServerError, RejectedError, send
from supportapp.modules.email.models import (
    IncomingEmail,
    Mailbox,
    OutgoingEmail,
    OutgoingKind,
    OutgoingState,
)
from supportapp.modules.email.oauth import forget_tokens
from supportapp.modules.email.service import choose_mailbox, log_in, smtp_server
from supportapp.modules.identity import auth
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.access import load_ticket
from supportapp.modules.tickets.mentions import plain_mentions
from supportapp.modules.tickets.models import Ticket

log = structlog.stdlib.get_logger(__name__)

MAX_ATTEMPTS = 12  # A little more than a day.
MAX_DELAY = timedelta(hours=6)
# Longer than sending can take.
PRESUMED_DEAD = timedelta(minutes=20)

PASSWORD_TEXTS = {
    OutgoingKind.RESET: (
        "Choose a new password",
        "Someone asked for a new password for this address. To choose one, open this link. It "
        "works once, for 3 days:",
        "If it was not you, ignore this email. Your password stays the same.",
    ),
    OutgoingKind.INVITATION: (
        "Your account",
        "An administrator has sent you this link to choose a password. It works once, for 3 days:",
        "If you did not expect this, ignore this email.",
    ),
}
ANSWER = "Reply to this email to answer."
ANSWER_BY_STAFF = "If you reply to this email, your answer is sent to the customer."
NOTE_BY_STAFF = "If you reply to this email, your answer is added as an internal note."
NO_ANSWER = "Please do not reply to this email. Nobody would read it."


def can_receive(user: User) -> bool:
    return user.is_active and not user.is_system and not user.email.endswith(".invalid")


async def queue_email(
    session: AsyncSession, recipient: User, subject: str, body: str, *, ticket: Ticket | None = None
) -> None:
    """Send an email once the transaction has committed. `body` is Markdown.

    An email about a ticket belongs to its thread, and comes from the address of its project. Does
    nothing if no mail server is set up, or the recipient cannot receive email.

    The key of the ticket is added to the subject, and what happens with an answer is added below
    the body. Does not check whether the recipient may see the ticket."""
    await queue(session, OutgoingKind.MESSAGE, recipient, subject, body, ticket=ticket)


async def queue(
    session: AsyncSession,
    kind: OutgoingKind,
    recipient: User,
    subject: str = "",
    body: str = "",
    *,
    ticket: Ticket | None = None,
    delay: timedelta = timedelta(0),
) -> bool:
    """Whether it will be sent. With a delay, it takes up to a minute longer."""
    if not can_receive(recipient):
        return False
    mailbox = await choose_mailbox(session, ticket.project_id if ticket else None)
    if mailbox is None:
        return False
    if ticket and f"[{ticket.key}]" not in subject:
        subject = f"[{ticket.key}] {subject}"
    now = datetime.now(UTC)
    message = OutgoingEmail(
        kind=kind,
        message_id=new_message_id(mailbox.address),
        mailbox_id=mailbox.id,
        recipient_id=recipient.id,
        ticket_id=ticket.id if ticket else None,
        subject=one_line(subject, 300),
        body=plain_mentions(body.replace("\x00", "")),
        state=OutgoingState.QUEUED,
        next_attempt_at=now + delay,
        created_at=now,
    )
    session.add(message)
    await session.flush()
    if not delay:
        # One after the other, because some servers allow only few connections.
        await enqueue(
            session, "email.send", lock=f"email.send:{mailbox.id}", message_id=str(message.id)
        )
    return True


async def _earlier_messages(session: AsyncSession, message: OutgoingEmail) -> list[str]:
    """The conversation with this recipient. Never what others were sent, because the Message-ID
    proves who received it."""
    if message.ticket_id is None:
        return []
    sent = select(OutgoingEmail.message_id, OutgoingEmail.sent_at.label("at")).where(
        OutgoingEmail.ticket_id == message.ticket_id,
        OutgoingEmail.recipient_id == message.recipient_id,
        OutgoingEmail.sent_at.is_not(None),
        OutgoingEmail.id != message.id,
    )
    received = select(IncomingEmail.message_id, IncomingEmail.created_at.label("at")).where(
        IncomingEmail.ticket_id == message.ticket_id,
        IncomingEmail.sender == message.recipient.email,
        IncomingEmail.message_id.startswith("<"),
    )
    both = union_all(sent, received).subquery()
    return [
        str(row) for row in await session.scalars(select(both.c.message_id).order_by(both.c.at))
    ]


async def _claim(message_id: UUID) -> tuple[OutgoingEmail, Mailbox, list[str]] | None:
    """Take a message for sending. If this worker dies, another one takes it later."""
    async with transaction() as session:
        now = datetime.now(UTC)
        message = await session.scalar(
            select(OutgoingEmail)
            .where(
                OutgoingEmail.id == message_id,
                OutgoingEmail.state.in_([OutgoingState.QUEUED, OutgoingState.SENDING]),
                OutgoingEmail.next_attempt_at <= now,
            )
            .options(joinedload(OutgoingEmail.recipient))
            .with_for_update(of=OutgoingEmail, skip_locked=True)
        )
        if message is None:
            return None
        mailbox = (
            await session.get(Mailbox, message.mailbox_id) if message.mailbox_id else None
        ) or await choose_mailbox(session, None)
        problem = None
        if mailbox is None:
            problem = "there is no mailbox any more"
        elif not can_receive(message.recipient):
            problem = "the recipient can no longer receive email"
        elif message.attempts >= MAX_ATTEMPTS:
            problem = message.error or "sending was interrupted too often"
        if problem or mailbox is None:
            message.state, message.error = OutgoingState.FAILED, problem
            return None
        message.state = OutgoingState.SENDING
        message.mailbox_id = mailbox.id
        message.attempts += 1
        message.next_attempt_at = now + PRESUMED_DEAD
        earlier = await _earlier_messages(session, message)
    return message, mailbox, earlier


async def _write(message: OutgoingEmail, mailbox: Mailbox) -> tuple[str, str]:
    """The subject and body."""
    if message.kind in PASSWORD_TEXTS:
        subject, introduction, ending = PASSWORD_TEXTS[message.kind]
        async with transaction() as session:
            url, _ = await auth.create_password_link(session, message.recipient)
        host = urlsplit(get_settings().public_url).hostname
        return f"{subject} ({host})", f"{introduction}\n\n<{url}>\n\n{ending}"
    if message.ticket_id is None:
        return message.subject, message.body
    async with transaction() as session:
        ticket = await load_ticket(session, message.ticket_id)
    if not mailbox.imap_host:
        hint = NO_ANSWER
    elif not message.recipient.role.is_staff or (
        ticket and ticket.requester_id == message.recipient_id
    ):
        hint = ANSWER
    else:
        hint = ANSWER_BY_STAFF if mailbox.staff_can_reply else NOTE_BY_STAFF
    return message.subject, f"{message.body}\n\n---\n\n{hint}"


def _delay(attempts: int) -> timedelta:
    return min(timedelta(minutes=2 ** (attempts - 1)), MAX_DELAY)


async def send_queued(message_id: UUID) -> None:
    claimed = await _claim(message_id)
    if claimed is None:
        return
    message, mailbox, earlier = claimed
    error: str | None = None
    server_error: str | None = None
    permanent = False
    try:
        login = await log_in(mailbox)
        subject, body = await _write(message, mailbox)
        content = build_message(
            mailbox,
            recipient=message.recipient.email,
            recipient_name=message.recipient.name,
            kind=message.kind,
            message_id=message.message_id,
            subject=subject,
            body=body,
            earlier=earlier,
        )
        await asyncio.to_thread(
            send, smtp_server(mailbox), login, content, mailbox.address, message.recipient.email
        )
    except MailServerError as failure:
        forget_tokens()
        # Not the fault of the message, so it waits for an administrator to repair the settings.
        error = server_error = str(failure)
    except RejectedError as failure:
        error, permanent = str(failure), failure.permanent
    except Exception:  # Anything else must not stop it from being tried again, or given up.
        log.exception("email_not_sent", id=str(message_id))
        error = "an unexpected error, see the log of the worker"

    now = datetime.now(UTC)
    async with transaction() as session:
        used = await session.get(Mailbox, mailbox.id)
        if used:
            used.sending_checked_at, used.sending_error = now, server_error
        row = await session.get_one(OutgoingEmail, message_id, with_for_update=True)
        if row.state is not OutgoingState.SENDING:
            return
        row.error = error
        if error is None:
            row.state, row.sent_at, row.body = OutgoingState.SENT, now, ""
        elif permanent or row.attempts >= MAX_ATTEMPTS:
            row.state = OutgoingState.FAILED
        else:
            row.state = OutgoingState.QUEUED
            row.next_attempt_at = now + _delay(row.attempts)
    if error:
        log.warning("email_not_sent", id=str(message_id), reason=error, permanent=permanent)


async def due_messages(limit: int) -> list[tuple[UUID, UUID | None]]:
    """Messages that wait for another attempt, or whose worker died, with their mailboxes."""
    async with transaction() as session:
        rows = await session.execute(
            select(OutgoingEmail.id, OutgoingEmail.mailbox_id)
            .where(
                OutgoingEmail.state.in_([OutgoingState.QUEUED, OutgoingState.SENDING]),
                OutgoingEmail.next_attempt_at <= datetime.now(UTC) - timedelta(seconds=30),
            )
            .order_by(OutgoingEmail.next_attempt_at)
            .limit(limit)
        )
        return [(row.id, row.mailbox_id) for row in rows]
