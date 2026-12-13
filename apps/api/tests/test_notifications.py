"""Who is told what, when, how often, and at what cost."""

import asyncio
import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import World
from supportapp.core.db import get_engine, transaction
from supportapp.core.events import EventBus, publish, publish_to
from supportapp.core.jobs import job_app
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.service import system_user
from supportapp.modules.notifications import delivery, service
from supportapp.modules.notifications.models import Follower, Notification, NotificationKind
from supportapp.modules.notifications.tasks import delete_old, deliver, warn_about_due_times
from supportapp.modules.tickets import router as ticket_router
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.activity import BY_AUTOMATION, caused_by
from supportapp.modules.tickets.models import Metric, SlaTimer, Ticket, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, update_ticket
from test_mentions import counted, make_staff, token, write

API = "/api/v1"
type Emails = list[tuple[str, str, str]]


@pytest.fixture(autouse=True)
def emails(monkeypatch: pytest.MonkeyPatch) -> Emails:
    """Recipient, subject and body of everything that would be sent."""
    sent: Emails = []

    async def record(
        _: AsyncSession, recipient: User, subject: str, body: str, *, ticket: Ticket | None = None
    ) -> None:
        assert ticket is not None
        assert ticket.project.key in ("SUP", "OPS")
        sent.append((recipient.name, subject, body))

    monkeypatch.setattr("supportapp.modules.email.outbox.queue_email", record)
    return sent


async def jobs() -> list[dict[str, Any]]:
    async with transaction() as session:
        rows = await session.scalars(
            text(
                "SELECT args FROM procrastinate_jobs WHERE task_name = 'notifications.deliver'"
                " AND status <> 'succeeded' ORDER BY id"
            )
        )
        return list(rows)


async def run_jobs() -> None:
    async with job_app.open_async():
        await job_app.run_worker_async(wait=False, install_signal_handlers=False)
    assert await jobs() == []


async def listed(world: World, name: str) -> list[dict[str, Any]]:
    response = await world[name].get(f"{API}/notifications")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def news(world: World, name: str) -> list[str]:
    """Kinds of the person's notifications, the latest first, after all jobs have run."""
    await run_jobs()
    return [item["kind"] for item in await listed(world, name)]


async def unread(world: World, name: str) -> int:
    count: int = (await world[name].get(f"{API}/notifications/unread")).json()["unread"]
    return count


async def change(world: World, key: str, by: str = "agent", **fields: object) -> None:
    url = f"{API}/tickets/{key}"
    version = (await world[by].get(url)).json()["version"]
    response = await world[by].patch(url, json={"version": version, **fields})
    assert response.status_code == 200, response.text


async def following(world: World, key: str, name: str) -> bool:
    result: bool = (await world[name].get(f"{API}/tickets/{key}/following")).json()["following"]
    return result


# What people hear of


async def test_a_mention_is_told_in_the_application_and_by_email(
    world: World, emails: Emails
) -> None:
    key = await world.ticket(title="Broken *thing*")
    body = f"Can you look, {token(world.ids['agent2'])}?"
    await write(world, key, body, visibility="internal")
    assert await unread(world, "agent2") == 0
    assert await news(world, "agent2") == ["mentioned"]
    item = (await listed(world, "agent2"))[0]
    comment = (await world["agent"].get(f"{API}/tickets/{key}/comments")).json()[0]
    assert item | {"id": "", "created_at": ""} == {
        "id": "",
        "kind": "mentioned",
        "actor": "agent",
        "ticket_key": key,
        "ticket_title": "Broken *thing*",
        "comment_id": comment["id"],
        "created_at": "",
        "is_read": False,
    }
    assert await unread(world, "agent2") == 1
    assert emails == [
        (
            "agent2",
            f"agent mentioned you: Broken *thing* ({key})",
            "agent mentioned you: **Broken \\*thing\\***\n\nCan you look, @agent2?\n\n"
            f"[{key}](http://localhost:8080/agent/tickets/{key}#comment-{comment['id']})",
        )
    ]
    for other in ("agent", "manager", "customer"):
        assert await listed(world, other) == []


async def test_assignees_and_followers_hear_of_comments(world: World, emails: Emails) -> None:
    key = await world.ticket()
    await change(world, key, "manager", assignee_id=world.ids["agent"])
    assert await news(world, "agent") == ["assigned"]
    assert [(who, what.split(":")[0]) for who, what, _ in emails] == [
        ("agent", "manager assigned this ticket to you")
    ]
    emails.clear()

    await world["agent2"].put(f"{API}/tickets/{key}/following", json={"following": True})
    await write(world, key, "Hello?", by="customer")
    assert await news(world, "agent") == ["commented", "assigned"]
    assert await news(world, "agent2") == ["commented"]
    assert await news(world, "manager") == []

    await world["agent2"].put(f"{API}/tickets/{key}/following", json={"following": False})
    await write(world, key, "A note", by="manager", visibility="internal")
    assert await news(world, "agent") == ["commented", "commented", "assigned"]
    assert await news(world, "agent2") == ["commented"]
    assert await news(world, "customer") == []
    assert emails == []  # Comments are not sent by email unless someone wants that.


async def test_nobody_hears_of_what_they_did(world: World, emails: Emails) -> None:
    key = await world.ticket("agent", assignee_id=world.ids["agent"])
    await write(world, key, f"Note to myself: {token(world.ids['agent'])}")
    await change(world, key, assignee_id=None)
    await change(world, key, assignee_id=world.ids["agent"])
    assert await news(world, "agent") == []
    assert emails == []


async def test_people_hear_of_a_ticket_that_is_created_for_them(world: World) -> None:
    await world.ticket("manager", assignee_id=world.ids["agent"])
    assert await news(world, "agent") == ["assigned"]


async def test_changes_that_concern_nobody_queue_no_job(world: World) -> None:
    key = await world.ticket()
    await change(world, key, priority="high", title="Other")
    assert await jobs() == []


async def test_teams_hear_of_tickets_if_they_want_to(world: World) -> None:
    team = (await world["manager"].post(f"{API}/teams", json={"name": "Core"})).json()
    members = [world.ids[name] for name in ("agent", "agent2", "ops")]
    await world["manager"].patch(f"{API}/teams/{team['id']}", json={"member_ids": members})
    wanted = [{"kind": "team_assigned", "in_app": True, "email": False}]
    for name in ("agent", "ops", "manager"):
        await world[name].put(f"{API}/notification-settings", json=wanted)
    await world.ticket("manager", team_id=team["id"])
    key = await world.ticket()
    await change(world, key, "manager", team_id=team["id"])
    assert await news(world, "agent") == ["team_assigned", "team_assigned"]
    # Not asked for; cannot see the project; not a member.
    for name in ("agent2", "ops", "manager"):
        assert await listed(world, name) == []


async def test_customers_only_hear_of_mentions(world: World, emails: Emails) -> None:
    key = await world.ticket()
    await write(world, key, "An answer", by="agent")
    assert await news(world, "customer") == []
    people = f"{token(world.ids['customer'])} {token(world.ids['colleague'])}"
    await write(world, key, people, by="agent")
    assert await news(world, "customer") == ["mentioned"]
    assert await news(world, "colleague") == ["mentioned"]
    # The requester gets every public reply by email already.
    assert [who for who, *_ in emails] == ["colleague"]
    assert f"http://localhost:8080/portal/requests/{key}#comment-" in emails[0][2]
    async with transaction() as session:
        followers = list(await session.scalars(select(Follower.user_id)))
        assert followers == [UUID(world.ids["agent"])]


async def test_someone_who_lost_access_is_not_told(world: World, emails: Emails) -> None:
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]), visibility="internal")
    await write(world, key, token(world.ids["colleague"]))
    await world["admin"].put(
        f"{API}/users/{world.ids['agent2']}/project-access",
        json={"all_projects": False, "projects": ["OPS"]},
    )
    await world["admin"].patch(f"{API}/projects/SUP", json={"customer_visible": False})
    assert await news(world, "agent2") == []
    assert await news(world, "colleague") == []
    assert emails == []
    async with transaction() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


async def test_what_was_told_disappears_with_the_access(world: World) -> None:
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]), visibility="internal")
    await change(world, key, assignee_id=world.ids["agent2"])
    assert await news(world, "agent2") == ["assigned", "mentioned"]
    # As a customer of this organisation, they still see the ticket, but not the note.
    async with transaction() as session:
        customer = await session.get(User, UUID(world.ids["customer"]))
        assert customer is not None
        await session.execute(
            update(User)
            .where(User.id == UUID(world.ids["agent2"]))
            .values(role=Role.CUSTOMER, customer_org_id=customer.customer_org_id)
        )
    assert await listed(world, "agent2") == []
    assert await unread(world, "agent2") == 0


async def test_a_replaced_assignee_is_not_told(world: World) -> None:
    key = await world.ticket()
    await change(world, key, assignee_id=world.ids["agent2"])
    await change(world, key, assignee_id=world.ids["manager"])
    assert await news(world, "agent2") == []
    assert await news(world, "manager") == ["assigned"]


async def test_things_that_happen_at_once_are_told_once(world: World, emails: Emails) -> None:
    key = await world.ticket()
    other = await world.ticket()
    async with transaction() as session:
        robot = await system_user(session, "automation", "Automation")
        agent2 = UUID(world.ids["agent2"])
        for name in (key, other):
            ticket = await get_ticket(session, robot, name, lock=True)
            with caused_by(session, BY_AUTOMATION):
                note = CommentCreate(body="Plain", visibility=Visibility.INTERNAL)
                await add_comment(session, robot, ticket, note)
                assign = TicketUpdate(version=1, assignee_id=agent2)
                await update_ticket(session, robot, ticket, assign)
                if name == key:
                    note.body = f"Look, {token(str(agent2))}"
                    await add_comment(session, robot, ticket, note)
    assert [len(job["events"]) for job in await jobs()] == [3, 2]
    assert sorted(await news(world, "agent2")) == ["assigned", "mentioned"]
    assert sorted(subject.split(":")[0] for _, subject, _ in emails) == [
        "Automation assigned this ticket to you",
        "Automation mentioned you",
    ]


async def test_a_savepoint_that_is_rolled_back_tells_nobody(world: World) -> None:
    key = await world.ticket()
    async with transaction() as session:
        agent = await session.get(User, UUID(world.ids["agent"]))
        assert agent is not None
        ticket = await get_ticket(session, agent, key, lock=True)
        data = CommentCreate(body=token(world.ids["manager"]), visibility=Visibility.INTERNAL)
        savepoint = await session.begin_nested()
        await add_comment(session, agent, ticket, data)
        await savepoint.rollback()
        ticket = await get_ticket(session, agent, key, lock=True)
        data.body = token(world.ids["agent2"])
        await add_comment(session, agent, ticket, data)
    assert await news(world, "agent2") == ["mentioned"]
    assert await news(world, "manager") == []


async def test_every_transaction_of_a_session_has_its_own_job(world: World) -> None:
    key = await world.ticket()
    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        for _ in range(2):
            agent = await session.get(User, UUID(world.ids["agent"]))
            assert agent is not None
            ticket = await get_ticket(session, agent, key, lock=True)
            data = CommentCreate(body=token(world.ids["agent2"]), visibility=Visibility.INTERNAL)
            await add_comment(session, agent, ticket, data)
            await session.commit()
    assert len(await jobs()) == 2


async def test_running_a_job_twice_changes_nothing(world: World, emails: Emails) -> None:
    key = await world.ticket()
    # One only wants email, so nothing is listed that would show it was sent.
    wanted = [
        {"kind": "mentioned", "in_app": False, "email": True},
        {"kind": "commented", "in_app": False, "email": False},
    ]
    await world["manager"].put(f"{API}/notification-settings", json=wanted)
    await write(world, key, f"{token(world.ids['agent2'])} {token(world.ids['manager'])}")
    (job,) = await jobs()
    await deliver(**job)
    # Even if they choose something else in between.
    await world["agent2"].put(
        f"{API}/notification-settings",
        json=[
            {"kind": "mentioned", "in_app": False, "email": False},
            {"kind": "commented", "in_app": True, "email": True},
        ],
    )
    await deliver(**job)
    assert [item["kind"] for item in await listed(world, "agent2")] == ["mentioned"]
    assert await listed(world, "manager") == []
    assert await unread(world, "manager") == 0
    assert sorted(who for who, *_ in emails) == ["agent2", "manager"]


async def test_two_workers_with_the_same_job(world: World, emails: Emails) -> None:
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]))
    (job,) = await jobs()
    await asyncio.gather(*(deliver(**job) for _ in range(4)))
    assert len(await listed(world, "agent2")) == 1
    assert len(emails) == 1


async def test_a_job_for_something_deleted_does_nothing() -> None:
    event: delivery.Event = {"actor": str(uuid4()), "comment": str(uuid4())}
    await deliver(str(uuid4()), str(uuid4()), [event])


async def test_telling_many_costs_the_same_as_telling_one(world: World, emails: Emails) -> None:
    ids = await make_staff(20)
    counts = {}
    for number in (1, 20):
        key = await world.ticket()
        await write(world, key, " ".join(token(user_id) for user_id in ids[:number]))
        job = (await jobs())[-1]
        with counted() as statements:
            await deliver(**job)
        counts[number] = len(statements)
        inserts = [sql for sql in statements if sql.startswith("INSERT INTO notification ")]
        assert len(inserts) == 1
    assert counts == {1: 7, 20: 7}
    assert len(emails) == 21


# Following


async def test_taking_part_means_following(world: World) -> None:
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]), by="agent")
    await change(world, key, "admin", assignee_id=world.ids["manager"])
    for name, expected in [("agent", True), ("agent2", True), ("manager", True), ("admin", False)]:
        assert await following(world, key, name) is expected, name
    for _ in range(2):
        await world["admin"].put(f"{API}/tickets/{key}/following", json={"following": True})
        assert await following(world, key, "admin")
    for _ in range(2):
        await world["admin"].put(f"{API}/tickets/{key}/following", json={"following": False})
        assert not await following(world, key, "admin")
    url = f"{API}/tickets/{key}/following"
    assert (await world["ops"].get(url)).status_code == 404
    assert (await world["ops"].put(url, json={"following": True})).status_code == 404


# Reading


async def test_notifications_are_read_in_pages(world: World) -> None:
    key = await world.ticket()
    for _ in range(5):
        await write(world, key, token(world.ids["agent2"]), visibility="internal")
    await run_jobs()
    everything = [item["id"] for item in await listed(world, "agent2")]
    assert everything == sorted(everything, reverse=True)
    pages: list[list[str]] = []
    cursor: str | None = None
    while len(pages) < 5:
        params = {"limit": "2"} | ({"cursor": cursor} if cursor else {})
        page = (await world["agent2"].get(f"{API}/notifications", params=params)).json()
        pages.append([item["id"] for item in page["items"]])
        if not (cursor := page["next_cursor"]):
            break
    assert [len(page) for page in pages] == [2, 2, 1]
    assert [item for page in pages for item in page] == everything

    await world["agent2"].post(f"{API}/notifications/{everything[3]}/read")
    assert await unread(world, "agent2") == 4
    # Only what they had seen. The latest has arrived since.
    await world["agent2"].post(f"{API}/notifications/read", json={"up_to": everything[1]})
    assert [item["is_read"] for item in await listed(world, "agent2")] == [False, *[True] * 4]


async def test_nobody_can_touch_those_of_others(world: World) -> None:
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]), visibility="internal")
    assert await news(world, "agent2") == ["mentioned"]
    (item,) = await listed(world, "agent2")
    one = await world["admin"].post(f"{API}/notifications/{item['id']}/read")
    all_of_them = await world["admin"].post(f"{API}/notifications/read", json={"up_to": item["id"]})
    assert one.status_code == all_of_them.status_code == 204
    assert await unread(world, "agent2") == 1


# Settings


async def test_everyone_chooses_how_they_are_told(world: World, emails: Emails) -> None:
    url = f"{API}/notification-settings"
    defaults = (await world["agent2"].get(url)).json()
    assert [item["kind"] for item in defaults] == [kind.value for kind in NotificationKind]
    assert {item["kind"] for item in defaults if item["email"]} == {
        "mentioned",
        "assigned",
        "sla_breached",
        "sla_due_soon",
    }
    assert [item["kind"] for item in (await world["customer"].get(url)).json()] == ["mentioned"]

    wanted = [
        {"kind": "mentioned", "in_app": False, "email": False},
        {"kind": "commented", "in_app": True, "email": True},
    ]
    answer = (await world["agent2"].put(url, json=wanted)).json()
    assert answer == (await world["agent2"].get(url)).json()
    assert [item for item in answer if item["kind"] in ("mentioned", "commented")] == wanted
    key = await world.ticket()
    await write(world, key, token(world.ids["agent2"]), visibility="internal")
    # They follow now, so it counts as a comment, which they do want to hear of.
    assert await news(world, "agent2") == ["commented"]
    assert [subject.split(":")[0] for _, subject, _ in emails] == ["agent wrote a comment"]
    assert (await world["agent2"].put(url, json=[])).json() == defaults


# Live


def test_events_only_reach_those_they_concern() -> None:
    mine, other = uuid4(), uuid4()
    event = json.dumps({"kind": "notification", "to": [str(mine), str(other)]})
    for keys in (None, set[str]()):
        shown = ticket_router.event_for(event, mine, keys)
        assert shown is not None
        assert json.loads(shown) == {"kind": "notification"}
        assert ticket_router.event_for(event, uuid4(), keys) is None
    ticket = '{"kind": "ticket", "key": "OPS-1"}'
    assert ticket_router.event_for(ticket, mine, {"OPS"}) == ticket
    assert ticket_router.event_for(ticket, mine, {"SUP"}) is None


@pytest.fixture
async def running_bus(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[EventBus]:
    bus = EventBus()
    monkeypatch.setattr(ticket_router, "bus", bus)
    with bus.subscribe() as queue:
        listener = asyncio.create_task(bus.run())
        assert await asyncio.wait_for(queue.get(), 5) is None  # It listens now.
    yield bus
    listener.cancel()


async def test_the_stream_of_events_is_private(world: World, running_bus: EventBus) -> None:
    streams = {
        name: ticket_router.event_stream(UUID(world.ids[name]), None)
        for name in ("agent", "agent2")
    }
    for stream in streams.values():
        assert "connected" in await anext(stream)
    key = await world.ticket()
    for stream in streams.values():
        event = await asyncio.wait_for(anext(stream), 5)
        assert json.loads(event.removeprefix("data: ")) == {"kind": "ticket", "key": key}
    await write(world, key, token(world.ids["agent2"]), visibility="internal")
    await run_jobs()
    for stream in streams.values():
        assert key in await asyncio.wait_for(anext(stream), 5)  # the comment
    event = await asyncio.wait_for(anext(streams["agent2"]), 5)
    assert event == 'data: {"kind": "notification"}\n\n'
    assert await asyncio.wait_for(anext(streams["agent"]), 5) == ": other\n\n"
    for stream in streams.values():
        await stream.aclose()


async def test_events_for_very_many_people_fit(running_bus: EventBus) -> None:
    people = {uuid4() for _ in range(500)}
    with running_bus.subscribe() as queue:
        async with transaction() as session:
            await publish_to(session, "notification", people)
            await publish_to(session, "notification", [])
            await publish(session, "end")
        told: list[str] = []
        while (event := json.loads(await queue.get() or ""))["kind"] != "end":
            told += event["to"]
    assert sorted(told) == sorted(map(str, people))


# Service levels


async def add_timer(key: str, due: timedelta | None, metric: Metric = Metric.RESOLUTION) -> UUID:
    """Gives a ticket a timer that is due then, from now."""
    now = datetime.now(UTC)
    async with transaction() as session:
        calendar_id = await session.scalar(
            text(
                "INSERT INTO business_calendar (id, name, timezone, periods, holidays)"
                " VALUES (gen_random_uuid(), gen_random_uuid()::text, 'UTC', '[]', '[]')"
                " RETURNING id"
            )
        )
        agent = await session.scalar(select(User).where(User.role == Role.ADMIN))
        assert agent is not None
        ticket = await get_ticket(session, agent, key)
        timer = SlaTimer(
            ticket_id=ticket.id,
            metric=metric,
            calendar_id=calendar_id,
            target_minutes=60,
            running_since=None if due is None else now,
            due_at=None if due is None else now + due,
        )
        session.add(timer)
        await session.flush()
        return timer.id


async def move_timer(timer_id: UUID, due: timedelta) -> None:
    async with transaction() as session:
        await session.execute(
            update(SlaTimer).where(SlaTimer.id == timer_id).values(due_at=datetime.now(UTC) + due)
        )


async def test_assignees_are_warned_once_and_then_told(world: World, emails: Emails) -> None:
    key = await world.ticket("manager", assignee_id=world.ids["agent"])
    await run_jobs()
    emails.clear()
    timer_id = await add_timer(key, timedelta(minutes=45))
    later: list[tuple[int, list[str]]] = [
        (45, []),
        (29, ["sla_due_soon"]),
        (-1, ["sla_breached", "sla_due_soon"]),
    ]
    for minutes, expected in later:
        await move_timer(timer_id, timedelta(minutes=minutes))
        for _ in range(2):
            await warn_about_due_times(0)
            assert await news(world, "agent") == [*expected, "assigned"]
    assert emails == [
        (
            "agent",
            f"This ticket is {state}: Broken ({key})",
            f"This ticket is {state}: **Broken**\n\n"
            f"[{key}](http://localhost:8080/agent/tickets/{key})",
        )
        for state in ("due soon", "overdue")
    ]
    assert (await listed(world, "agent"))[0]["actor"] is None
    # A new assignee hears of it too, if it has just happened.
    await change(world, key, "manager", assignee_id=world.ids["agent2"])
    await warn_about_due_times(0)
    assert sorted(await news(world, "agent2")) == ["assigned", "sla_breached"]


async def test_no_warnings_about_what_nobody_can_act_on(world: World) -> None:
    soon = timedelta(minutes=5)
    await add_timer(await world.ticket(), soon)  # nobody's
    stopped = await world.ticket("manager", assignee_id=world.ids["agent"])
    await add_timer(stopped, None)
    long_ago = await world.ticket("manager", assignee_id=world.ids["agent"])
    await add_timer(long_ago, -delivery.REPORT_BREACHES_FOR - soon)
    hidden = await world.ticket("manager", assignee_id=world.ids["agent2"])
    await add_timer(hidden, soon)
    await world["admin"].put(
        f"{API}/users/{world.ids['agent2']}/project-access",
        json={"all_projects": False, "projects": ["OPS"]},
    )
    left = await world.ticket("admin", assignee_id=world.ids["manager"])
    await add_timer(left, soon)
    await world["admin"].patch(f"{API}/users/{world.ids['manager']}", json={"is_active": False})
    await warn_about_due_times(0)
    async with transaction() as session:
        kinds = NotificationKind.SLA_BREACHED, NotificationKind.SLA_DUE_SOON
        assert (
            list(await session.scalars(select(Notification).where(Notification.kind.in_(kinds))))
            == []
        )


async def test_limited_staff_are_warned_in_their_projects(world: World) -> None:
    key = await world.ticket("admin", project="OPS", assignee_id=world.ids["ops"])
    await add_timer(key, timedelta(minutes=5))
    await warn_about_due_times(0)
    assert sorted(await news(world, "ops")) == ["assigned", "sla_due_soon"]


async def test_two_timers_of_a_ticket_are_one_warning(world: World, emails: Emails) -> None:
    key = await world.ticket("agent", assignee_id=world.ids["agent"])
    await add_timer(key, timedelta(minutes=5), Metric.FIRST_RESPONSE)
    await add_timer(key, timedelta(minutes=5), Metric.RESOLUTION)
    for _ in range(2):
        await warn_about_due_times(0)
    assert await news(world, "agent") == ["sla_due_soon"]
    assert len(emails) == 1


async def test_many_warnings_at_once(
    world: World, monkeypatch: pytest.MonkeyPatch, emails: Emails
) -> None:
    monkeypatch.setattr(delivery, "WARNINGS_AT_ONCE", 2)
    # It must also come to an end if nobody wants to hear of it.
    nothing = [{"kind": "sla_due_soon", "in_app": False, "email": False}]
    await world["manager"].put(f"{API}/notification-settings", json=nothing)
    for name in ("agent", "manager", "agent", "manager", "agent"):
        key = await world.ticket(name, assignee_id=world.ids[name])
        await add_timer(key, timedelta(minutes=5))
    await asyncio.wait_for(asyncio.gather(warn_about_due_times(0), warn_about_due_times(0)), 20)
    assert await news(world, "agent") == ["sla_due_soon"] * 3
    assert await news(world, "manager") == []
    assert len(emails) == 3


# Deleting


async def test_old_notifications_are_deleted(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "DELETE_AT_ONCE", 2)
    key = await world.ticket()
    now = datetime.now(UTC)
    kept = {"29 read", "31 unread", "89 unread", "31 read late"}
    names: dict[UUID, str] = {}
    async with transaction() as session:
        agent = await session.get(User, UUID(world.ids["agent"]))
        assert agent is not None
        ticket = await get_ticket(session, agent, key)
        for name in (*kept, *["31 read"] * 3, "91 unread", "91 unread", "91 read"):
            created = now - timedelta(days=int(name.split()[0]))
            read = None if "unread" in name else now if "late" in name else created
            item = Notification(
                id=UUID(int=service._first_id_at(created).int + len(names)),
                user_id=agent.id,
                source_id=uuid4(),
                kind=NotificationKind.COMMENTED,
                ticket_id=ticket.id,
                in_app=True,
                created_at=created,
                read_at=read,
            )
            names[item.id] = name
            session.add(item)
    for _ in range(2):
        await delete_old(0)
        async with transaction() as session:
            left = await session.scalars(select(Notification.id))
            assert {names[identifier] for identifier in left} == kept


async def test_followers_of_tickets_closed_long_ago_are_deleted(world: World) -> None:
    keys = [await world.ticket() for _ in range(3)]
    for key in keys:
        await world["agent"].put(f"{API}/tickets/{key}/following", json={"following": True})
    for key in keys[:2]:
        await world.set_status(key, "Closed")
    async with transaction() as session:
        # The second was closed recently, and the third is open.
        numbers = [int(keys[0][4:]), int(keys[2][4:])]
        old = datetime.now(UTC) - timedelta(days=100)
        await session.execute(
            update(Ticket).where(Ticket.number.in_(numbers)).values(updated_at=old)
        )
    await delete_old(0)
    assert [await following(world, key, "agent") for key in keys] == [False, True, True]
