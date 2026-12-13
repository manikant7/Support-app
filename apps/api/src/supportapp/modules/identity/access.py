"""Who is making a request, and which roles may make it."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status

from supportapp.core.config import get_settings
from supportapp.core.db import SessionDep
from supportapp.modules.identity import auth
from supportapp.modules.identity.models import Role, User


def session_cookie_name() -> str:
    # Browsers only accept the __Host- prefix on secure cookies set by this exact host.
    return "__Host-session" if get_settings().secure_cookies else "session"


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        session_cookie_name(),
        token,
        max_age=int(auth.SESSION_MAX_AGE.total_seconds()),
        httponly=True,
        secure=get_settings().secure_cookies,
        samesite="lax",
    )


async def _current_user(request: Request, session: SessionDep) -> User:
    token = request.cookies.get(session_cookie_name())
    user = await auth.get_session_user(session, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")
    return user


# "function" matches SessionDep, so that checks and endpoint share one transaction.
CurrentUser = Annotated[User, Depends(_current_user, scope="function")]


def _require(*roles: Role) -> Callable[[User], Awaitable[User]]:
    async def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "not allowed for your role")
        return user

    return check


Staff = Annotated[User, Depends(_require(Role.AGENT, Role.MANAGER, Role.ADMIN), scope="function")]
Manager = Annotated[User, Depends(_require(Role.MANAGER, Role.ADMIN), scope="function")]
Admin = Annotated[User, Depends(_require(Role.ADMIN), scope="function")]
