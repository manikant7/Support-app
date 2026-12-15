import asyncio
import json
from typing import Any

import pytest
from httpx import AsyncClient, Response

from conftest import World
from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.events import EventBus, publish
from supportapp.demo import load_demo_data

TICKETS = "/api/v1/tickets"


async def get(client: AsyncClient, path: str, **params: Any) -> Any:
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def keys(client: AsyncClient, **params: Any) -> list[str]:
    return [ticket["key"] for ticket in (await get(client, TICKETS, **params))["items"]]


async def comment(client: AsyncClient, key: str, visibility: str = "public") -> Response:
    body = {"body": f"A {visibility} comment", "visibility": visibility}
    return await client.post(f"{TICKETS}/{key}/comments", json=body)


async def upload(
    client: AsyncClient, key: str, visibility: str = "public", file: Any = ("a.txt", b"hi")
) -> Response:
    return await client.post(
        f"{TICKETS}/{key}/attachments", files={"file": file}, data={"visibility": visibility}
    )


# Who sees what


@pytest.mark.parametrize(
    ("viewer", "can_see"),
    [
        ("customer", True),
        ("colleague", True),
        ("agent", True),
        ("outsider", False),
        ("loner", False),
    ],
)
async def test_customers_see_their_organisations_tickets(
    world: World, viewer: str, can_see: bool
) -> None:
    key = await world.ticket("customer")
    attachment_id = (await upload(world["customer"], key)).json()["id"]
    paths = [f"{TICKETS}/{key}{part}" for part in ("", "/comments", "/attachments")]
    paths.append(f"/api/v1/attachments/{attachment_id}/content")

    assert await keys(world[viewer]) == ([key] if can_see else [])
    for path in paths:
        assert (await world[viewer].get(path)).status_code == (200 if can_see else 404)
    for write in (comment, upload):
        assert (await write(world[viewer], key)).status_code == (201 if can_see else 404)


async def test_customers_without_an_organisation_only_see_their_own(world: World) -> None:
    await world.ticket("agent")  # has no organisation either
    key = await world.ticket("loner")
    assert await keys(world["loner"]) == [key]


async def test_customers_never_see_internal_projects(world: World) -> None:
    key = await world.ticket("agent", project="OPS", requester_id=world.ids["customer"])
    customer = world["customer"]

    assert await keys(customer) == []
    assert (await customer.get(f"{TICKETS}/{key}")).status_code == 404
    assert (await customer.get(TICKETS, params={"project": "OPS"})).status_code == 404
    body = {"project": "OPS", "title": "x"}
    assert (await customer.post(TICKETS, json=body)).status_code == 404
    assert [project["key"] for project in await get(customer, "/api/v1/projects")] == ["SUP"]


async def test_customers_never_see_internal_notes_and_files(world: World) -> None:
    key = await world.ticket()
    agent, customer = world["agent"], world["customer"]
    files = {}
    for visibility in ("public", "internal"):
        await comment(agent, key, visibility)
        files[visibility] = (await upload(agent, key, visibility)).json()["id"]

    for part in ("comments", "attachments"):
        entries = await get(customer, f"{TICKETS}/{key}/{part}")
        assert [entry["visibility"] for entry in entries] == ["public"]
        assert len(await get(agent, f"{TICKETS}/{key}/{part}")) == 2
    for visibility, status in (("public", 200), ("internal", 404)):
        response = await customer.get(f"/api/v1/attachments/{files[visibility]}/content")
        assert response.status_code == status


async def test_customers_cannot_write_internal_notes_and_files(world: World) -> None:
    key = await world.ticket()
    assert (await comment(world["customer"], key, "internal")).status_code == 403
    assert (await upload(world["customer"], key, "internal")).status_code == 403


@pytest.mark.parametrize(
    "field", ["requester_id", "assignee_id", "priority", "team_id", "type_id", "impact"]
)
async def test_customers_cannot_set_staff_fields(world: World, field: str) -> None:
    value = {"priority": "urgent", "impact": "high"}.get(field, world.ids["agent"])
    body = {"project": "SUP", "title": "x", field: value}
    assert (await world["customer"].post(TICKETS, json=body)).status_code == 403


# Changing


async def test_tickets_get_consecutive_numbers_under_load(world: World) -> None:
    created = await asyncio.gather(*(world.ticket("agent") for _ in range(8)))
    assert sorted(created) == [f"SUP-{number}" for number in range(1, 9)]
    assert await world.ticket("agent", project="ops") == "OPS-1"


async def test_changes_are_applied_and_recorded(world: World) -> None:
    key = await world.ticket(title="Broken")
    agent, url = world["agent"], f"{TICKETS}/{key}"
    changes = {
        "status_id": await world.status_id("Resolved"),
        "assignee_id": world.ids["agent2"],
        "title": "Broken",
    }

    ticket = (await agent.patch(url, json={"version": 1, **changes})).json()

    assert (ticket["status"]["category"], ticket["assignee"]["name"]) == ("resolved", "agent2")
    assert ticket["resolved_at"] is not None
    assert ticket["version"] == 2
    created, changed = await get(agent, f"{url}/history")
    assert (created["actor"]["name"], created["changes"]) == ("customer", [])
    assert changed["actor"]["name"] == "agent"
    assert sorted(changed["changes"], key=lambda change: str(change["field"])) == [
        {"field": "assignee", "old": None, "new": "agent2"},
        {"field": "status", "old": "New", "new": "Resolved"},
    ]

    body = {"version": 2, "status_id": await world.status_id("Open"), "assignee_id": None}
    ticket = (await agent.patch(url, json=body)).json()
    assert (ticket["resolved_at"], ticket["assignee"]) == (None, None)


async def test_an_edit_based_on_an_old_version_is_refused(world: World) -> None:
    url = f"{TICKETS}/{await world.ticket()}"
    responses = await asyncio.gather(
        world["agent"].patch(url, json={"version": 1, "priority": "high"}),
        world["agent2"].patch(url, json={"version": 1, "priority": "low"}),
    )
    assert sorted(response.status_code for response in responses) == [200, 409]


async def test_saving_without_changes_records_nothing(world: World) -> None:
    url = f"{TICKETS}/{await world.ticket()}"
    ticket = await world["agent"].patch(url, json={"version": 1, "priority": "normal"})
    assert ticket.json()["version"] == 1
    assert len(await get(world["agent"], f"{url}/history")) == 1


async def test_only_active_staff_can_be_assigned(world: World) -> None:
    key = await world.ticket("agent", assignee_id=world.ids["agent2"])
    other = await world.ticket("agent")
    await world["admin"].patch(f"/api/v1/users/{world.ids['agent2']}", json={"is_active": False})

    async def assign(key: str, name: str) -> int:
        body = {"version": 1, "assignee_id": world.ids[name], "priority": "high"}
        return (await world["agent"].patch(f"{TICKETS}/{key}", json=body)).status_code

    assert await assign(other, "customer") == 422
    assert await assign(other, "agent2") == 422
    assert await assign(key, "agent2") == 200, "someone who left does not block other edits"


async def test_archived_projects_take_no_new_tickets(world: World) -> None:
    await world["manager"].patch("/api/v1/projects/SUP", json={"is_archived": True})
    response = await world["agent"].post(TICKETS, json={"project": "SUP", "title": "x"})
    assert response.status_code == 422


@pytest.mark.parametrize(
    "fields",
    [{"title": "   "}, {"title": None}, {"title": "nul \x00"}, {"description": "nul \x00"}],
)
async def test_invalid_text_is_refused(world: World, fields: dict[str, Any]) -> None:
    body = {"project": "SUP", "title": "x", **fields}
    assert (await world["agent"].post(TICKETS, json=body)).status_code == 422


# Finding


async def test_filters(world: World) -> None:
    agent = world["agent"]
    mine = await world.ticket("agent", assignee_id=world.ids["agent"], priority="urgent")
    theirs = await world.ticket("agent", assignee_id=world.ids["agent2"])
    free = await world.ticket("agent", project="OPS")
    await world.set_status(theirs, "Closed")

    assert await keys(agent, assignee="me") == [mine]
    assert await keys(agent, assignee=world.ids["agent2"]) == [theirs]
    assert await keys(agent, assignee="none") == [free]
    assert await keys(agent, project="ops") == [free]
    assert await keys(agent, priority="urgent") == [mine]
    assert set(await keys(agent, status=["new", "open"])) == {mine, free}


async def test_search(world: World) -> None:
    agent = world["agent"]
    first = await world.ticket("agent", title="Printers are failing with ERR_0451")
    second = await world.ticket("agent", title="Invoice", description="The printer is on fire")

    assert set(await keys(agent, q="printer")) == {first, second}, "other forms of the word"
    assert await keys(agent, q="r_045") == [first], "part of a word"
    assert await keys(agent, q=second.lower()) == [second], "ticket key"
    assert await keys(agent, q="printer -fire") == [first], "excluded word"
    assert await keys(agent, q="100%") == []
    assert (await agent.get(TICKETS, params={"q": "\x00"})).status_code == 422


@pytest.mark.parametrize("sort", ["updated", "created", "priority"])
async def test_paging_returns_every_ticket_once(world: World, sort: str) -> None:
    priorities = ["low", "urgent", "normal", "high", "normal", "normal", "low"]
    for priority in priorities:
        await world.ticket("agent", priority=priority)

    items: list[dict[str, Any]] = []
    params: dict[str, Any] = {"sort": sort, "limit": 2}
    while True:
        page = await get(world["agent"], TICKETS, **params)
        items += page["items"]
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]

    if sort == "priority":
        order = ["urgent", "high", "normal", "normal", "normal", "low", "low"]
        assert [item["priority"] for item in items] == order
        assert len({item["key"] for item in items}) == len(priorities)
    else:
        assert [item["key"] for item in items] == [f"SUP-{n}" for n in range(7, 0, -1)]


@pytest.mark.parametrize("cursor", ["x", "e30=", "WzEsMl0=", "é"])
async def test_invalid_cursors_are_refused(world: World, cursor: str) -> None:
    assert (await world["agent"].get(TICKETS, params={"cursor": cursor})).status_code == 422


# Attachments


async def test_files_are_served_safely(world: World) -> None:
    key = await world.ticket()
    content = b"<script>alert(1)</script>" * 100_000  # more than one chunk
    file = ('..\\evil/Grüße "x".html', content, "text/html")
    uploaded = (await upload(world["customer"], key, file=file)).json()
    assert (uploaded["size"], uploaded["is_image"]) == (len(content), False)

    response = await world["agent"].get(f"/api/v1/attachments/{uploaded['id']}/content")

    assert response.content == content
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment; filename*=UTF-8''Gr%C3")
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_file_size_limits(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_attachment_mb", 1)
    key = await world.ticket()
    for size, status in [(0, 201), (1024 * 1024, 201), (1024 * 1024 + 1, 413)]:
        response = await upload(world["agent"], key, file=("f", b"x" * size))
        assert response.status_code == status


# Live updates


async def test_events_arrive_only_after_commit() -> None:
    bus = EventBus()
    listener = asyncio.create_task(bus.run())
    with bus.subscribe() as queue:
        # Says that the connection is ready.
        assert await asyncio.wait_for(queue.get(), 5) is None
        with pytest.raises(RuntimeError, match="boom"):
            async with transaction() as session:
                await publish(session, "ticket", key="SUP-1")
                raise RuntimeError("boom")
        async with transaction() as session:
            await publish(session, "ticket", key="SUP-2")
            assert queue.empty()
        event = await asyncio.wait_for(queue.get(), 5)
        assert json.loads(event or "") == {"kind": "ticket", "key": "SUP-2"}
    listener.cancel()


async def test_slow_receivers_are_told_to_reconnect() -> None:
    bus = EventBus()
    with bus.subscribe() as queue:
        for _ in range(queue.maxsize + 1):
            bus._send("x")
        assert queue.get_nowait() is None
        assert queue.empty()


async def test_demo_data_loads_only_into_an_empty_database() -> None:
    async with transaction() as session:
        assert await load_demo_data(session, "demo password")
    async with transaction() as session:
        assert not await load_demo_data(session, "demo password")
