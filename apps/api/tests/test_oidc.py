"""Single sign-on against a small fake identity provider."""

import json
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient

from conftest import World
from supportapp.core.config import get_settings
from supportapp.modules.identity import oidc

ISSUER = "https://login.example.com/tenant"
LOGIN = "/api/v1/auth/oidc/login"
CALLBACK = "/api/v1/auth/oidc/callback"
FAILED = "/login?error=oidc_failed"
NO_ACCOUNT = "/login?error=oidc_no_account"


def _new_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


@dataclass
class Provider:
    signing_key: ec.EllipticCurvePrivateKey
    published_key: ec.EllipticCurvePrivateKey
    claims: dict[str, Any] = field(default_factory=dict)
    """Added to the valid claims, or replacing them."""
    userinfo: dict[str, Any] = field(default_factory=dict)
    nonce: str = ""
    token_request: dict[str, list[str]] = field(default_factory=dict)

    def handle(self, request: httpx.Request) -> httpx.Response:
        match request.url.path.removeprefix("/tenant"):
            case "/.well-known/openid-configuration":
                metadata = {
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/keys",
                    "userinfo_endpoint": f"{ISSUER}/userinfo",
                }
                return httpx.Response(200, json=metadata)
            case "/keys":
                public = jwt.algorithms.ECAlgorithm.to_jwk(self.published_key.public_key())
                return httpx.Response(200, json={"keys": [{**json.loads(public), "kid": "k1"}]})
            case "/token":
                self.token_request = parse_qs(request.content.decode())
                now = int(time.time())
                claims = {
                    "iss": ISSUER,
                    "aud": "support",
                    "sub": "person-1",
                    "nonce": self.nonce,
                    "iat": now,
                    "exp": now + 300,
                }
                token = jwt.encode(
                    claims | self.claims, self.signing_key, "ES256", headers={"kid": "k1"}
                )
                return httpx.Response(200, json={"id_token": token, "access_token": "at"})
            case "/userinfo":
                return httpx.Response(200, json=self.userinfo)
        return httpx.Response(404)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    key = _new_key()
    fake = Provider(key, key, {"email": "agent@example.com", "email_verified": True})
    monkeypatch.setattr(
        oidc, "http_client", lambda: AsyncClient(transport=httpx.MockTransport(fake.handle))
    )
    monkeypatch.setattr(get_settings(), "oidc_issuer", ISSUER)
    monkeypatch.setattr(get_settings(), "oidc_client_id", "support")
    monkeypatch.setattr(get_settings(), "oidc_client_secret", "secret")
    return fake


async def sign_in(client: AsyncClient, provider: Provider, return_to: str = "/agent") -> str:
    """Go through the whole flow and return the address it ends at."""
    start = await client.get(LOGIN, params={"return_to": return_to})
    request = parse_qs(urlsplit(start.headers["location"]).query)
    provider.nonce = request["nonce"][0]
    params = {"state": request["state"][0], "code": "abc"}
    response = await client.get(CALLBACK, params=params)
    assert response.status_code == 303
    location: str = response.headers["location"]
    return location


async def my_name(client: AsyncClient) -> str | None:
    response = await client.get("/api/v1/auth/me")
    return response.json()["name"] if response.status_code == 200 else None


async def test_links_to_an_existing_account_by_verified_email(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    assert await sign_in(client, provider, "/agent/tickets/SUP-1?x=1") == "/agent/tickets/SUP-1?x=1"
    assert await my_name(client) == "agent"
    assert provider.token_request["code_verifier"]

    # From now on the identity counts, even if the address changes.
    provider.claims["email"] = "renamed@example.com"
    await client.post("/api/v1/auth/logout")
    assert await sign_in(client, provider) == "/agent"
    assert await my_name(client) == "agent"


async def test_a_reassigned_email_does_not_open_the_old_account(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    await sign_in(client, provider)
    provider.claims["sub"] = "person-2"
    assert await sign_in(client, provider) == NO_ACCOUNT


@pytest.mark.parametrize(
    ("verified", "trust", "accepted"),
    [(None, False, False), (None, True, True), (False, True, False), (True, False, True)],
)
async def test_unverified_email(
    world: World,
    client: AsyncClient,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
    verified: bool | None,
    trust: bool,
    accepted: bool,
) -> None:
    monkeypatch.setattr(get_settings(), "oidc_trust_email", trust)
    del provider.claims["email_verified"]
    if verified is not None:
        provider.claims["email_verified"] = verified

    assert await sign_in(client, provider) == ("/agent" if accepted else NO_ACCOUNT)


async def test_unknown_people_are_only_added_when_configured(
    client: AsyncClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider.claims |= {"email": "new@example.com", "name": "New Person"}
    assert await sign_in(client, provider) == NO_ACCOUNT

    monkeypatch.setattr(get_settings(), "oidc_default_role", "customer")
    assert await sign_in(client, provider) == "/agent"
    me = (await client.get("/api/v1/auth/me")).json()
    assert (me["name"], me["role"]) == ("New Person", "customer")


async def test_new_staff_start_without_projects(
    world: World, client: AsyncClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "oidc_default_role", "agent")
    key = await world.ticket()
    provider.claims |= {"email": "new@example.com", "name": "New Person"}
    assert await sign_in(client, provider) == "/agent"
    me = (await client.get("/api/v1/auth/me")).json()
    assert (me["role"], me["all_projects"]) == ("agent", False)
    assert (await client.get("/api/v1/projects")).json() == []
    assert (await client.get(f"/api/v1/tickets/{key}")).status_code == 404

    # Existing staff keep what they have when they first use single sign-on.
    await client.post("/api/v1/auth/logout")
    provider.claims |= {"email": "agent2@example.com", "sub": "person-9"}
    await sign_in(client, provider)
    assert (await client.get("/api/v1/auth/me")).json()["all_projects"] is True


async def test_deactivated_users_are_refused(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    await world["admin"].patch(f"/api/v1/users/{world.ids['agent']}", json={"is_active": False})
    assert await sign_in(client, provider) == NO_ACCOUNT


async def test_the_email_can_come_from_the_profile(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    provider.userinfo = {"sub": "person-2", **provider.claims}
    provider.claims = {}
    assert await sign_in(client, provider) == FAILED, "a profile of someone else"

    provider.userinfo["sub"] = "person-1"
    assert await sign_in(client, provider) == "/agent"


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"exp": 1_000_000_000},
        {"nonce": "from another sign-in"},
        {"azp": "another-app"},
    ],
)
async def test_tokens_for_something_else_are_refused(
    world: World, client: AsyncClient, provider: Provider, claims: dict[str, Any]
) -> None:
    provider.claims |= claims
    assert await sign_in(client, provider) == FAILED
    assert await my_name(client) is None


async def test_forged_signatures_are_refused(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    provider.signing_key = _new_key()
    assert await sign_in(client, provider) == FAILED


async def test_the_answer_must_belong_to_this_browser(
    world: World, client: AsyncClient, provider: Provider
) -> None:
    start = await client.get(LOGIN)
    request = parse_qs(urlsplit(start.headers["location"]).query)
    provider.nonce = request["nonce"][0]
    params = {"state": request["state"][0], "code": "abc"}

    # Another browser never started a sign-in, so it has no cookie.
    other = await world["manager"].get(CALLBACK, params=params)
    assert other.headers["location"] == FAILED
    wrong_state = await client.get(CALLBACK, params={**params, "state": "x"})
    assert wrong_state.headers["location"] == FAILED


@pytest.mark.parametrize(
    "target", ["//evil.example", "/\\evil.example", "https://evil.example", "/a b", "/\n/evil"]
)
async def test_never_redirects_to_another_site(
    world: World, client: AsyncClient, provider: Provider, target: str
) -> None:
    assert await sign_in(client, provider, target) == "/"
