"""Passwords, sessions and password links."""

import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.modules.identity.models import FailedLogin, PasswordLink, User, UserSession

SESSION_IDLE = timedelta(days=7)
SESSION_MAX_AGE = timedelta(days=30)
SESSION_TOUCH_INTERVAL = timedelta(minutes=10)
PASSWORD_LINK_LIFETIME = timedelta(days=3)

FAILED_LOGIN_WINDOW = timedelta(minutes=15)
# The low limit applies to one email from one address, so that an attacker elsewhere cannot
# easily lock the owner out. The others catch attacks spread over accounts or addresses.
MAX_FAILURES_PER_PAIR = 10
MAX_FAILURES_PER_IP = 100
MAX_FAILURES_PER_EMAIL = 100

_hasher = PasswordHasher()
# Checked when there is no such user, so that response times do not reveal who has an account.
_UNUSABLE_HASH = _hasher.hash(secrets.token_urlsafe())


class TooManyAttemptsError(Exception):
    pass


def _hash_token(token: str) -> bytes:
    # A fast hash is enough: tokens are random, so they cannot be guessed like passwords.
    return hashlib.sha256(token.encode()).digest()


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(user: User | None, password: str) -> bool:
    expected = (user and user.password_hash) or _UNUSABLE_HASH

    def verify() -> bool:
        try:
            return _hasher.verify(expected, password)
        except VerificationError:
            return False

    return await asyncio.to_thread(verify)


async def check_login_allowed(session: AsyncSession, email: str, ip_address: str) -> None:
    same_email = FailedLogin.email == email
    same_ip = FailedLogin.ip_address == ip_address
    by_pair, by_email, by_ip = (
        await session.execute(
            select(
                func.count().filter(and_(same_email, same_ip)),
                func.count().filter(same_email),
                func.count().filter(same_ip),
            )
            .select_from(FailedLogin)
            .where(
                or_(same_email, same_ip),
                FailedLogin.created_at > datetime.now(UTC) - FAILED_LOGIN_WINDOW,
            )
        )
    ).one()
    if (
        by_pair >= MAX_FAILURES_PER_PAIR
        or by_email >= MAX_FAILURES_PER_EMAIL
        or by_ip >= MAX_FAILURES_PER_IP
    ):
        raise TooManyAttemptsError


def record_failed_login(session: AsyncSession, email: str, ip_address: str) -> None:
    session.add(FailedLogin(email=email, ip_address=ip_address, created_at=datetime.now(UTC)))


def start_session(session: AsyncSession, user_id: UUID) -> str:
    """Sign the user in and return the token for the browser."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add(
        UserSession(
            token_hash=_hash_token(token), user_id=user_id, created_at=now, last_used_at=now
        )
    )
    return token


async def get_session_user(session: AsyncSession, token: str) -> User | None:
    now = datetime.now(UTC)
    user_session = await session.get(UserSession, _hash_token(token))
    if (
        user_session is None
        or user_session.created_at < now - SESSION_MAX_AGE
        or user_session.last_used_at < now - SESSION_IDLE
        or not user_session.user.is_active
    ):
        return None
    if user_session.last_used_at < now - SESSION_TOUCH_INTERVAL:
        user_session.last_used_at = now
    return user_session.user


async def end_session(session: AsyncSession, token: str) -> None:
    await session.execute(delete(UserSession).where(UserSession.token_hash == _hash_token(token)))


async def end_all_sessions(
    session: AsyncSession, user_id: UUID, *, except_token: str | None = None
) -> None:
    statement = delete(UserSession).where(UserSession.user_id == user_id)
    if except_token is not None:
        statement = statement.where(UserSession.token_hash != _hash_token(except_token))
    await session.execute(statement)


async def create_password_link(session: AsyncSession, user: User) -> tuple[str, datetime]:
    """Replace any earlier link. Returns the new link's address and when it expires."""
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + PASSWORD_LINK_LIFETIME
    values = {"token_hash": _hash_token(token), "expires_at": expires_at}
    await session.execute(
        insert(PasswordLink)
        .values(user_id=user.id, **values)
        .on_conflict_do_update(index_elements=[PasswordLink.user_id], set_=values)
    )
    # After the #, so that the token is never sent to a server or written to its logs.
    return f"{get_settings().public_url}/set-password#{token}", expires_at


async def use_password_link(session: AsyncSession, token: str, new_password: str) -> bool:
    # Deleting and reading in one statement means that a link works only once.
    user_id = await session.scalar(
        delete(PasswordLink)
        .where(
            PasswordLink.token_hash == _hash_token(token),
            PasswordLink.expires_at > datetime.now(UTC),
        )
        .returning(PasswordLink.user_id)
    )
    user = await session.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        return False
    user.password_hash = await hash_password(new_password)
    await end_all_sessions(session, user.id)
    return True


async def delete_expired(session: AsyncSession) -> None:
    now = datetime.now(UTC)
    await session.execute(
        delete(UserSession).where(
            or_(
                UserSession.created_at < now - SESSION_MAX_AGE,
                UserSession.last_used_at < now - SESSION_IDLE,
            )
        )
    )
    await session.execute(delete(PasswordLink).where(PasswordLink.expires_at < now))
    await session.execute(
        delete(FailedLogin).where(FailedLogin.created_at < now - FAILED_LOGIN_WINDOW)
    )
