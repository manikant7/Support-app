"""What customers use: the catalogue, replies and the knowledge base."""

from typing import Any

import pytest

from conftest import World

TICKETS = "/api/v1/tickets"
ARTICLES = "/api/v1/articles"


async def add_item(world: World, project: str = "SUP", **values: Any) -> dict[str, Any]:
    types = (await world.config(project))["types"]
    body = {"name": "New laptop", "type_id": types[1]["id"], **values}
    response = await world["manager"].post(f"/api/v1/projects/{project}/catalog", json=body)
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()
    return item


async def names(world: World, by: str) -> list[str]:
    return [item["name"] for item in (await world[by].get("/api/v1/catalog")).json()]


# Catalogue


async def test_a_request_becomes_a_ticket(world: World) -> None:
    fields = await world["manager"].put(
        "/api/v1/projects/SUP/fields",
        json={
            "fields": [
                {"name": "Size", "type": "select", "options": ["S", "L"], "required": True},
                {"name": "Unrelated", "type": "text", "required": True},
            ]
        },
    )
    size, unrelated = [field["id"] for field in fields.json()]
    team = (await world["manager"].post("/api/v1/teams", json={"name": "Hardware"})).json()
    item = await add_item(world, field_ids=[size], priority="high", team_id=team["id"])
    url = f"/api/v1/catalog/{item['id']}/requests"
    customer = world["customer"]
    [offered] = (await customer.get("/api/v1/catalog")).json()
    assert [field["name"] for field in offered["fields"]] == ["Size"]

    for wrong in ({}, {size: "XXL"}, {size: "L", unrelated: "x"}):
        body = {"title": "For Ann", "custom_fields": wrong}
        assert (await customer.post(url, json=body)).status_code == 422
    response = await customer.post(url, json={"title": "For Ann", "custom_fields": {size: "L"}})
    assert response.status_code == 201, response.text

    ticket = (await world["agent"].get(f"{TICKETS}/{response.json()['key']}")).json()
    assert ticket["requester"]["name"] == "customer"
    assert (ticket["type"]["name"], ticket["priority"]) == ("Incident", "high")
    assert (ticket["team"]["name"], ticket["custom_fields"]) == ("Hardware", {size: "L"})


async def test_who_can_ask_for_what(world: World) -> None:
    item = await add_item(world)
    internal = await add_item(world, "OPS", name="Firewall change")
    await add_item(world, name="Old", is_active=False)
    assert await names(world, "customer") == ["New laptop"]
    assert await names(world, "agent") == ["Firewall change", "New laptop"]
    assert await names(world, "ops") == ["Firewall change"]

    async def ask(by: str, item: dict[str, Any]) -> int:
        url = f"/api/v1/catalog/{item['id']}/requests"
        return (await world[by].post(url, json={"title": "x"})).status_code

    assert await ask("customer", internal) == 404
    assert await ask("ops", item) == 404
    assert (await world["ops_manager"].delete(f"/api/v1/catalog/{item['id']}")).status_code == 404

    await world["manager"].patch("/api/v1/projects/SUP", json={"is_archived": True})
    assert await names(world, "customer") == []
    assert await ask("customer", item) == 404


async def test_items_can_be_changed_and_deleted(world: World) -> None:
    item = await add_item(world)
    url = f"/api/v1/catalog/{item['id']}"
    manager = world["manager"]
    foreign = (await world.config("OPS"))["types"][0]["id"]
    assert (await manager.put(url, json={**item, "type_id": foreign})).status_code == 422
    assert (await manager.put(url, json={**item, "name": "Tablet"})).json()["name"] == "Tablet"
    types = {"types": (await world.config())["types"][:1]}
    assert (await manager.put("/api/v1/projects/SUP/types", json=types)).status_code == 409
    assert (await manager.delete(url)).status_code == 204
    assert await names(world, "customer") == []


# Replies


@pytest.mark.parametrize(
    ("before", "after"),
    [("New", "New"), ("Open", "Open"), ("Waiting", "Open"), ("Resolved", "Open")],
)
async def test_a_reply_from_a_customer_reopens(world: World, before: str, after: str) -> None:
    key = await world.ticket()
    await world.set_status(key, before)
    body = {"body": "Still broken", "visibility": "public"}
    response = await world["customer"].post(f"{TICKETS}/{key}/comments", json=body)
    assert response.status_code == 201
    ticket = (await world["agent"].get(f"{TICKETS}/{key}")).json()
    assert ticket["status"]["name"] == after
    assert ticket["resolved_at"] is None


async def test_closed_tickets_take_no_replies_from_customers(world: World) -> None:
    key = await world.ticket()
    await world.set_status(key, "Closed")
    url = f"{TICKETS}/{key}"
    for by, status in (("customer", 409), ("agent", 201)):
        comment = await world[by].post(
            f"{url}/comments", json={"body": "Hello?", "visibility": "public"}
        )
        file = await world[by].post(
            f"{url}/attachments",
            files={"file": ("a.txt", b"hi")},
            data={"visibility": "public"},
        )
        assert (comment.status_code, file.status_code) == (status, status)


# Knowledge base


async def write(world: World, title: str, audience: str, **values: Any) -> str:
    body = {"title": title, "body": "Text", "audience": audience, "project": None, **values}
    response = await world["agent"].post(ARTICLES, json=body)
    assert response.status_code == 201, response.text
    article_id: str = response.json()["id"]
    return article_id


async def test_who_can_read_what(world: World) -> None:
    articles = {
        "public": await write(world, "public", "customers"),
        "staff": await write(world, "staff", "staff"),
        "draft": await write(world, "draft", "draft"),
        "sup": await write(world, "sup", "customers", project="SUP"),
        "ops": await write(world, "ops", "customers", project="OPS"),
    }
    readable = {
        "customer": {"public", "sup"},
        "ops": {"public", "staff", "draft", "ops"},
        "agent": set(articles),
    }
    for person, expected in readable.items():
        listed = (await world[person].get(ARTICLES)).json()
        assert {article["title"] for article in listed} == expected
        for title, article_id in articles.items():
            response = await world[person].get(f"{ARTICLES}/{article_id}")
            assert response.status_code == (200 if title in expected else 404)
            found = (await world[person].get(ARTICLES, params={"q": title})).json()
            assert bool(found) == (title in expected)
    hidden = f"{ARTICLES}/{articles['sup']}/revisions"
    assert (await world["ops"].get(hidden)).status_code == 404


async def test_half_a_sentence_finds_the_best_article(world: World) -> None:
    await write(world, "Order a laptop", "customers", body="Not about the printer.")
    await write(world, "Printer is jammed", "customers", body="Open the tray.")
    await write(world, "Holidays", "customers")
    query = {"q": "my printer's tray & paper | (jam"}
    found = (await world["customer"].get(ARTICLES, params=query)).json()
    assert [article["title"] for article in found] == ["Printer is jammed", "Order a laptop"]
    assert (await world["customer"].get(ARTICLES, params={"q": "the !"})).json() == []


async def test_changes_are_kept(world: World) -> None:
    article_id = await write(world, "First", "staff")
    url = f"{ARTICLES}/{article_id}"
    body = {"title": "Second", "body": "New", "audience": "customers", "project": "SUP"}
    agent = world["agent2"]
    assert (await agent.put(url, json={**body, "version": 1})).json()["version"] == 2
    assert (await agent.put(url, json={**body, "version": 1})).status_code == 409
    revisions = (await agent.get(f"{url}/revisions")).json()
    assert [(r["version"], r["title"], r["author"]["name"]) for r in revisions] == [
        (2, "Second", "agent2"),
        (1, "First", "agent"),
    ]
