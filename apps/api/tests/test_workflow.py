from typing import Any

import pytest

from conftest import World

SUP = "/api/v1/projects/SUP"
TICKETS = "/api/v1/tickets"


def without_next(config: dict[str, Any]) -> list[dict[str, Any]]:
    return [{**status, "next": []} for status in config["workflow"]["statuses"]]


async def put(world: World, part: str, body: dict[str, Any]) -> Any:
    response = await world["manager"].put(f"{SUP}/{part}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def test_statuses_can_be_added_renamed_and_moved(world: World) -> None:
    key = await world.ticket()
    new, open_, waiting, resolved, closed = without_next(await world.config())
    new["name"] = "Untouched"
    supplier = {"name": "With supplier", "category": "waiting"}

    statuses = [new, open_, supplier, waiting, resolved, closed]
    await put(world, "workflow", {"restrict_transitions": False, "statuses": statuses})

    names = [status["name"] for status in (await world.config())["workflow"]["statuses"]]
    assert names == ["Untouched", "Open", "With supplier", "Waiting", "Resolved", "Closed"]
    assert (await world["agent"].get(f"{TICKETS}/{key}")).json()["status"]["name"] == "Untouched"
    assert (await world.set_status(key, "With supplier")).json()["status"]["category"] == "waiting"


async def test_restricted_transitions(world: World) -> None:
    key = await world.ticket()
    statuses = without_next(await world.config())
    statuses[0]["next"] = [1]  # new to open
    statuses[1]["next"] = [2, 3]  # open to waiting or resolved
    await put(world, "workflow", {"restrict_transitions": True, "statuses": statuses})

    assert (await world.set_status(key, "Resolved")).status_code == 422
    for name in ("Open", "Open", "Waiting"):
        assert (await world.set_status(key, name)).status_code == 200
    assert (await world.set_status(key, "Open")).status_code == 422

    # A reply is no decision by staff, so the rules do not hold it back.
    await world["customer"].post(
        f"{TICKETS}/{key}/comments", json={"body": "x", "visibility": "public"}
    )
    assert (await world["agent"].get(f"{TICKETS}/{key}")).json()["status"]["name"] == "Open"


async def test_a_status_others_lead_to_can_be_removed(world: World) -> None:
    statuses = without_next(await world.config())
    statuses[0]["next"] = [1, 2]
    statuses[1]["next"] = [2, 3]
    statuses[2]["next"] = [1]
    await put(world, "workflow", {"restrict_transitions": True, "statuses": statuses})

    del statuses[2]  # waiting
    statuses[0]["next"], statuses[1]["next"] = [1], [0, 2]
    statuses.append({"name": "Dropped", "category": "closed", "next": [1]})
    await put(world, "workflow", {"restrict_transitions": True, "statuses": statuses})

    saved = (await world.config())["workflow"]["statuses"]
    positions = {status["id"]: index for index, status in enumerate(saved)}
    found = [(status["name"], [positions[target] for target in status["next"]]) for status in saved]
    assert found == [
        ("New", [1]),
        ("Open", [0, 2]),
        ("Resolved", []),
        ("Closed", []),
        ("Dropped", [1]),
    ]


async def test_statuses_and_types_in_use_cannot_be_removed(world: World) -> None:
    await world.ticket()
    config = await world.config()
    manager = world["manager"]
    replacement = {"name": "Fresh", "category": "new"}
    statuses = [replacement, *without_next(config)[1:]]
    body = {"restrict_transitions": False, "statuses": statuses}
    assert (await manager.put(f"{SUP}/workflow", json=body)).status_code == 409
    types = {"types": config["types"][1:]}
    assert (await manager.put(f"{SUP}/types", json=types)).status_code == 409
    assert await world.config() == config, "nothing was changed"


@pytest.mark.parametrize("problem", ["no open", "no done", "category", "duplicate", "next", "id"])
async def test_broken_workflows_are_refused(world: World, problem: str) -> None:
    statuses = without_next(await world.config())
    match problem:
        case "no open":
            del statuses[1]
        case "no done":
            del statuses[3:]
        case "category":
            statuses[2]["category"] = "open"
        case "duplicate":
            statuses[2]["name"] = "oPEN"
        case "next":
            statuses[0]["next"] = [9]
        case "id":
            statuses[0]["id"] = (await world.config("OPS"))["workflow"]["statuses"][0]["id"]
    body = {"restrict_transitions": True, "statuses": statuses}
    assert (await world["manager"].put(f"{SUP}/workflow", json=body)).status_code == 422


async def test_statuses_and_types_of_other_projects_are_refused(world: World) -> None:
    url = f"{TICKETS}/{await world.ticket()}"
    other = await world.config("OPS")
    for change in (
        {"status_id": other["workflow"]["statuses"][1]["id"]},
        {"type_id": other["types"][1]["id"]},
    ):
        assert (await world["agent"].patch(url, json={"version": 1, **change})).status_code == 422


async def test_impact_and_urgency_determine_the_priority(world: World) -> None:
    key = await world.ticket("agent", impact="high", urgency="high", priority="low")
    agent, url = world["agent"], f"{TICKETS}/{key}"
    assert (await agent.get(url)).json()["priority"] == "urgent"

    changed = await agent.patch(url, json={"version": 1, "urgency": "low"})
    assert changed.json()["priority"] == "normal"
    refused = await agent.patch(url, json={"version": 2, "priority": "urgent"})
    assert refused.status_code == 422
    freed = await agent.patch(url, json={"version": 2, "impact": None, "priority": "urgent"})
    assert freed.json()["priority"] == "urgent"


# Custom fields


async def add_fields(world: World, *fields: dict[str, Any]) -> list[str]:
    saved = await put(world, "fields", {"fields": list(fields)})
    return [field["id"] for field in saved]


@pytest.mark.parametrize(
    ("kind", "good", "stored", "bad"),
    [
        ("text", " A-1 ", "A-1", 5),
        ("text", "x" * 2000, "x" * 2000, "x" * 2001),
        ("number", 2.5, 2.5, "2.5"),
        ("number", 0, 0, True),
        ("date", "2026-02-28", "2026-02-28", "2026-02-30"),
        ("select", "B", "B", "C"),
        ("checkbox", False, False, "yes"),
    ],
)
async def test_values_are_checked(
    world: World, kind: str, good: Any, stored: Any, bad: Any
) -> None:
    options = ["A", "B"] if kind == "select" else []
    [field] = await add_fields(world, {"name": "F", "type": kind, "options": options})
    key = await world.ticket("agent", custom_fields={field: good})
    agent, url = world["agent"], f"{TICKETS}/{key}"
    assert (await agent.get(url)).json()["custom_fields"] == {field: stored}

    body: dict[str, Any] = {"version": 1, "custom_fields": {field: bad}}
    assert (await agent.patch(url, json=body)).status_code == 422
    body["custom_fields"] = {field: None}
    assert (await agent.patch(url, json=body)).json()["custom_fields"] == {}
    history = (await agent.get(f"{url}/history")).json()
    assert history[-1]["changes"] == [{"field": "custom:F", "old": str(stored), "new": None}]


async def test_required_fields(world: World) -> None:
    secret, shared = await add_fields(
        world,
        {"name": "Secret", "type": "text", "required": True},
        {"name": "Shared", "type": "text", "required": True, "customer_visible": True},
    )

    async def create(by: str, *fields: str) -> int:
        body = {"project": "SUP", "title": "x", "custom_fields": dict.fromkeys(fields, "v")}
        return (await world[by].post(TICKETS, json=body)).status_code

    assert await create("agent", shared) == 422
    assert await create("agent", shared, secret) == 201
    assert await create("customer") == 422
    assert await create("customer", shared) == 201, "customers cannot see the other one"
    assert await create("customer", shared, secret) == 422

    url = f"{TICKETS}/SUP-1"
    body = {"version": 1, "custom_fields": {secret: " "}}
    assert (await world["agent"].patch(url, json=body)).status_code == 422


async def test_customers_only_see_open_fields(world: World) -> None:
    secret, shared = await add_fields(
        world,
        {"name": "Secret", "type": "text"},
        {"name": "Shared", "type": "text", "customer_visible": True},
    )
    key = await world.ticket(
        "agent",
        requester_id=world.ids["customer"],
        custom_fields={secret: "s", shared: "o"},
        impact="high",
    )
    ticket = (await world["customer"].get(f"{TICKETS}/{key}")).json()
    assert ticket["custom_fields"] == {shared: "o"}
    assert ticket["impact"] is None
    visible = (await world["customer"].get(f"{SUP}/customer-fields")).json()
    assert [field["name"] for field in visible] == ["Shared"]


async def test_deleting_a_field_hides_its_values(world: World) -> None:
    gone, kept = await add_fields(
        world, {"name": "Gone", "type": "text"}, {"name": "Kept", "type": "text"}
    )
    key = await world.ticket("agent", custom_fields={gone: "1", kept: "2"})
    await put(world, "fields", {"fields": [{"id": kept, "name": "Kept", "type": "text"}]})
    ticket = (await world["agent"].get(f"{TICKETS}/{key}")).json()
    assert ticket["custom_fields"] == {kept: "2"}


async def test_the_type_of_a_field_is_fixed(world: World) -> None:
    [field] = await add_fields(world, {"name": "F", "type": "text"})
    body = {"fields": [{"id": field, "name": "F", "type": "number"}]}
    assert (await world["manager"].put(f"{SUP}/fields", json=body)).status_code == 422
