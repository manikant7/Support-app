"""OpenID Connect sign-in: authorization code flow with PKCE."""

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.modules.identity.models import Role, User

# Asymmetric only. Accepting HS256 would let anyone who knows a public key forge tokens.
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
CLOCK_SKEW_SECONDS = 60


class OidcError(Exception):
    """The provider's response is missing, invalid or does not belong to this sign-in."""


class NoAccountError(Exception):
    """The person was identified, but may not use this application."""


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10)


def redirect_uri() -> str:
    return f"{get_settings().public_url}/api/v1/auth/oidc/callback"


async def _get_json(
    client: httpx.AsyncClient, url: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    response = await client.get(url, headers=headers)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise OidcError(f"unexpected response from {url}")
    return body


async def _discover(client: httpx.AsyncClient) -> dict[str, Any]:
    issuer = get_settings().oidc_issuer
    metadata = await _get_json(client, issuer.rstrip("/") + "/.well-known/openid-configuration")
    if metadata.get("issuer") != issuer:
        raise OidcError(f"the provider calls itself {metadata.get('issuer')!r}, not {issuer!r}")
    return metadata


async def authorization_url(state: str, nonce: str, verifier: str) -> str:
    try:
        async with http_client() as client:
            endpoint = str((await _discover(client))["authorization_endpoint"])
    except (httpx.HTTPError, KeyError, ValueError) as error:
        raise OidcError(str(error)) from error
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = urlencode(
        {
            "response_type": "code",
            "client_id": get_settings().oidc_client_id,
            "redirect_uri": redirect_uri(),
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
    )
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"


async def _exchange_code(
    client: httpx.AsyncClient, metadata: dict[str, Any], code: str, verifier: str
) -> dict[str, Any]:
    client_id, client_secret = get_settings().oidc_client_id, get_settings().oidc_client_secret
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(),
        "code_verifier": verifier,
    }
    auth: httpx.BasicAuth | None = None
    # The default when the provider does not say, according to the specification.
    if "client_secret_basic" in metadata.get(
        "token_endpoint_auth_methods_supported", ["client_secret_basic"]
    ):
        auth = httpx.BasicAuth(quote(client_id, safe=""), quote(client_secret, safe=""))
    else:
        form |= {"client_id": client_id, "client_secret": client_secret}
    response = await client.post(
        metadata["token_endpoint"], data=form, auth=auth or httpx.USE_CLIENT_DEFAULT
    )
    response.raise_for_status()
    tokens: dict[str, Any] = response.json()
    return tokens


async def _verify_id_token(
    client: httpx.AsyncClient, metadata: dict[str, Any], id_token: str, nonce: str
) -> dict[str, Any]:
    client_id = get_settings().oidc_client_id
    keys = jwt.PyJWKSet.from_dict(await _get_json(client, metadata["jwks_uri"])).keys
    key_id = jwt.get_unverified_header(id_token).get("kid")
    candidates = [key for key in keys if key.key_id == key_id] if key_id else keys
    if len(candidates) != 1:
        raise OidcError("the ID token is signed with an unknown key")
    claims: dict[str, Any] = jwt.decode(
        id_token,
        candidates[0],
        algorithms=ALGORITHMS,
        audience=client_id,
        issuer=get_settings().oidc_issuer,
        leeway=CLOCK_SKEW_SECONDS,
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
    )
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise OidcError("the ID token belongs to another sign-in")
    if claims.get("azp", client_id) != client_id:
        raise OidcError("the ID token was issued to another application")
    return claims


async def fetch_claims(code: str, nonce: str, verifier: str) -> dict[str, Any]:
    """Exchange the code and return what the provider says about the person."""
    try:
        async with http_client() as client:
            metadata = await _discover(client)
            tokens = await _exchange_code(client, metadata, code, verifier)
            claims = await _verify_id_token(client, metadata, tokens["id_token"], nonce)
            if "email" not in claims and "userinfo_endpoint" in metadata:
                userinfo = await _get_json(
                    client,
                    metadata["userinfo_endpoint"],
                    {"Authorization": f"Bearer {tokens['access_token']}"},
                )
                if userinfo.get("sub") != claims["sub"]:
                    raise OidcError("the profile belongs to another person")
                claims = {**userinfo, **claims}
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as error:
        raise OidcError(str(error)) from error
    return claims


def _usable_email(claims: dict[str, Any]) -> str | None:
    email = claims.get("email")
    verified = claims.get("email_verified")
    if not isinstance(email, str) or "@" not in email or len(email) > 320:
        return None
    if verified in (True, "true"):
        return email.lower()
    # Microsoft Entra leaves the claim out. An explicit "not verified" is never accepted.
    return email.lower() if verified is None and get_settings().oidc_trust_email else None


async def find_or_create_user(session: AsyncSession, claims: dict[str, Any]) -> User:
    settings = get_settings()
    user = await session.scalar(
        select(User).where(
            User.oidc_issuer == settings.oidc_issuer, User.oidc_subject == claims["sub"]
        )
    )
    if user is None:
        email = _usable_email(claims)
        if email is None:
            raise NoAccountError("no verified email address")
        user = await session.scalar(select(User).where(User.email == email))
        if user is not None and user.is_system:
            raise NoAccountError("the address belongs to the application")
        if user is None:
            if settings.oidc_default_role == "none":
                raise NoAccountError("no account for this email address")
            name = str(claims.get("name") or email.split("@")[0]).replace("\x00", "")[:200]
            user = User(
                email=email,
                name=name,
                role=Role(settings.oidc_default_role),
                is_active=True,
                # An administrator decides which projects new staff can see.
                all_projects=False,
            )
            session.add(user)
        elif user.oidc_issuer == settings.oidc_issuer:
            # Email addresses get reassigned. Do not hand over the previous owner's account.
            raise NoAccountError("the account is linked to another identity")
        user.oidc_issuer = settings.oidc_issuer
        user.oidc_subject = claims["sub"]
        await session.flush()
    if not user.is_active:
        raise NoAccountError("the account is deactivated")
    return user
