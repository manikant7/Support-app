"""Rules: what sets them off, when they apply, what they do, and what happens if something fails."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
from fastapi import HTTPException
from psycopg.errors import DeadlockDetected
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import World
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.automation import runner, tasks, timed
from supportapp.modules.automation.models import PendingRun, Rule, RuleRun
from supportapp.modules.identity.models import Team, User
from supportapp.modules.tickets.access import load_ticket
from supportapp.modules.tickets.activity import BY_EMAIL, caused_by
from supportapp.modules.tickets.models import Comment, Ticket, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, update_ticket

TICKETS = "/api/v1/tickets"
CREATED = {"kind": "created"}
HIGH = {"kind": "priority", "value": "high"}
NOBODY = "00000000-0000-0000-0000-000000000000"


def rule(**values: Any) -> dict[str, Any]:
    return {
        "name": "Rule",
        "is_enabled": True,
        "triggers": [CREATED],
        "conditions": [],
        "actions": [HIGH],
    } | values


async def add_rule(world: World, project: str = "SUP", **values: Any) -> str:
    url = f"/api/v1/projects/{project}/automation-rules"
    response = await world["manager"].post(url, json=rule(**values))
    assert response.status_code == 201, response.text
    rule_id: str = response.json()["id"]
    return rule_id


async def read_rule(world: World, rule_id: str) -> dict[str, Any]:
    rules = (await world["manager"].get("/api/v1/projects/SUP/automation-rules")).json()
    [found] = [item for item in rules if item["id"] == rule_id]
    result: dict[str, Any] = found
    return result


async def runs(world: World, rule_id: str) -> list[dict[str, Any]]:
    response = await world["manager"].get(f"/api/v1/automation-rules/{rule_id}/runs")
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()
    return found


async def queued() -> int:
    async with transaction() as session:
        return await session.scalar(select(func.count()).select_from(PendingRun)) or 0


async def work() -> None:
    """Run every job that is waiting."""
    async with job_app.open_async():
        manager = job_app.job_manager
        # A worker that does not wait also leaves when the next job is only held back by a lock.
        while waiting := list(await manager.list_jobs_async(status="todo")):
            assert not any(job.attempts for job in waiting), "a job has failed"
            await job_app.run_worker_async(wait=False, install_signal_handlers=False)
        assert list(await manager.list_jobs_async(status="failed")) == []
    assert await queued() == 0


async def ticket(world: World, key: str) -> dict[str, Any]:
    found: dict[str, Any] = (await world["admin"].get(f"{TICKETS}/{key}")).json()
    return found


async def comments(world: World, key: str) -> list[tuple[str, str, str]]:
    rows = (await world["admin"].get(f"{TICKETS}/{key}/comments")).json()
    return [(row["author"]["name"], row["visibility"], row["body"]) for row in rows]


async def comment(world: World, by: str, key: str, body: str = "Hi", kind: str = "public") -> None:
    url = f"{TICKETS}/{key}/comments"
    response = await world[by].post(url, json={"body": body, "visibility": kind})
    assert response.status_code == 201, response.text


async def change(world: World, key: str, **values: Any) -> None:
    version = (await ticket(world, key))["version"]
    url = f"{TICKETS}/{key}"
    response = await world["agent"].patch(url, json={"version": version} | values)
    assert response.status_code == 200, response.text


async def add_team(world: World, *members: str) -> str:
    team = (await world["manager"].post("/api/v1/teams", json={"name": "Core"})).json()
    ids = [world.ids[name] for name in members]
    url = f"/api/v1/teams/{team['id']}"
    assert (await world["manager"].patch(url, json={"member_ids": ids})).status_code == 200
    team_id: str = team["id"]
    return team_id


async def set_fields(world: World, *fields: dict[str, Any]) -> list[str]:
    url = "/api/v1/projects/SUP/fields"
    response = await world["manager"].put(url, json={"fields": list(fields)})
    assert response.status_code == 200, response.text
    return [field["id"] for field in response.json()]


# What sets off a rule


async def test_a_rule_acts_after_the_ticket_was_created(world: World) -> None:
    waiting = await world.status_id("Waiting")
    team = await add_team(world)
    type_id = (await world.config())["types"][1]["id"]
    rule_id = await add_rule(
        world,
        actions=[
            HIGH,
            {"kind": "status", "target": waiting},
            {"kind": "assignee", "target": world.ids["agent"]},
            {"kind": "team", "target": team},
            {"kind": "type", "target": type_id},
            {"kind": "note", "text": "A note"},
            {"kind": "reply", "text": "Hello {{requester.name}}, this is {{ticket.key}}."},
        ],
    )
    key = await world.ticket()
    assert (await ticket(world, key))["priority"] == "normal", "only the job may do it"
    await work()

    found = await ticket(world, key)
    assert found["priority"] == "high"
    assert found["status"]["name"] == "Waiting"
    assert found["assignee"]["name"] == "agent"
    assert found["team"]["name"] == "Core"
    assert found["type"]["id"] == type_id
    assert await comments(world, key) == [
        ("Automation", "internal", "A note"),
        ("Automation", "public", f"Hello customer, this is {key}."),
    ]
    history = (await world["agent"].get(f"{TICKETS}/{key}/history")).json()
    assert {entry["actor"]["name"] for entry in history[1:]} == {"Automation"}
    [run] = await runs(world, rule_id)
    assert (run["ticket"], run["event"], run["outcome"], run["errors"]) == (
        key,
        "created",
        "done",
        [],
    )


async def test_no_job_without_a_rule_for_it(world: World) -> None:
    await add_rule(world, is_enabled=False)
    await add_rule(world, project="OPS")
    await add_rule(world, triggers=[{"kind": "changed", "field": "status"}])
    await add_rule(world, triggers=[{"kind": "no_update", "hours": 5}])
    key = await world.ticket()
    await comment(world, "customer", key)
    await change(world, key, priority="low")
    assert await queued() == 0
    await change(world, key, status_id=await world.status_id("Open"))
    assert await queued() == 1


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("customer_reply", ["by customer", "by requester"]),
        ("staff_reply", ["by agent"]),
        ("note", ["by note"]),
    ],
)
async def test_kinds_of_comments(world: World, kind: str, expected: list[str]) -> None:
    rule_id = await add_rule(
        world, triggers=[{"kind": kind}], actions=[{"kind": "note", "text": "Seen"}]
    )
    key = await world.ticket()
    # Staff can be customers too, of another team.
    own = await world.ticket(by="agent2")
    await comment(world, "customer", key, "by customer")
    await comment(world, "agent", key, "by agent")
    await comment(world, "agent", key, "by note", "internal")
    await comment(world, "agent2", own, "by requester")
    await work()
    assert len(await runs(world, rule_id)) == len(expected)
    seen = {run["ticket"] for run in await runs(world, rule_id)}
    assert (own in seen) is ("by requester" in expected)


async def test_changes_of_one_field_or_any(world: World) -> None:
    [field, other] = await set_fields(
        world, {"name": "Cause", "type": "text"}, {"name": "Place", "type": "text"}
    )
    names = {}
    for name, trigger in {
        "any": {"kind": "changed"},
        "priority": {"kind": "changed", "field": "priority"},
        "cause": {"kind": "changed", "field": f"custom:{field}"},
    }.items():
        names[name] = await add_rule(
            world, name=name, triggers=[trigger], actions=[{"kind": "note", "text": name}]
        )
    key = await world.ticket()
    await change(world, key, custom_fields={other: "here"})
    await work()
    assert [body for *_, body in await comments(world, key)] == ["any"]
    await change(world, key, priority="low", custom_fields={field: "DNS"})
    await work()
    assert [body for *_, body in await comments(world, key)][1:] == ["any", "priority", "cause"]


async def test_automation_never_sets_off_itself(world: World) -> None:
    closed, opened = await world.status_id("Closed"), await world.status_id("Open")
    changed = [{"kind": "changed"}, {"kind": "note"}, {"kind": "staff_reply"}]
    note = {"kind": "note", "text": "Changed"}
    first = await add_rule(
        world,
        triggers=changed,
        conditions=[{"field": "status", "operator": "is", "values": [opened]}],
        actions=[{"kind": "status", "target": closed}, note],
    )
    second = await add_rule(
        world,
        triggers=changed,
        conditions=[{"field": "status", "operator": "is", "values": [closed]}],
        actions=[{"kind": "status", "target": opened}, note],
    )
    key = await world.ticket()
    await change(world, key, status_id=opened)
    await work()
    # In order, and the second saw what the first had done.
    assert (await ticket(world, key))["status"]["name"] == "Open"
    assert [len(await runs(world, rule_id)) for rule_id in (first, second)] == [1, 1]


async def test_endless_conversations_with_a_machine_stop(world: World) -> None:
    rule_id = await add_rule(
        world,
        triggers=[{"kind": "customer_reply"}],
        actions=[{"kind": "reply", "text": "Thank you"}],
    )
    key = await world.ticket()
    for _ in range(runner.MAX_RUNS_PER_HOUR + 2):
        await comment(world, "customer", key, "I am on holiday")
        await work()
    thanks = [body for *_, body in await comments(world, key) if body == "Thank you"]
    assert len(thanks) == runner.MAX_RUNS_PER_HOUR
    latest = (await runs(world, rule_id))[0]
    assert (latest["outcome"], latest["errors"][0]["error"]) == ("failed", runner.TOO_OFTEN)


# Conditions


async def _prepare_everything(world: World) -> tuple[str, dict[str, str]]:
    [number, choice, box, when] = await set_fields(
        world,
        {"name": "People", "type": "number"},
        {"name": "System", "type": "select", "options": ["Shop", "App"]},
        {"name": "VIP", "type": "checkbox"},
        {"name": "Day", "type": "date"},
    )
    team = await add_team(world)
    rows = (await world["agent"].get("/api/v1/customer-orgs")).json()
    orgs = {org["name"]: org["id"] for org in rows}
    config = await world.config()
    key = await world.ticket(
        by="agent",
        title="Printer E-77 is on FIRE",
        description="It smells.\nPlease\nhelp!",
        requester_id=world.ids["customer"],
        assignee_id=world.ids["agent"],
        impact="high",
        custom_fields={number: 5, choice: "Shop", when: "2026-05-01"},
    )
    ids = {
        "people": number,
        "system": choice,
        "vip": box,
        "day": when,
        "team_id": team,
        "acme": orgs["Acme"],
        "other": orgs["Other"],
        "agent": world.ids["agent"],
        "agent2": world.ids["agent2"],
        "request": config["types"][0]["id"],
        "incident": config["types"][1]["id"],
        "new": await world.status_id("New"),
        "open": await world.status_id("Open"),
    }
    return key, ids


async def test_every_condition(world: World) -> None:
    key, ids = await _prepare_everything(world)
    cases: list[tuple[str, str, list[Any], bool]] = [
        ("type", "is", ["{request}"], True),
        ("type", "is", ["{incident}"], False),
        ("type", "is_not", ["{incident}"], True),
        ("status", "is", ["{open}", "{new}"], True),
        ("status", "is_not", ["{open}", "{new}"], False),
        ("category", "is", ["new"], True),
        ("category", "is", ["resolved", "closed"], False),
        ("priority", "is", ["normal"], True),
        ("priority", "is_not", ["normal"], False),
        ("impact", "is", ["high"], True),
        ("impact", "not_empty", [], True),
        ("urgency", "empty", [], True),
        ("urgency", "is_not", ["low"], True),
        ("urgency", "is", ["low"], False),
        ("assignee", "is", ["{agent}"], True),
        ("assignee", "is_not", ["{agent}"], False),
        ("assignee", "is", ["{agent2}"], False),
        ("assignee", "empty", [], False),
        ("team", "empty", [], True),
        ("team", "is", ["{team_id}"], False),
        ("customer_org", "is", ["{acme}"], True),
        ("customer_org", "is", ["{other}"], False),
        ("title", "contains", ["fire"], True),
        ("title", "contains", ["water", "printer e-77"], True),
        ("title", "contains", ["print"], False),
        ("title", "contains", [".*"], False),
        ("title", "contains_not", ["print"], True),
        ("title", "contains_not", ["fire"], False),
        ("description", "contains", ["smells"], True),
        ("description", "contains", ["please help"], True),
        ("origin", "is", ["person"], True),
        ("origin", "is", ["email", "sync"], False),
        ("custom:{people}", "is", [5], True),
        ("custom:{people}", "is", [6], False),
        ("custom:{system}", "is", ["shop"], False),
        ("custom:{system}", "is", ["App", "Shop"], True),
        ("custom:{system}", "empty", [], False),
        ("custom:{day}", "is", ["2026-05-01"], True),
        ("custom:{vip}", "is", [False], True),
        ("custom:{vip}", "is", [True], False),
        ("custom:{vip}", "is_not", [True], True),
    ]
    for field, operator, values, expected in cases:
        condition = {
            "field": field.format(**ids),
            "operator": operator,
            "values": [v.format(**ids) if isinstance(v, str) else v for v in values],
        }
        response = await world["manager"].post(
            "/api/v1/projects/SUP/automation-rules/try",
            json={"rule": rule(conditions=[condition]), "ticket": key},
        )
        if field == "custom:{system}" and values == ["shop"]:
            assert response.status_code == 422, "not one of the choices"
            continue
        assert response.status_code == 200, (condition, response.text)
        assert response.json()["matches"] is expected, (field, operator, values)


async def test_all_or_any_condition(world: World) -> None:
    conditions = [
        {"field": "priority", "operator": "is", "values": ["normal"]},
        {"field": "title", "operator": "contains", "values": ["fire"]},
    ]
    key = await world.ticket()
    for match_any, title, expected in [
        (False, "Broken", [True, False]),
        (True, "Broken", [True, False]),
        (False, "Fire", [True, True]),
    ]:
        await change(world, key, title=title)
        response = await world["manager"].post(
            "/api/v1/projects/SUP/automation-rules/try",
            json={"rule": rule(conditions=conditions, match_any=match_any), "ticket": key},
        )
        assert response.json()["conditions"] == expected
        assert response.json()["matches"] is (any if match_any else all)(expected)


async def test_conditions_decide_whether_a_rule_acts(world: World) -> None:
    rule_id = await add_rule(
        world, conditions=[{"field": "title", "operator": "contains", "values": ["fire"]}]
    )
    calm, urgent = await world.ticket(), await world.ticket(title="Fire!")
    await work()
    assert (await ticket(world, calm))["priority"] == "normal"
    assert (await ticket(world, urgent))["priority"] == "high"
    assert [run["ticket"] for run in await runs(world, rule_id)] == [urgent]


async def test_the_origin_is_known(world: World) -> None:
    for origin in ("person", "email", "sync"):
        await add_rule(
            world,
            triggers=[{"kind": "customer_reply"}, {"kind": "changed"}],
            conditions=[{"field": "origin", "operator": "is", "values": [origin]}],
            actions=[{"kind": "note", "text": origin}],
        )
    key = await world.ticket()
    async with transaction() as session:
        row = await session.scalar(select(Ticket))
        customer = await session.get(User, UUID(world.ids["customer"]))
        assert row and customer
        found = await load_ticket(session, row.id, lock=True)
        assert found
        with caused_by(session, BY_EMAIL):
            data = CommentCreate(body="Mail", visibility=Visibility.PUBLIC)
            await add_comment(session, customer, found, data)
        with caused_by(session, f"sync:{uuid7()}"):
            await update_ticket(session, customer, found, TicketUpdate(version=1, priority="low"))
    await comment(world, "customer", key)
    await work()
    notes = [body for _, kind, body in await comments(world, key) if kind == "internal"]
    assert notes == ["email", "sync", "person"]


# Actions, and failing ones


async def test_fields_are_set_and_emptied(world: World) -> None:
    [field, other] = await set_fields(
        world, {"name": "Cause", "type": "text"}, {"name": "People", "type": "number"}
    )
    await add_rule(
        world,
        triggers=[{"kind": "changed", "field": "priority"}],
        actions=[
            {"kind": "field", "target": field, "value": "Unknown"},
            {"kind": "field", "target": other, "value": None},
            {"kind": "assignee", "target": None},
        ],
    )
    key = await world.ticket(by="agent", custom_fields={other: 3}, assignee_id=world.ids["agent"])
    await change(world, key, priority="low")
    await work()
    found = await ticket(world, key)
    assert found["custom_fields"] == {field: "Unknown"}
    assert found["assignee"] is None


async def test_emails_go_to_people_who_can_open_the_ticket(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str, str, str]] = []

    async def queue_email(
        _: AsyncSession, recipient: User, subject: str, body: str, *, ticket: Ticket
    ) -> None:
        sent.append((recipient.name, subject, body, ticket.key))

    monkeypatch.setattr(runner, "queue_email", queue_email)
    # `ops` works in another project only.
    team = await add_team(world, "agent", "ops", "agent2")
    async with transaction() as session:
        await session.execute(update(User).where(User.name == "agent2").values(is_active=False))
    email = {"subject": "{{ticket.title}}", "text": "About {{ticket.title}}"}
    rule_id = await add_rule(
        world,
        actions=[
            {"kind": "email_team", "target": team} | email,
            {"kind": "email_assignee"} | email,
        ],
    )
    first = await world.ticket(title="a *b*\nc")
    await work()
    # The subject is plain text, and the body Markdown.
    assert sent == [("agent", "a *b* c", r"About a \*b\* c", first)]
    sent.clear()
    await world.ticket(by="agent", assignee_id=world.ids["manager"])
    await work()
    assert [name for name, *_ in sent] == ["agent", "manager"]
    assert {run["outcome"] for run in await runs(world, rule_id)} == {"done"}


async def test_one_failing_action_does_not_stop_the_others(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened, waiting = await world.status_id("Open"), await world.status_id("Waiting")
    rule_id = await add_rule(
        world,
        actions=[
            {"kind": "note", "text": "before"},
            {"kind": "status", "target": waiting},
            {"kind": "note", "text": "crash"},
            {"kind": "status", "target": opened},
            {"kind": "note", "text": "after"},
        ],
    )
    real = runner._perform

    async def perform(session: AsyncSession, robot: User, ticket: Ticket, action: Any) -> Any:
        result = await real(session, robot, ticket, action)
        if action.target == UUID(waiting):
            # As if it was deleted at this moment, after something had been changed already.
            raise HTTPException(422, "no such status in this project")
        if action.text == "crash":
            raise RuntimeError("boom")
        return result

    monkeypatch.setattr(runner, "_perform", perform)
    key = await world.ticket()
    await work()
    found = await ticket(world, key)
    assert found["status"]["name"] == "Open"
    assert [body for *_, body in await comments(world, key)] == ["before", "after"]
    history = (await world["agent"].get(f"{TICKETS}/{key}/history")).json()
    assert len(history) == 2, "the failed change left nothing behind"
    [run] = await runs(world, rule_id)
    assert run["outcome"] == "partly"
    assert run["errors"] == [
        {"action": 1, "error": "no such status in this project"},
        {"action": 2, "error": "unexpected error"},
    ]


async def test_a_rule_that_keeps_failing_is_marked(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_id = await add_rule(world)
    healthy = await add_rule(world, actions=[{"kind": "note", "text": "Hi"}])
    real = runner._change

    async def fail(*_: object) -> None:
        raise HTTPException(422, "no")

    monkeypatch.setattr(runner, "_change", fail)
    for _ in range(2):
        await world.ticket()
    await work()
    assert not (await read_rule(world, rule_id))["is_failing"]
    await world.ticket()
    await work()
    assert (await read_rule(world, rule_id))["is_failing"]
    assert not (await read_rule(world, healthy))["is_failing"]

    # Saving it gives it a new chance.
    url = f"/api/v1/automation-rules/{rule_id}"
    saved = await world["manager"].put(url, json=rule())
    assert saved.json()["is_failing"] is False
    for _ in range(3):
        await world.ticket()
    await work()
    assert (await read_rule(world, rule_id))["is_failing"]
    monkeypatch.setattr(runner, "_change", real)
    await world.ticket()
    await work()
    assert not (await read_rule(world, rule_id))["is_failing"], "it works again"


# Jobs


async def test_a_job_that_runs_again_does_nothing(world: World) -> None:
    rule_id = await add_rule(world, actions=[{"kind": "note", "text": "Once"}])
    key = await world.ticket()
    async with transaction() as session:
        pending_id = str(await session.scalar(select(PendingRun.id)))
    await tasks.run_rules(pending_id)
    # A second time later, and two at the same time.
    await tasks.run_rules(pending_id)
    await world.ticket()
    async with transaction() as session:
        pending_id = str(await session.scalar(select(PendingRun.id)))
    await asyncio.gather(*(tasks.run_rules(pending_id) for _ in range(3)))
    assert len(await comments(world, key)) == 1
    assert len(await runs(world, rule_id)) == 2


async def test_database_trouble_undoes_everything_and_is_tried_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_id = await add_rule(world, actions=[{"kind": "note", "text": "First"}, HIGH])
    key = await world.ticket()
    real = runner._change

    async def deadlock(*_: object) -> None:
        raise OperationalError("UPDATE", {}, DeadlockDetected("deadlock"))

    monkeypatch.setattr(runner, "_change", deadlock)
    async with transaction() as session:
        pending_id = str(await session.scalar(select(PendingRun.id)))
    with pytest.raises(OperationalError):
        await tasks.run_rules(pending_id)
    assert await comments(world, key) == []
    assert await queued() == 1
    monkeypatch.setattr(runner, "_change", real)
    await tasks.run_rules(pending_id)
    assert len(await comments(world, key)) == 1
    assert [run["outcome"] for run in await runs(world, rule_id)] == ["done"]


async def test_a_person_and_a_rule_at_the_same_time(world: World) -> None:
    await add_rule(world, actions=[HIGH, {"kind": "note", "text": "Rule"}])
    key = await world.ticket()
    async with transaction() as session:
        pending_id = str(await session.scalar(select(PendingRun.id)))
    await asyncio.gather(
        tasks.run_rules(pending_id),
        *(comment(world, "agent", key, str(number)) for number in range(5)),
    )
    assert (await ticket(world, key))["priority"] == "high"
    assert len(await comments(world, key)) == 6


async def test_old_runs_are_deleted(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "DELETE_BATCH", 2)
    rule_id = await add_rule(world)
    for _ in range(6):
        await world.ticket()
    await work()
    async with transaction() as session:
        old = select(RuleRun.id).order_by(RuleRun.id).limit(5)
        before = datetime.now(UTC) - timedelta(days=31)
        await session.execute(update(RuleRun).where(RuleRun.id.in_(old)).values(created_at=before))
    await tasks.delete_old_runs(0)
    assert len(await runs(world, rule_id)) == 1


# Rules that use something that is gone


async def _delete_status(world: World, name: str) -> None:
    workflow = (await world.config())["workflow"]
    kept = [status for status in workflow["statuses"] if status["name"] != name]
    body = {
        "restrict_transitions": False,
        "statuses": [{k: s[k] for k in ("id", "name", "category")} for s in kept],
    }
    response = await world["manager"].put("/api/v1/projects/SUP/workflow", json=body)
    assert response.status_code == 200, response.text


async def _delete_type(world: World, name: str) -> None:
    types = [row for row in (await world.config())["types"] if row["name"] != name]
    response = await world["manager"].put("/api/v1/projects/SUP/types", json={"types": types})
    assert response.status_code == 200


async def _delete_fields(world: World, _: str) -> None:
    await set_fields(world)


async def _delete_team(_: World, __: str) -> None:
    async with transaction() as session:
        await session.delete(await session.scalar(select(Team)))


async def _deactivate(_: World, name: str) -> None:
    async with transaction() as session:
        await session.execute(update(User).where(User.name == name).values(is_active=False))


@pytest.mark.parametrize(
    ("remove", "name", "part", "item"),
    [
        (_delete_status, "Waiting", "actions", {"kind": "status", "target": "Waiting"}),
        (
            _delete_status,
            "Waiting",
            "conditions",
            {"field": "status", "operator": "is_not", "values": ["Waiting"]},
        ),
        (_delete_type, "Incident", "actions", {"kind": "type", "target": "Incident"}),
        (
            _delete_type,
            "Incident",
            "conditions",
            {"field": "type", "operator": "is_not", "values": ["Incident"]},
        ),
        (_delete_fields, "", "actions", {"kind": "field", "target": "Field", "value": "A"}),
        (_delete_fields, "", "conditions", {"field": "custom:Field", "operator": "empty"}),
        (_delete_fields, "", "triggers", {"kind": "changed", "field": "custom:Field"}),
        (_delete_team, "", "actions", {"kind": "team", "target": "Team"}),
        (
            _delete_team,
            "",
            "actions",
            {"kind": "email_team", "target": "Team", "subject": "a", "text": "b"},
        ),
        (_deactivate, "agent2", "actions", {"kind": "assignee", "target": "agent2"}),
    ],
)
async def test_a_broken_rule_is_shown_and_skipped_as_a_whole(
    world: World,
    remove: Callable[[World, str], Awaitable[None]],
    name: str,
    part: str,
    item: dict[str, Any],
) -> None:
    [field] = await set_fields(world, {"name": "Field", "type": "select", "options": ["A", "B"]})
    ids = {
        "Waiting": await world.status_id("Waiting"),
        "Incident": (await world.config())["types"][1]["id"],
        "Field": field,
        "custom:Field": f"custom:{field}",
        "Team": await add_team(world),
        "agent2": world.ids["agent2"],
    }

    def insert_ids(value: Any) -> Any:
        if isinstance(value, list):
            return [insert_ids(entry) for entry in value]
        return ids.get(value, value) if isinstance(value, str) else value

    item = {key: insert_ids(value) for key, value in item.items()}
    note = {"kind": "note", "text": "Hi"}
    parts: dict[str, Any] = {"triggers": [CREATED], "conditions": [], "actions": [note]}
    parts[part] = [*parts[part], item]
    rule_id = await add_rule(world, **parts)
    after = await add_rule(world, actions=[HIGH])
    assert (await read_rule(world, rule_id))["problems"] == []

    await remove(world, name)
    expected = [{"part": part, "index": len(parts[part]) - 1}]
    assert (await read_rule(world, rule_id))["problems"] == expected
    key = await world.ticket()
    await work()
    assert await comments(world, key) == [], "nothing of it may happen"
    assert (await ticket(world, key))["priority"] == "high", "the next rule still works"
    assert await runs(world, rule_id) == []
    assert len(await runs(world, after)) == 1

    # It can be switched on and off, but only saved when it is correct.
    url = f"/api/v1/automation-rules/{rule_id}"
    off = await world["manager"].put(f"{url}/enabled", json={"is_enabled": False})
    assert (off.status_code, off.json()["is_enabled"]) == (200, False)
    assert (await world["manager"].put(url, json=rule(**parts))).status_code == 422
    parts[part].pop()
    fixed = await world["manager"].put(url, json=rule(**parts))
    assert fixed.json()["problems"] == []


async def test_a_choice_that_was_removed_breaks_a_rule(world: World) -> None:
    field = {"name": "System", "type": "select", "options": ["A", "B"]}
    [field_id] = await set_fields(world, field)
    rule_id = await add_rule(
        world,
        conditions=[{"field": f"custom:{field_id}", "operator": "is", "values": ["B"]}],
        actions=[{"kind": "field", "target": field_id, "value": "A"}],
    )
    await set_fields(world, field | {"id": field_id, "options": ["B"]})
    assert (await read_rule(world, rule_id))["problems"] == [{"part": "actions", "index": 0}]
    await set_fields(world, field | {"id": field_id, "required": True})
    assert (await read_rule(world, rule_id))["problems"] == []
    empty = [{"kind": "field", "target": field_id, "value": None}]
    url = "/api/v1/projects/SUP/automation-rules"
    assert (await world["manager"].post(url, json=rule(actions=empty))).status_code == 422


# Time


async def pass_time(hours: float) -> None:
    """Move everything into the past instead."""
    ago = text(f"interval '{hours} hours'")
    async with transaction() as session:
        await session.execute(
            update(Ticket).values(
                category_since=Ticket.category_since - ago,
                last_activity_at=Ticket.last_activity_at - ago,
                updated_at=Ticket.updated_at - ago,
            )
        )
        await session.execute(update(Rule).values(checked_until=Rule.checked_until - ago))
        await session.execute(update(RuleRun).values(created_at=RuleRun.created_at - ago))


async def check_times() -> None:
    await tasks.check_times(0)
    await work()


async def test_a_status_for_some_hours(world: World) -> None:
    rule_id = await add_rule(
        world,
        triggers=[{"kind": "in_category", "category": "resolved", "hours": 24}],
        actions=[{"kind": "status", "target": await world.status_id("Closed")}],
    )
    key, other = await world.ticket(), await world.ticket()
    await world.set_status(key, "Resolved")
    await check_times()
    await pass_time(23)
    # Other changes do not matter, and neither does time in another category.
    await change(world, key, priority="low")
    await check_times()
    assert (await ticket(world, key))["status"]["name"] == "Resolved"
    await pass_time(2)
    await check_times()
    assert (await ticket(world, key))["status"]["name"] == "Closed"
    assert (await ticket(world, other))["status"]["name"] == "New"
    [run] = await runs(world, rule_id)
    assert (run["ticket"], run["event"]) == (key, "in_category")


async def test_once_each_time_a_ticket_enters_the_state(world: World) -> None:
    rule_id = await add_rule(
        world,
        triggers=[{"kind": "in_category", "category": "waiting", "hours": 10}],
        actions=[{"kind": "reply", "text": "Are you still there?"}],
    )
    key = await world.ticket()
    await world.set_status(key, "Waiting")
    for _ in range(3):
        await pass_time(11)
        await check_times()
    assert len(await runs(world, rule_id)) == 1
    await comment(world, "customer", key)  # opens it again
    await pass_time(11)
    await check_times()
    assert len(await runs(world, rule_id)) == 1
    await world.set_status(key, "Waiting")
    await pass_time(11)
    await check_times()
    assert len(await runs(world, rule_id)) == 2


async def test_no_update_for_some_hours(world: World) -> None:
    reminders = [
        await add_rule(
            world,
            triggers=[{"kind": "no_update", "hours": 48}],
            actions=[{"kind": "note", "text": "Nothing has happened"}],
        )
        for _ in range(2)
    ]
    key, busy, done = [await world.ticket() for _ in range(3)]
    await world.set_status(done, "Resolved")
    await pass_time(40)
    await comment(world, "agent", busy, kind="internal")
    await pass_time(9)
    await check_times()
    for rule_id in reminders:
        # The note of the first rule is no update for the second.
        assert [run["ticket"] for run in await runs(world, rule_id)] == [key]
    for _ in range(3):
        await pass_time(49)
        await check_times()
    for rule_id in reminders:
        # Neither does its own note make a rule act again.
        assert {run["ticket"] for run in await runs(world, rule_id)} == {key, busy}
        assert len(await runs(world, rule_id)) == 2
    await comment(world, "customer", key)
    await pass_time(49)
    await check_times()
    assert (await runs(world, reminders[0]))[0]["ticket"] == key


async def test_a_rule_leaves_alone_what_was_old_when_it_was_switched_on(world: World) -> None:
    old, young = await world.ticket(), await world.ticket()
    await pass_time(30)
    await comment(world, "agent", young)
    trigger = {"kind": "no_update", "hours": 24}
    rule_id = await add_rule(world, triggers=[trigger])
    await pass_time(25)
    await check_times()
    assert [run["ticket"] for run in await runs(world, rule_id)] == [young]

    url = f"/api/v1/automation-rules/{rule_id}"
    await world["manager"].put(f"{url}/enabled", json={"is_enabled": False})
    await comment(world, "agent", old)
    await pass_time(25)
    await check_times()
    await world["manager"].put(f"{url}/enabled", json={"is_enabled": True})
    await check_times()
    assert len(await runs(world, rule_id)) == 1

    # Another time starts afresh, but another name does not.
    await comment(world, "agent", old)
    await pass_time(23)
    await world["manager"].put(url, json=rule(triggers=[trigger], name="New name"))
    await pass_time(2)
    await world["manager"].put(url, json=rule(triggers=[trigger], name="Newer name"))
    await check_times()
    assert len(await runs(world, rule_id)) == 2


async def test_a_ticket_that_moved_on_before_the_job_ran(world: World) -> None:
    rule_id = await add_rule(
        world, triggers=[{"kind": "in_category", "category": "waiting", "hours": 10}]
    )
    key = await world.ticket()
    await world.set_status(key, "Waiting")
    await pass_time(11)
    await tasks.check_times(0)
    assert await queued() == 1
    await world.set_status(key, "Open")
    await world.set_status(key, "Waiting")  # a new period
    await work()
    assert await runs(world, rule_id) == []


async def test_times_are_checked_in_batches_and_never_twice(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(timed, "BATCH_SIZE", 2)
    rule_id = await add_rule(world, triggers=[{"kind": "no_update", "hours": 1}])
    for _ in range(7):
        await world.ticket()
    async with transaction() as session:
        # Three at exactly the same moment, as after an import.
        first = select(Ticket.id).order_by(Ticket.number).offset(1).limit(3)
        moment = await session.scalar(select(func.min(Ticket.last_activity_at)))
        await session.execute(
            update(Ticket).where(Ticket.id.in_(first)).values(last_activity_at=moment)
        )
    await pass_time(2)
    await asyncio.gather(*(timed.queue_due() for _ in range(3)))
    assert await queued() == 7
    await work()
    await check_times()
    assert len(await runs(world, rule_id)) == 7


async def test_conditions_apply_to_timed_rules_too(world: World) -> None:
    low = {"field": "priority", "operator": "is", "values": ["low"]}
    rule_id = await add_rule(world, triggers=[{"kind": "no_update", "hours": 1}], conditions=[low])
    await world.ticket()
    match = await world.ticket(by="agent", priority="low")
    await pass_time(2)
    await check_times()
    assert [run["ticket"] for run in await runs(world, rule_id)] == [match]


# Trying


async def test_trying_a_rule_changes_nothing(world: World) -> None:
    await add_rule(world, triggers=[{"kind": "changed"}, {"kind": "note"}])
    key = await world.ticket(title="[a](https://b.example)")
    before = await ticket(world, key)
    body = {
        "rule": rule(
            is_enabled=False,
            actions=[
                HIGH,
                {"kind": "reply", "text": "About {{ticket.title}}"},
                {"kind": "email_assignee", "subject": "{{ticket.key}}", "text": "{{team.name}}x"},
            ],
        ),
        "ticket": key.lower(),
    }
    url = "/api/v1/projects/SUP/automation-rules/try"
    response = await world["manager"].post(url, json=body)
    assert response.json() == {
        "matches": True,
        "conditions": [],
        "actions": [
            {"error": None, "subject": None, "text": None},
            {
                "error": None,
                "subject": None,
                "text": "About \\[a\\](https:/⁠/b.example)",
            },
            {"error": None, "subject": key, "text": "x"},
        ],
    }
    assert await ticket(world, key) == before
    assert await comments(world, key) == []
    assert len((await world["agent"].get(f"{TICKETS}/{key}/history")).json()) == 1
    assert await queued() == 0, "other rules are not set off either"
    async with transaction() as session:
        count = await session.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
        assert count == 0

    body["rule"]["conditions"] = [{"field": "title", "operator": "contains", "values": ["x"]}]  # type: ignore[index]
    assert (await world["manager"].post(url, json=body)).json() == {
        "matches": False,
        "conditions": [False],
        "actions": [],
    }


async def test_trying_shows_what_would_fail(world: World) -> None:
    key = await world.ticket()
    body = {
        "rule": rule(actions=[{"kind": "reply", "text": "{{team.name}}"}, HIGH]),
        "ticket": key,
    }
    url = "/api/v1/projects/SUP/automation-rules/try"
    actions = (await world["manager"].post(url, json=body)).json()["actions"]
    assert [action["error"] for action in actions] == ["the text is empty or too long", None]
    assert (await ticket(world, key))["priority"] == "normal"


# Managing


@pytest.mark.parametrize(
    "values",
    [
        {"triggers": []},
        {"actions": []},
        {"name": " "},
        {"triggers": [{"kind": "in_category", "hours": 5}]},
        {"triggers": [{"kind": "no_update"}]},
        {"triggers": [{"kind": "no_update", "hours": 0}]},
        {"triggers": [{"kind": "created", "hours": 5}]},
        {"triggers": [{"kind": "created", "field": "status"}]},
        {"triggers": [{"kind": "changed", "field": "version"}]},
        {"triggers": [{"kind": "changed", "field": f"custom:{NOBODY}"}]},
        {"triggers": [{"kind": "no_update", "hours": 1}, {"kind": "no_update", "hours": 2}]},
        {"conditions": [{"field": "status", "operator": "contains", "values": ["a"]}]},
        {"conditions": [{"field": "status", "operator": "is", "values": ["New"]}]},
        {"conditions": [{"field": "status", "operator": "is", "values": [NOBODY]}]},
        {"conditions": [{"field": "customer_org", "operator": "is", "values": [NOBODY]}]},
        {"conditions": [{"field": "priority", "operator": "is", "values": []}]},
        {"conditions": [{"field": "priority", "operator": "is", "values": ["huge"]}]},
        {"conditions": [{"field": "priority", "operator": "empty"}]},
        {"conditions": [{"field": "title", "operator": "contains", "values": [" "]}]},
        {"conditions": [{"field": "title", "operator": "contains", "values": [5]}]},
        {"conditions": [{"field": "password_hash", "operator": "is", "values": ["a"]}]},
        {"actions": [{"kind": "status"}]},
        {"actions": [{"kind": "status", "target": NOBODY}]},
        {"actions": [{"kind": "assignee", "target": "customer"}]},
        {"actions": [{"kind": "assignee", "target": "ops"}]},
        {"actions": [{"kind": "priority", "value": "huge"}]},
        {"actions": [{"kind": "note"}]},
        {"actions": [{"kind": "note", "text": " "}]},
        {"actions": [{"kind": "note", "text": "{{ticket.secret}}"}]},
        {"actions": [{"kind": "note", "text": "{{ticket.key}} {{ticket"}]},
        {"actions": [{"kind": "note", "text": "a", "target": NOBODY}]},
        {"actions": [{"kind": "email_assignee", "text": "a"}]},
        {"actions": [{"kind": "email_assignee", "text": "a", "subject": "{{x}}"}]},
        {"actions": [{"kind": "field", "target": NOBODY, "value": "a"}]},
    ],
)
async def test_invalid_rules_are_refused(world: World, values: dict[str, Any]) -> None:
    for action in values.get("actions", []):
        action["target"] = world.ids.get(action.get("target"), action.get("target"))
    url = "/api/v1/projects/SUP/automation-rules"
    response = await world["manager"].post(url, json=rule(**values))
    assert response.status_code == 422, response.text


async def test_rules_belong_to_a_project(world: World) -> None:
    """A status of another project is as unknown as one that does not exist."""
    status = await world.status_id("Open", "OPS")
    url = "/api/v1/projects/SUP/automation-rules"
    actions = [{"kind": "status", "target": status}]
    assert (await world["manager"].post(url, json=rule(actions=actions))).status_code == 422
    foreign = await world.ticket(by="agent", project="OPS")
    trial = {"rule": rule(), "ticket": foreign}
    assert (await world["manager"].post(f"{url}/try", json=trial)).status_code == 404


async def test_order(world: World) -> None:
    first = await add_rule(world, name="A", actions=[{"kind": "note", "text": "A"}])
    second = await add_rule(world, name="B", actions=[{"kind": "note", "text": "B"}])
    url = "/api/v1/projects/SUP/automation-rules"
    moved = await world["manager"].put(f"{url}/order", json={"ids": [second, first]})
    assert [item["name"] for item in moved.json()] == ["B", "A"]
    key = await world.ticket()
    await work()
    assert [body for *_, body in await comments(world, key)] == ["B", "A"]
    for ids in ([first], [first, first], [first, second, NOBODY]):
        response = await world["manager"].put(f"{url}/order", json={"ids": ids})
        assert response.status_code == 409
    third = await add_rule(world, name="C")
    names = [item["name"] for item in (await world["manager"].get(url)).json()]
    assert names == ["B", "A", "C"]
    assert (await world["manager"].delete(f"/api/v1/automation-rules/{third}")).status_code == 204
    assert (await world["manager"].delete(f"/api/v1/automation-rules/{second}")).status_code == 204
    assert len((await world["manager"].get(url)).json()) == 1


async def test_limited_managers_only_reach_rules_of_their_projects(world: World) -> None:
    hidden, own = await add_rule(world), await add_rule(world, project="OPS")
    manager = world["ops_manager"]
    body = {"rule": rule(), "ticket": await world.ticket()}
    sup, ops = (f"/api/v1/projects/{key}/automation-rules" for key in ("SUP", "OPS"))
    answers = {
        url: [
            await manager.get(url),
            await manager.put(f"{url}/order", json={"ids": [id_]}),
            await manager.get(f"/api/v1/automation-rules/{id_}/runs"),
            await manager.put(f"/api/v1/automation-rules/{id_}", json=rule()),
            await manager.put(
                f"/api/v1/automation-rules/{id_}/enabled", json={"is_enabled": False}
            ),
            await manager.delete(f"/api/v1/automation-rules/{id_}"),
        ]
        for url, id_ in ((sup, hidden), (ops, own))
    }
    assert {response.status_code for response in answers[sup]} == {404}
    assert {response.status_code for response in answers[ops]} == {200, 204}
    assert (await manager.post(sup, json=rule())).status_code == 404
    assert (await manager.post(f"{sup}/try", json=body)).status_code == 404
    # A ticket of another project cannot be looked at through a rule either.
    assert (await manager.post(f"{ops}/try", json=body)).status_code == 404
    assert (await read_rule(world, hidden))["is_enabled"]


async def test_the_time_of_a_status_is_kept(world: World) -> None:
    key = await world.ticket()

    async def times() -> tuple[datetime, datetime]:
        async with transaction() as session:
            row = await session.execute(select(Ticket.category_since, Ticket.last_activity_at))
            since, active = row.one()
            return since, active

    created = await times()
    await change(world, key, priority="low")
    changed = await times()
    assert changed[0] == created[0]
    assert changed[1] > created[1]
    await comment(world, "agent", key)
    assert (await times())[1] > changed[1]
    await world.set_status(key, "Open")
    assert (await times())[0] > created[0]
    async with transaction() as session:
        assert await session.scalar(select(func.count()).select_from(Comment)) == 1
