"""Access tokens for mail servers that no longer accept passwords."""

import hashlib
import json
import time
from typing import Any

import httpx
import jwt

from supportapp.core.outbound import outbound_client
from supportapp.modules.email.connection import MailServerError
from supportapp.modules.email.models import Mailbox, SignIn

# https://learn.microsoft.com/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth
MICROSOFT_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
MICROSOFT_SCOPE = "https://outlook.office365.com/.default"
# https://developers.google.com/identity/protocols/oauth2/service-account
GOOGLE_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://mail.google.com/"
EXPIRY_MARGIN_SECONDS = 300

_cache: dict[str, tuple[str, float]] = {}
"""Token and expiry by a hash of everything it depends on."""


def _google_assertion(key: dict[str, str], username: str) -> str:
    now = int(time.time())
    claims = {
        "iss": key["client_email"],
        "sub": username,
        "scope": GOOGLE_SCOPE,
        "aud": GOOGLE_URL,
        "iat": now,
        "exp": now + 3600,
    }
    try:
        return jwt.encode(claims, key["private_key"], algorithm="RS256")
    except (jwt.PyJWTError, ValueError, TypeError) as error:
        raise MailServerError("the private key of the service account cannot be used") from error


def _request(mailbox: Mailbox, username: str, secret: str) -> tuple[str, dict[str, str]]:
    if mailbox.sign_in is SignIn.MICROSOFT:
        return MICROSOFT_URL.format(tenant=mailbox.tenant_id), {
            "grant_type": "client_credentials",
            "client_id": mailbox.client_id,
            "client_secret": secret,
            "scope": MICROSOFT_SCOPE,
        }
    # The address in the key is ignored: the secret must not go anywhere else.
    return GOOGLE_URL, {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": _google_assertion(json.loads(secret), username),
    }


async def access_token(mailbox: Mailbox, username: str, secret: str, *, fresh: bool = False) -> str:
    """`secret` is the decrypted one. `fresh` is for testing the settings."""
    parts = json.dumps([mailbox.sign_in, mailbox.tenant_id, mailbox.client_id, username, secret])
    key = hashlib.sha256(parts.encode()).hexdigest()
    token, expires_at = _cache.get(key, ("", 0.0))
    if token and not fresh and time.monotonic() < expires_at:
        return token

    url, form = _request(mailbox, username, secret)
    try:
        async with outbound_client() as client:
            response = await client.post(url, data=form)
    except httpx.HTTPError as error:
        raise MailServerError(
            f"no access token, because there is no connection to {httpx.URL(url).host}"
        ) from error
    try:
        body: dict[str, Any] = response.json()
        if response.status_code == httpx.codes.OK:
            token = str(body["access_token"])
            lifetime = float(body.get("expires_in", 0))
            if lifetime > EXPIRY_MARGIN_SECONDS:
                expires_at = time.monotonic() + lifetime - EXPIRY_MARGIN_SECONDS
                _cache[key] = (token, expires_at)
            return token
        # Says which permission or value is wrong. Neither provider repeats secrets.
        reason = str(body.get("error_description") or body.get("error"))[:500]
    except ValueError, KeyError, TypeError, AttributeError:
        reason = str(response.status_code)
    raise MailServerError(f"{httpx.URL(url).host} gave no access token: {reason}")


def forget_tokens() -> None:
    """After a refusal. Permissions are part of a token, so one from before they were given does not
    work."""
    _cache.clear()
