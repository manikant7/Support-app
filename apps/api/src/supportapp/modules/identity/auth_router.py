import re
import secrets

import structlog
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from supportapp.core.config import get_settings
from supportapp.core.db import SessionDep, transaction
from supportapp.modules.identity import auth, oidc
from supportapp.modules.identity.access import (
    CurrentUser,
    session_cookie_name,
    set_session_cookie,
)
from supportapp.modules.identity.models import User
from supportapp.modules.identity.schemas import (
    LoginIn,
    PasswordChange,
    PasswordFromLink,
    SignInOptions,
    UserOut,
)

log = structlog.stdlib.get_logger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

OIDC_COOKIE_MAX_AGE = 600
# A path on this site. "//host" and "/\host" would lead to another one. No spaces or
# semicolons, because the path is kept in a cookie.
LOCAL_PATH = re.compile(r"/(?![/\\])[\x21-\x3a\x3c-\x5b\x5d-\x7e]*")


@router.get("/options")
async def get_sign_in_options() -> SignInOptions:
    settings = get_settings()
    return SignInOptions(oidc_name=settings.oidc_name if settings.oidc_issuer else None)


@router.get("/me")
async def get_me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response) -> UserOut:
    ip_address = request.client.host if request.client else "unknown"
    # Separate transactions: a failed attempt must be recorded even though the request fails,
    # and the slow password check should not hold a database connection.
    async with transaction() as session:
        try:
            await auth.check_login_allowed(session, body.email, ip_address)
        except auth.TooManyAttemptsError as error:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many attempts, try again later",
                headers={"Retry-After": str(int(auth.FAILED_LOGIN_WINDOW.total_seconds()))},
            ) from error
        user = await session.scalar(select(User).where(User.email == body.email))

    password_ok = await auth.verify_password(user, body.password)
    async with transaction() as session:
        if user is not None and user.is_active and password_ok:
            set_session_cookie(response, auth.start_session(session, user.id))
            return UserOut.model_validate(user)
        auth.record_failed_login(session, body.email, ip_address)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong email or password")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    if token := request.cookies.get(session_cookie_name()):
        await auth.end_session(session, token)
    response.delete_cookie(session_cookie_name(), secure=get_settings().secure_cookies)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChange, request: Request, user: CurrentUser, session: SessionDep
) -> None:
    if not await auth.verify_password(user, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "wrong current password")
    user.password_hash = await auth.hash_password(body.new_password)
    await auth.end_all_sessions(
        session, user.id, except_token=request.cookies[session_cookie_name()]
    )


@router.post("/password-link", status_code=status.HTTP_204_NO_CONTENT)
async def set_password_from_link(body: PasswordFromLink, session: SessionDep) -> None:
    if not await auth.use_password_link(session, body.token, body.new_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "this link is invalid or has expired")


def _oidc_cookie_name() -> str:
    return "__Host-oidc" if get_settings().secure_cookies else "oidc"


def _finish(path: str) -> RedirectResponse:
    response = RedirectResponse(path, status.HTTP_303_SEE_OTHER)
    response.delete_cookie(_oidc_cookie_name(), secure=get_settings().secure_cookies)
    return response


@router.get("/oidc/login", status_code=status.HTTP_303_SEE_OTHER)
async def start_oidc_login(return_to: str = "/") -> RedirectResponse:
    if not get_settings().oidc_issuer:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "single sign-on is not configured")
    if not LOCAL_PATH.fullmatch(return_to):
        return_to = "/"
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    try:
        url = await oidc.authorization_url(state, nonce, verifier)
    except oidc.OidcError as error:
        log.warning("oidc_login_failed", reason=str(error))
        return _finish("/login?error=oidc_failed")
    response = RedirectResponse(url, status.HTTP_303_SEE_OTHER)
    # The cookie ties the provider's answer to the browser that asked for it.
    response.set_cookie(
        _oidc_cookie_name(),
        " ".join((state, nonce, verifier, return_to)),
        max_age=OIDC_COOKIE_MAX_AGE,
        httponly=True,
        secure=get_settings().secure_cookies,
        samesite="lax",
    )
    return response


@router.get("/oidc/callback", status_code=status.HTTP_303_SEE_OTHER)
async def finish_oidc_login(
    request: Request, state: str = "", code: str = "", error: str = ""
) -> RedirectResponse:
    parts = request.cookies.get(_oidc_cookie_name(), "").split(" ")
    if not get_settings().oidc_issuer or len(parts) != 4:
        return _finish("/login?error=oidc_failed")
    expected_state, nonce, verifier, return_to = parts
    if not secrets.compare_digest(state.encode(), expected_state.encode()) or not code:
        log.warning("oidc_login_failed", reason=error or "state mismatch")
        return _finish("/login?error=oidc_failed")
    try:
        claims = await oidc.fetch_claims(code, nonce, verifier)
        async with transaction() as session:
            user = await oidc.find_or_create_user(session, claims)
            token = auth.start_session(session, user.id)
    except oidc.OidcError as failure:
        log.warning("oidc_login_failed", reason=str(failure))
        return _finish("/login?error=oidc_failed")
    except oidc.NoAccountError as refusal:
        log.info("oidc_login_refused", reason=str(refusal))
        return _finish("/login?error=oidc_no_account")
    # Checked again, because cookies can be edited.
    response = _finish(return_to if LOCAL_PATH.fullmatch(return_to) else "/")
    set_session_cookie(response, token)
    return response
