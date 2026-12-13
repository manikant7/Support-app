from contextlib import suppress
from datetime import UTC, datetime, timedelta
from uuid import UUID

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import delete, select

from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.email import inbox, outbox, passwords
from supportapp.modules.email.models import (
    IncomingEmail,
    IncomingState,
    Mailbox,
    OutgoingEmail,
    OutgoingState,
    PasswordRequest,
)

SEND_BATCH = 200
KEEP_WITHOUT_TICKET = timedelta(days=90)


@job_app.task(name="email.send")
async def send(message_id: str) -> None:
    await outbox.send_queued(UUID(message_id))


@job_app.periodic(cron="* * * * *")
@job_app.task(name="email.send_due")
async def send_due(timestamp: int) -> None:
    """Everything that was not sent at once, for whatever reason."""
    for message_id, mailbox_id in await outbox.due_messages(SEND_BATCH):
        with suppress(AlreadyEnqueued):
            await send.configure(
                lock=f"email.send:{mailbox_id}", queueing_lock=f"email.send:{message_id}"
            ).defer_async(message_id=str(message_id))


@job_app.task(name="email.receive")
async def receive(mailbox_id: str) -> None:
    await inbox.receive(UUID(mailbox_id))


@job_app.periodic(cron="* * * * *")
@job_app.task(name="email.receive_all")
async def receive_all(timestamp: int) -> None:
    async with transaction() as session:
        mailbox_ids = list(await session.scalars(select(Mailbox.id).where(Mailbox.imap_host != "")))
    for mailbox_id in mailbox_ids:
        # One job at a time for each mailbox, and at most one more that waits.
        name = f"email.receive:{mailbox_id}"
        with suppress(AlreadyEnqueued):
            await receive.configure(lock=name, queueing_lock=name).defer_async(
                mailbox_id=str(mailbox_id)
            )


@job_app.task(name="email.forgot_password")
async def forgot_password(email: str) -> None:
    await passwords.answer_request(email)


@job_app.periodic(cron="37 * * * *")
@job_app.task(name="email.delete_old")
async def delete_old(timestamp: int) -> None:
    """Keeps what is needed to recognise answers to tickets."""
    now = datetime.now(UTC)
    async with transaction() as session:
        await session.execute(
            delete(PasswordRequest).where(PasswordRequest.created_at < now - passwords.WINDOW)
        )
        await session.execute(
            delete(OutgoingEmail).where(
                OutgoingEmail.ticket_id.is_(None),
                OutgoingEmail.state.in_([OutgoingState.SENT, OutgoingState.FAILED]),
                OutgoingEmail.created_at < now - KEEP_WITHOUT_TICKET,
            )
        )
        await session.execute(
            delete(IncomingEmail).where(
                IncomingEmail.ticket_id.is_(None),
                IncomingEmail.state != IncomingState.PENDING,
                IncomingEmail.created_at < now - KEEP_WITHOUT_TICKET,
            )
        )
