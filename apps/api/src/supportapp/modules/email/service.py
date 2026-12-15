"""Mailboxes: their settings, their use and their problems."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import false, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.db import conflict_if_duplicate
from supportapp.core.jobs import enqueue
from supportapp.core.secrets import SecretUnreadableError, decrypt, encrypt
from supportapp.modules.email import oauth
from supportapp.modules.email.connection import (
    Login,
    MailServerError,
    Server,
    check_imap,
    check_smtp,
)
from supportapp.modules.email.models import (
    IncomingEmail,
    IncomingState,
    Mailbox,
    OutgoingEmail,
    OutgoingState,
    SignIn,
)
from supportapp.modules.email.schemas import EmailProblem, MailboxIn, MailboxOut, MailDirection
from supportapp.modules.identity.models import User
from supportapp.modules.projects.service import get_project

CHECK_TIMEOUT_SECONDS = 10
MAX_PROBLEMS = 50
# An administrator's clock and the mail server's may differ.
CLOCK_SKEW = timedelta(minutes=5)
UNFINISHED = [IncomingState.PENDING, IncomingState.REFUSED, IncomingState.FAILED]


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


# Settings


def show_mailbox(mailbox: Mailbox) -> MailboxOut:
    fields = {name: getattr(mailbox, name) for name in MailboxOut.model_fields.keys()
              - {"project", "has_secret"}}  # fmt: skip
    return MailboxOut(
        **fields,
        project=mailbox.project.key if mailbox.project else None,
        has_secret=mailbox.secret is not None,
    )


async def list_mailboxes(session: AsyncSession) -> list[Mailbox]:
    return list(
        await session.scalars(
            select(Mailbox).order_by(Mailbox.address).options(joinedload(Mailbox.project))
        )
    )


async def get_mailbox(session: AsyncSession, mailbox_id: UUID, *, lock: bool = False) -> Mailbox:
    statement = select(Mailbox).where(Mailbox.id == mailbox_id).options(joinedload(Mailbox.project))
    if lock:
        statement = statement.with_for_update(of=Mailbox)
    mailbox = await session.scalar(statement)
    if mailbox is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such mailbox")
    return mailbox


def _destination(source: Mailbox | MailboxIn) -> tuple[object, ...]:
    """Everything that decides where the secret is sent."""
    return (
        source.smtp_host, source.smtp_port, source.smtp_tls,
        source.imap_host, source.imap_port, source.imap_tls,
        source.sign_in, source.tenant_id, source.client_id,
    )  # fmt: skip


def _check_secret(data: MailboxIn, secret: str) -> None:
    if len(secret) > 20_000 or (
        data.sign_in is not SignIn.GOOGLE and not secret.strip().isprintable()
    ):
        raise _unprocessable("this is not a password or client secret")
    if data.sign_in is SignIn.GOOGLE:
        try:
            key = json.loads(secret)
            complete = all(isinstance(key[name], str) for name in ("client_email", "private_key"))
        except ValueError, KeyError, TypeError:
            complete = False
        if not complete:
            raise _unprocessable("this is not the JSON key of a service account")


def _check(data: MailboxIn) -> None:
    if data.imap_host and not data.project:
        raise _unprocessable("receiving needs a project for new tickets")
    if data.imap_host and data.sign_in is SignIn.NONE:
        raise _unprocessable("receiving needs a way to sign in")
    if data.sign_in is SignIn.MICROSOFT and not (data.tenant_id and data.client_id):
        raise _unprocessable("Microsoft 365 needs a tenant and a client")


async def save_mailbox(
    session: AsyncSession, user: User, mailbox_id: UUID | None, data: MailboxIn
) -> Mailbox:
    """Adds a mailbox if there is no ID."""
    _check(data)
    # One at a time, or two could both become the default.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext("mailbox default"))))
    mailbox = await get_mailbox(session, mailbox_id, lock=True) if mailbox_id else None
    now = datetime.now(UTC)
    secret = data.secret.get_secret_value() if data.secret else ""
    stored = mailbox.secret if mailbox else None
    if data.sign_in is SignIn.NONE:
        stored = None
    elif secret:
        _check_secret(data, secret)
        stored = encrypt(secret)
    elif mailbox is None or stored is None or _destination(mailbox) != _destination(data):
        # Otherwise it could be sent to another server, by someone who does not know it.
        raise _unprocessable("enter the password or key")

    source = (data.imap_host, data.imap_port, data.imap_folder, data.username)
    if mailbox is None:
        mailbox = Mailbox(created_at=now, receive_since=now - CLOCK_SKEW, last_uid=0)
    elif source != (
        mailbox.imap_host, mailbox.imap_port, mailbox.imap_folder, mailbox.username
    ):  # fmt: skip
        # Another folder has other numbers, and what is in it already is not meant for us.
        mailbox.receive_since = now - CLOCK_SKEW
        mailbox.uid_validity, mailbox.last_uid = None, 0
        mailbox.receiving_checked_at = mailbox.receiving_error = None

    for field in MailboxIn.model_fields.keys() - {"project", "secret", "is_default"}:
        setattr(mailbox, field, getattr(data, field))
    mailbox.secret = stored
    mailbox.project = await get_project(session, user, data.project) if data.project else None

    if data.is_default:
        await session.execute(
            update(Mailbox)
            .where(Mailbox.is_default, Mailbox.id.is_distinct_from(mailbox_id))
            .values(is_default=False)
        )
    other = await session.scalar(
        select(Mailbox.id).where(Mailbox.is_default, Mailbox.id.is_distinct_from(mailbox_id))
    )
    mailbox.is_default = other is None
    async with conflict_if_duplicate(session, "another mailbox has this address"):
        session.add(mailbox)
    return mailbox


async def delete_mailbox(session: AsyncSession, mailbox: Mailbox) -> None:
    """What has not been sent yet is sent from another one."""
    await session.delete(mailbox)
    await session.flush()


async def choose_mailbox(session: AsyncSession, project_id: UUID | None) -> Mailbox | None:
    """The best one for sending."""
    statement = select(Mailbox)
    if project_id:
        statement = statement.order_by(
            func.coalesce(Mailbox.project_id == project_id, false()).desc()
        )
    return await session.scalar(
        statement.order_by(Mailbox.is_default.desc(), Mailbox.created_at, Mailbox.id).limit(1)
    )


# Use


async def log_in(mailbox: Mailbox, *, fresh: bool = False) -> Login:
    """Raises MailServerError."""
    username = mailbox.username or mailbox.address
    if mailbox.sign_in is SignIn.NONE or mailbox.secret is None:
        return Login(username)
    try:
        secret = decrypt(mailbox.secret)
    except SecretUnreadableError as error:
        raise MailServerError(f"{error}. Enter the password or key again") from error
    if mailbox.sign_in is SignIn.PASSWORD:
        return Login(username, password=secret)
    token = await oauth.access_token(mailbox, username, secret, fresh=fresh)
    return Login(username, token=token)


def smtp_server(mailbox: Mailbox) -> Server:
    return Server(mailbox.smtp_host, mailbox.smtp_port, mailbox.smtp_tls)


def imap_server(mailbox: Mailbox) -> Server:
    return Server(mailbox.imap_host, mailbox.imap_port, mailbox.imap_tls)


async def _outcome(mailbox: Mailbox, check: Callable[[Login], None]) -> str | None:
    """What went wrong, if anything."""
    try:
        await asyncio.to_thread(check, await log_in(mailbox, fresh=True))
    except MailServerError as error:
        return str(error)
    return None


async def check_mailbox(mailbox: Mailbox) -> None:
    """Try both servers, and note the results."""
    mailbox.sending_error = await _outcome(
        mailbox,
        lambda login: check_smtp(
            smtp_server(mailbox), login, mailbox.address, CHECK_TIMEOUT_SECONDS
        ),
    )
    mailbox.sending_checked_at = datetime.now(UTC)
    if mailbox.imap_host:
        mailbox.receiving_error = await _outcome(
            mailbox,
            lambda login: check_imap(
                imap_server(mailbox), login, mailbox.imap_folder, CHECK_TIMEOUT_SECONDS
            ),
        )
        mailbox.receiving_checked_at = datetime.now(UTC)


# Problems


async def list_problems(session: AsyncSession) -> list[EmailProblem]:
    """The latest messages that were not sent or received, newest first."""
    addresses = {mailbox.id: mailbox.address for mailbox in await list_mailboxes(session)}
    outgoing = await session.scalars(
        select(OutgoingEmail)
        .where(
            OutgoingEmail.error.is_not(None),
            OutgoingEmail.state.in_([OutgoingState.QUEUED, OutgoingState.FAILED]),
        )
        .order_by(OutgoingEmail.id.desc())
        .limit(MAX_PROBLEMS)
        .options(joinedload(OutgoingEmail.recipient).lazyload(User.customer_org))
    )
    incoming = await session.scalars(
        select(IncomingEmail)
        .where(
            IncomingEmail.reason.is_not(None),
            IncomingEmail.state.in_(UNFINISHED),
        )
        .order_by(IncomingEmail.id.desc())
        .limit(MAX_PROBLEMS)
    )
    problems = [
        EmailProblem(
            id=row.id,
            direction="outgoing",
            mailbox=addresses.get(row.mailbox_id) if row.mailbox_id else None,
            other=row.recipient.email,
            subject=row.subject,
            reason=row.error or "",
            created_at=row.created_at,
            next_attempt_at=row.next_attempt_at if row.state is OutgoingState.QUEUED else None,
        )
        for row in outgoing
    ] + [
        EmailProblem(
            id=row.id,
            direction="incoming",
            mailbox=addresses.get(row.mailbox_id),
            other=row.sender,
            subject=row.subject,
            reason=row.reason or "",
            created_at=row.created_at,
            next_attempt_at=row.next_attempt_at if row.state is IncomingState.PENDING else None,
        )
        for row in incoming
    ]
    return sorted(problems, key=lambda problem: problem.created_at, reverse=True)


async def retry(session: AsyncSession, direction: MailDirection, message_id: UUID) -> None:
    """Try again now, and as often as with a new message."""
    values = {"attempts": 0, "next_attempt_at": datetime.now(UTC)}
    if direction == "outgoing":
        changed = await session.scalar(
            update(OutgoingEmail)
            .where(
                OutgoingEmail.id == message_id,
                OutgoingEmail.state.in_([OutgoingState.QUEUED, OutgoingState.FAILED]),
            )
            .values(state=OutgoingState.QUEUED, **values)
            .returning(OutgoingEmail.id)
        )
        if changed:
            await enqueue(session, "email.send", message_id=str(message_id))
    else:
        changed = await session.scalar(
            update(IncomingEmail)
            .where(IncomingEmail.id == message_id, IncomingEmail.state.in_(UNFINISHED))
            .values(state=IncomingState.PENDING, **values)
            .returning(IncomingEmail.mailbox_id)
        )
        if changed:
            await enqueue(
                session,
                "email.receive",
                lock=f"email.receive:{changed}",
                mailbox_id=str(changed),
            )
    if changed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such message")
