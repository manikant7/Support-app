from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, update

from conftest import World, new_client
from supportapp.cli import create_admin
from supportapp.core.db import transaction
from supportapp.modules.identity import auth
from supportapp.modules.identity.models import PasswordLink, UserSession

PASSWORD = "correct horse battery"  # noqa: S105


async def password_link(world: World, name: str) -> dict[str, str]:
    """The request body for choosing a password."""
    link = await world["admin"].post(f"/api/v1/users/{world.ids[name]}/password-link")
    return {"token": link.json()["url"].split("#")[1], "new_password": PASSWORD}


async def set_password(world: World, name: str) -> None:
    async with new_client() as anyone:
        body = await password_link(world, name)
        assert (await anyone.post("/api/v1/auth/password-link", json=body)).status_code == 204


async def login(client: AsyncClient, name: str, password: str = PASSWORD) -> Response:
    return await client.post(
        "/api/v1/auth/login", json={"email": f"{name}@example.com", "password": password}
    )


async def test_choosing_a_password_signing_in_and_out(world: World, client: AsyncClient) -> None:
    await set_password(world, "agent")

    response = await login(client, "AGENT")
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert (await client.get("/api/v1/auth/me")).json()["name"] == "agent"

    token = client.cookies["session"]
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    async with new_client() as thief:
        thief.cookies.set("session", token)
        assert (await thief.get("/api/v1/auth/me")).status_code == 401


async def test_failed_sign_ins_all_look_the_same(world: World, client: AsyncClient) -> None:
    await set_password(world, "agent")
    await set_password(world, "agent2")
    await world["admin"].patch(f"/api/v1/users/{world.ids['agent2']}", json={"is_active": False})

    responses = [
        await login(client, "agent", "wrong"),
        await login(client, "agent2"),  # deactivated
        await login(client, "manager"),  # has no password
        await login(client, "unknown"),
    ]

    assert {(r.status_code, r.text) for r in responses} == {(401, responses[0].text)}


async def test_guessing_is_blocked_even_with_the_right_password(
    world: World, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth, "MAX_FAILURES_PER_PAIR", 2)
    await set_password(world, "agent")
    await set_password(world, "manager")
    for _ in range(2):
        assert (await login(client, "agent", "wrong")).status_code == 401

    assert (await login(client, "agent")).status_code == 429
    assert (await login(client, "manager")).status_code == 200, "other accounts are not affected"

    monkeypatch.setattr(auth, "FAILED_LOGIN_WINDOW", timedelta(0))
    assert (await login(client, "agent")).status_code == 200


async def test_a_password_link_works_once_and_ends_sessions(world: World) -> None:
    body = await password_link(world, "agent")
    agent = world["agent"]

    assert (await agent.post("/api/v1/auth/password-link", json=body)).status_code == 204
    assert (await agent.post("/api/v1/auth/password-link", json=body)).status_code == 400
    assert (await agent.get("/api/v1/auth/me")).status_code == 401


async def test_an_expired_password_link_is_refused(world: World) -> None:
    body = await password_link(world, "agent")
    async with transaction() as session:
        await session.execute(update(PasswordLink).values(expires_at=datetime.now(UTC)))

    assert (await world["agent"].post("/api/v1/auth/password-link", json=body)).status_code == 400


async def test_changing_the_password_ends_other_sessions(world: World, client: AsyncClient) -> None:
    await set_password(world, "agent")
    await login(client, "agent")
    async with new_client() as other:
        await login(other, "agent")
        body = {"current_password": PASSWORD, "new_password": "another long password"}
        wrong = {**body, "current_password": "wrong"}

        assert (await client.post("/api/v1/auth/password", json=wrong)).status_code == 400
        assert (await client.post("/api/v1/auth/password", json=body)).status_code == 204
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        assert (await other.get("/api/v1/auth/me")).status_code == 401
        assert (await login(other, "agent", "another long password")).status_code == 200


@pytest.mark.parametrize(
    ("column", "limit"),
    [("last_used_at", auth.SESSION_IDLE), ("created_at", auth.SESSION_MAX_AGE)],
)
async def test_old_sessions_expire_and_are_deleted(
    world: World, column: str, limit: timedelta
) -> None:
    async with transaction() as session:
        old = datetime.now(UTC) - limit - timedelta(minutes=1)
        await session.execute(update(UserSession).values({column: old}))

    assert (await world["agent"].get("/api/v1/auth/me")).status_code == 401

    async with transaction() as session:
        await auth.delete_expired(session)
        assert (await session.scalars(select(UserSession))).all() == []


async def test_deactivating_a_user_signs_them_out(world: World) -> None:
    url = f"/api/v1/users/{world.ids['agent']}"
    assert (await world["admin"].patch(url, json={"is_active": False})).status_code == 200
    assert (await world["agent"].get("/api/v1/auth/me")).status_code == 401


async def test_administrators_cannot_lock_themselves_out(world: World) -> None:
    url = f"/api/v1/users/{world.ids['admin']}"
    assert (await world["admin"].patch(url, json={"role": "agent"})).status_code == 409
    assert (await world["admin"].patch(url, json={"is_active": False})).status_code == 409
    assert (await world["admin"].patch(url, json={"name": "New name"})).status_code == 200


@pytest.mark.parametrize("actor", ["agent", "manager"])
async def test_only_administrators_can_add_staff(world: World, actor: str) -> None:
    body = {"email": "new@example.com", "name": "New", "role": "admin"}
    assert (await world[actor].post("/api/v1/users", json=body)).status_code == 403
    assert (await world["admin"].post("/api/v1/users", json=body)).status_code == 201


async def test_duplicates_are_refused(world: World) -> None:
    admin = world["admin"]
    for path, body in [
        ("users", {"email": "Agent@Example.com", "name": "Again", "role": "customer"}),
        ("customer-orgs", {"name": "Acme"}),
        ("projects", {"key": "sup", "name": "Again"}),
    ]:
        assert (await admin.post(f"/api/v1/{path}", json=body)).status_code == 409


async def test_staff_do_not_belong_to_a_customer_organisation(world: World) -> None:
    admin = world["admin"]
    org_id = (await admin.get("/api/v1/customer-orgs")).json()[0]["id"]
    agent, customer = (f"/api/v1/users/{world.ids[name]}" for name in ("agent", "customer"))

    assert (await admin.patch(agent, json={"customer_org_id": org_id})).status_code == 422
    promoted = await admin.patch(customer, json={"role": "agent"})
    assert promoted.json()["customer_org"] is None


async def test_teams_contain_only_staff(world: World) -> None:
    manager = world["manager"]
    team = (await manager.post("/api/v1/teams", json={"name": "Core"})).json()
    url = f"/api/v1/teams/{team['id']}"

    body = {"member_ids": [world.ids["agent"], world.ids["customer"]]}
    assert (await manager.patch(url, json=body)).status_code == 422
    response = await manager.patch(url, json={"member_ids": [world.ids["agent"]]})
    assert [member["name"] for member in response.json()["members"]] == ["agent"]

    await world["admin"].patch(f"/api/v1/users/{world.ids['agent']}", json={"role": "customer"})
    assert (await manager.get("/api/v1/teams")).json()[0]["members"] == []


async def test_user_search_treats_wildcards_as_text(world: World) -> None:
    async def names(**params: str) -> list[str]:
        response = await world["agent"].get("/api/v1/users", params=params)
        return [user["name"] for user in response.json()]

    assert await names(q="AGENT") == ["agent", "agent2"]
    assert await names(q="%") == []
    assert await names(staff="false", q="out") == ["outsider"]


@pytest.mark.parametrize(
    ("headers", "blocked"),
    [
        ({"Sec-Fetch-Site": "cross-site", "Origin": "http://test"}, True),
        ({"Sec-Fetch-Site": "same-site"}, True),
        ({"Origin": "http://evil.example"}, True),
        ({"Origin": "null"}, True),
        ({"Sec-Fetch-Site": "same-origin"}, False),
        ({"Origin": "http://test"}, False),
        ({}, False),
    ],
)
async def test_cross_site_writes_are_blocked(
    world: World, headers: dict[str, str], blocked: bool
) -> None:
    response = await world["agent"].post(
        "/api/v1/customer-orgs", json={"name": "New"}, headers=headers
    )
    assert response.status_code == (403 if blocked else 201)


@pytest.mark.parametrize("email", ["Boss@example.com", "customer@example.com"])
async def test_the_command_creates_and_restores_administrators(
    world: World, client: AsyncClient, email: str
) -> None:
    message = await create_admin(email, "Boss")
    body = {"token": message.split("#")[1], "new_password": PASSWORD}
    await client.post("/api/v1/auth/password-link", json=body)

    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})

    assert response.json()["role"] == "admin"
    assert response.json()["customer_org"] is None
