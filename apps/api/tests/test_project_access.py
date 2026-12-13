"""Staff who are limited to some projects. `ops` and `ops_manager` only work in OPS."""

from typing import Any

import pytest

from conftest import World
from supportapp.core.db import transaction
from supportapp.modules.identity.models import Role, User
from supportapp.modules.projects.access import visible_project_keys
from supportapp.modules.tickets.router import _concerns

TICKETS = "/api/v1/tickets"


async def test_limited_staff_see_only_their_projects(world: World) -> None:
    hidden = await world.ticket()
    shown = await world.ticket("agent", project="OPS")
    upload = await world["agent"].post(
        f"{TICKETS}/{hidden}/attachments",
        files={"file": ("a.txt", b"hi")},
        data={"visibility": "public"},
    )
    ops = world["ops"]

    for params in ({}, {"q": hidden}, {"q": "broken"}):
        items = (await ops.get(TICKETS, params=params)).json()["items"]
        assert hidden not in [item["key"] for item in items]
    assert [item["key"] for item in (await ops.get(TICKETS)).json()["items"]] == [shown]
    assert [project["key"] for project in (await ops.get("/api/v1/projects")).json()] == ["OPS"]
    for path in [
        f"{TICKETS}/{hidden}",
        f"{TICKETS}/{hidden}/comments",
        f"{TICKETS}/{hidden}/attachments",
        f"{TICKETS}/{hidden}/history",
        f"{TICKETS}?project=SUP",
        f"/api/v1/attachments/{upload.json()['id']}/content",
        "/api/v1/projects/SUP/config",
        "/api/v1/projects/SUP/customer-fields",
    ]:
        assert (await ops.get(path)).status_code == 404, path


async def test_limited_staff_cannot_change_other_projects(world: World) -> None:
    key = await world.ticket()
    ops, manager = world["ops"], world["ops_manager"]
    note = {"body": "x", "visibility": "internal"}

    assert (await ops.post(TICKETS, json={"project": "SUP", "title": "x"})).status_code == 404
    assert (await ops.patch(f"{TICKETS}/{key}", json={"version": 1})).status_code == 404
    assert (await ops.post(f"{TICKETS}/{key}/comments", json=note)).status_code == 404
    assert (await manager.patch("/api/v1/projects/SUP", json={"name": "x"})).status_code == 404
    bodies: dict[str, dict[str, Any]] = {
        "types": {"types": [{"name": "x"}]},
        "fields": {"fields": []},
        "sla-policies": {"policies": []},
    }
    for part, body in bodies.items():
        response = await manager.put(f"/api/v1/projects/SUP/{part}", json=body)
        assert response.status_code == 404
    assert (await manager.get("/api/v1/projects/SUP/catalog")).status_code == 404
    assert (await manager.patch("/api/v1/projects/OPS", json={"name": "x"})).status_code == 200


async def test_tickets_are_only_assigned_to_staff_of_their_project(world: World) -> None:
    staff = {person["name"] for person in (await world.config("SUP"))["staff"]}
    assert staff == {"admin", "manager", "agent", "agent2"}
    assert "ops" in {person["name"] for person in (await world.config("OPS"))["staff"]}

    body = {"title": "x", "assignee_id": world.ids["ops"]}
    for project, status in [("SUP", 422), ("OPS", 201)]:
        response = await world["agent"].post(TICKETS, json={"project": project, **body})
        assert response.status_code == status


async def test_access_takes_effect_at_once(world: World) -> None:
    key = await world.ticket()
    url = f"/api/v1/users/{world.ids['agent']}/project-access"

    async def restrict(body: dict[str, Any]) -> int:
        response = await world["admin"].put(url, json=body)
        assert response.status_code == 200, response.text
        return (await world["agent"].get(f"{TICKETS}/{key}")).status_code

    assert await restrict({"all_projects": False, "projects": ["OPS"]}) == 404
    assert await restrict({"all_projects": False, "projects": ["OPS", "SUP"]}) == 200
    assert await restrict({"all_projects": False, "projects": []}) == 404
    assert (await world["agent"].get("/api/v1/auth/me")).json()["all_projects"] is False
    assert await restrict({"all_projects": True}) == 200


@pytest.mark.parametrize(
    ("person", "projects"), [("customer", ["SUP"]), ("agent", ["SUP", "NOPE"])]
)
async def test_invalid_access_is_refused(world: World, person: str, projects: list[str]) -> None:
    response = await world["admin"].put(
        f"/api/v1/users/{world.ids[person]}/project-access",
        json={"all_projects": False, "projects": projects},
    )
    assert response.status_code == 422


async def test_administrators_cannot_be_limited(world: World) -> None:
    await world["admin"].put(
        f"/api/v1/users/{world.ids['admin']}/project-access",
        json={"all_projects": False, "projects": []},
    )
    assert len((await world["admin"].get("/api/v1/projects")).json()) == 2


async def test_limited_managers_can_open_the_projects_they_create(world: World) -> None:
    manager = world["ops_manager"]
    await manager.post("/api/v1/projects", json={"key": "NEW", "name": "New"})
    keys = [project["key"] for project in (await manager.get("/api/v1/projects")).json()]
    assert sorted(keys) == ["NEW", "OPS"]


async def test_live_events_stay_within_projects(world: World) -> None:
    async with transaction() as session:
        for name, keys in [("ops", {"OPS"}), ("agent", None), ("admin", None)]:
            user = await session.get(User, world.ids[name])
            assert user is not None
            assert await visible_project_keys(session, user) == keys
        assert await visible_project_keys(session, User(role=Role.CUSTOMER)) == {"SUP"}
    assert _concerns('{"kind": "ticket", "key": "OPS-1"}', {"OPS"})
    assert not _concerns('{"kind": "ticket", "key": "SUP-1"}', {"OPS"})
    assert _concerns('{"kind": "ticket", "key": "SUP-1"}', None)
