"""Password links by email."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.core.jobs import enqueue
from supportapp.modules.email.models import Mailbox, OutgoingKind, PasswordRequest
from supportapp.modules.email.outbox import queue
from supportapp.modules.identity.auth import TooManyAttemptsError
from supportapp.modules.identity.models import User

WINDOW = timedelta(hours=1)
MAX_PER_EMAIL = 3
MAX_PER_IP = 50


async def is_available(session: AsyncSession) -> bool:
    return await session.scalar(select(Mailbox.id).limit(1)) is not None


async def request_link(session: AsyncSession, email: str, ip_address: str) -> None:
    """Does the same for every address, so that nobody learns who has an account. The rest happens
    in a job."""
    for column, value, limit in (
        (PasswordRequest.ip_address, ip_address, MAX_PER_IP),
        (PasswordRequest.email, email, MAX_PER_EMAIL),
    ):
        # One after the other, or many requests at once would all be below the limit.
        key = func.hashtextextended(f"password_request {column.key} {value}", 0)
        await session.execute(select(func.pg_advisory_xact_lock(key)))
        recent = await session.scalar(
            select(func.count())
            .select_from(PasswordRequest)
            .where(column == value, PasswordRequest.created_at > datetime.now(UTC) - WINDOW)
        )
        if (recent or 0) >= limit:
            raise TooManyAttemptsError
    session.add(PasswordRequest(email=email, ip_address=ip_address, created_at=datetime.now(UTC)))
    await enqueue(session, "email.forgot_password", email=email)


async def answer_request(email: str) -> None:
    async with transaction() as session:
        user = await session.scalar(select(User).where(User.email == email))
        if user is None:
            return
        # A password would be a way around single sign-on and its rules.
        if user.oidc_subject and not user.password_hash:
            return
        await queue(session, OutgoingKind.RESET, user)
