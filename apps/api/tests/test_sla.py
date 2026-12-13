from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from conftest import World
from supportapp.modules.sla.business_time import add_working_seconds, working_seconds
from supportapp.modules.sla.models import BusinessCalendar
from supportapp.modules.tickets.tasks import recalculate_due_times

HOUR = 3600
TICKETS = "/api/v1/tickets"
# A Monday, 09:00 UTC.
MONDAY = datetime(2026, 6, 1, 9, tzinfo=UTC)


def office(
    zone: str = "UTC",
    hours: tuple[str, str] = ("09:00", "17:00"),
    days: range = range(5),
    holidays: tuple[str, ...] = (),
) -> BusinessCalendar:
    periods = [{"weekday": day, "start": hours[0], "end": hours[1]} for day in days]
    return BusinessCalendar(timezone=zone, periods=periods, holidays=list(holidays))


def at(text: str) -> datetime:
    return datetime.fromisoformat(text + "Z")


# Arithmetic

NIGHT_SHIFT = office("Europe/Berlin", ("01:00", "05:00"), range(7))
AROUND_THE_CLOCK = office("Europe/Berlin", ("00:00", "00:00"), range(7))


@pytest.mark.parametrize(
    ("calendar", "start", "hours", "due"),
    [
        (office(), "2026-06-01T09:00", 2, "2026-06-01T11:00"),
        (office(), "2026-06-01T09:00", 8, "2026-06-01T17:00"),
        (office(), "2026-06-01T16:00", 2, "2026-06-02T10:00"),
        (office(), "2026-06-05T16:00", 2, "2026-06-08T10:00"),  # over a weekend
        (office(), "2026-06-06T12:00", 1, "2026-06-08T10:00"),  # starts on a weekend
        (office(), "2026-06-01T03:00", 1, "2026-06-01T10:00"),  # before opening
        (office(holidays=("2026-06-02",)), "2026-06-01T16:00", 2, "2026-06-03T10:00"),
        (office("Asia/Kolkata"), "2026-06-01T03:30", 8, "2026-06-01T11:30"),
        # It is already Tuesday in Auckland.
        (office("Pacific/Auckland"), "2026-06-01T21:00", 1, "2026-06-01T22:00"),
        # Clocks in Berlin went forward on 29 March 2026, between Friday and Monday.
        (office("Europe/Berlin"), "2026-03-27T15:00", 2, "2026-03-30T08:00"),
        (AROUND_THE_CLOCK, "2026-03-28T12:00", 24, "2026-03-29T12:00"),
        # From 01:00 to 05:00 local time is three hours that night, and five in October.
        (NIGHT_SHIFT, "2026-03-29T00:00", 4, "2026-03-30T00:00"),
        (NIGHT_SHIFT, "2026-10-24T23:00", 5, "2026-10-25T04:00"),
    ],
)
def test_working_time(calendar: BusinessCalendar, start: str, hours: int, due: str) -> None:
    assert add_working_seconds(calendar, at(start), hours * HOUR) == at(due)
    assert working_seconds(calendar, at(start), at(due)) == hours * HOUR


def test_several_periods_in_a_day() -> None:
    calendar = office()
    calendar.periods = [
        {"weekday": 0, "start": "13:00", "end": "17:00"},
        {"weekday": 0, "start": "09:00", "end": "12:00"},
    ]
    assert add_working_seconds(calendar, MONDAY, 4 * HOUR) == MONDAY.replace(hour=14)
    assert working_seconds(calendar, MONDAY, MONDAY + timedelta(days=7)) == 7 * HOUR


def test_a_calendar_with_almost_no_working_time_still_answers() -> None:
    calendar = office(hours=("09:00", "09:01"), days=range(1))
    due = add_working_seconds(calendar, MONDAY, 10**7)
    assert due > MONDAY + timedelta(days=3650)


# Timers

Clock = Callable[[str], None]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Sets the time that tickets see. It starts on a Monday at 09:00."""
    current = [MONDAY]

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> FakeDatetime:
            return cls.fromtimestamp(current[0].timestamp(), tz)

    for module in ("service", "models", "attachments"):
        monkeypatch.setattr(f"supportapp.modules.tickets.{module}.datetime", FakeDatetime)

    def move(text: str) -> None:
        current[0] = at(text)

    return move


CALENDAR: dict[str, Any] = {
    "name": "Office",
    "timezone": "UTC",
    "periods": [{"weekday": day, "start": "09:00", "end": "17:00"} for day in range(5)],
}
TARGETS = {
    "urgent": {"first_response": 60, "resolution": 4 * 60},
    "normal": {"first_response": 4 * 60, "resolution": 16 * 60},
    "low": {"resolution": None},
}


@pytest.fixture
async def calendar_id(world: World, clock: Clock) -> str:
    """Gives SUP service levels."""
    response = await world["manager"].post("/api/v1/calendars", json=CALENDAR)
    assert response.status_code == 201, response.text
    calendar_id: str = response.json()["id"]
    await set_policies(world, {"calendar_id": calendar_id, "targets": TARGETS})
    return calendar_id


async def set_policies(world: World, *policies: dict[str, Any]) -> None:
    response = await world["manager"].put(
        "/api/v1/projects/SUP/sla-policies", json={"policies": list(policies)}
    )
    assert response.status_code == 200, response.text


async def timers(world: World, key: str) -> dict[str, tuple[str, str | None]]:
    """State and due time by metric."""
    ticket = (await world["agent"].get(f"{TICKETS}/{key}")).json()
    return {
        timer["metric"]: (timer["state"], timer["due_at"] and timer["due_at"][:16])
        for timer in ticket["timers"]
    }


async def reply(world: World, key: str, by: str, visibility: str = "public") -> int:
    body = {"body": "Hello", "visibility": visibility}
    return (await world[by].post(f"{TICKETS}/{key}/comments", json=body)).status_code


async def test_waiting_pauses_and_a_reply_resumes(
    world: World, clock: Clock, calendar_id: str
) -> None:
    key = await world.ticket()
    assert await timers(world, key) == {
        "first_response": ("running", "2026-06-01T13:00"),
        "resolution": ("running", "2026-06-02T17:00"),
    }

    clock("2026-06-01T11:00")
    assert await reply(world, key, "agent") == 201
    await world.set_status(key, "Waiting")
    assert await timers(world, key) == {
        "first_response": ("met", None),
        "resolution": ("paused", None),
    }

    # Two of sixteen hours are used, so fourteen are left a week later.
    clock("2026-06-08T10:00")
    assert await reply(world, key, "customer") == 201
    ticket = (await world["agent"].get(f"{TICKETS}/{key}")).json()
    assert ticket["status"]["name"] == "Open"
    assert (await timers(world, key))["resolution"] == ("running", "2026-06-09T16:00")

    clock("2026-06-09T15:59")
    await world.set_status(key, "Resolved")
    assert (await timers(world, key))["resolution"] == ("met", None)


async def test_taking_too_long(world: World, clock: Clock, calendar_id: str) -> None:
    key = await world.ticket()
    clock("2026-06-01T13:01")
    assert (await timers(world, key))["first_response"] == ("breached", "2026-06-01T13:00")
    await reply(world, key, "agent")
    clock("2026-06-04T09:00")
    await world.set_status(key, "Waiting")
    assert await timers(world, key) == {
        "first_response": ("breached", None),
        "resolution": ("breached", None),
    }


async def test_reopening_continues_the_time(world: World, clock: Clock, calendar_id: str) -> None:
    key = await world.ticket()
    clock("2026-06-01T15:00")
    await world.set_status(key, "Resolved")
    clock("2026-06-03T09:00")
    await reply(world, key, "customer")
    # Six of sixteen hours were used before. The time in between does not count.
    assert await timers(world, key) == {
        "first_response": ("breached", None),
        "resolution": ("running", "2026-06-04T11:00"),
    }


async def test_only_a_public_answer_from_staff_is_a_response(
    world: World, clock: Clock, calendar_id: str
) -> None:
    key = await world.ticket()
    await reply(world, key, "agent", "internal")
    await reply(world, key, "colleague")
    assert (await timers(world, key))["first_response"][0] == "running"
    await world["agent"].post(
        f"{TICKETS}/{key}/attachments",
        files={"file": ("a.txt", b"hi")},
        data={"visibility": "public"},
    )
    assert (await timers(world, key))["first_response"][0] == "met"


async def test_a_change_of_priority_keeps_the_time_used(
    world: World, clock: Clock, calendar_id: str
) -> None:
    key = await world.ticket("agent", priority="low", requester_id=world.ids["customer"])
    assert await timers(world, key) == {}

    clock("2026-06-01T11:00")
    await world["agent"].patch(f"{TICKETS}/{key}", json={"version": 1, "priority": "urgent"})
    due = await timers(world, key)
    assert due["resolution"] == ("running", "2026-06-01T13:00"), "counted from the start"
    assert due["first_response"][0] == "breached"


async def test_a_customer_can_have_their_own_targets(
    world: World, clock: Clock, calendar_id: str
) -> None:
    orgs = (await world["agent"].get("/api/v1/customer-orgs")).json()
    acme = next(org["id"] for org in orgs if org["name"] == "Acme")
    general: dict[str, Any] = {"calendar_id": calendar_id, "targets": TARGETS}
    special = {**general, "customer_org_id": acme, "targets": {"normal": {"resolution": 60}}}
    await set_policies(world, general, special)

    assert await timers(world, await world.ticket("customer")) == {
        "resolution": ("running", "2026-06-01T10:00")
    }
    assert len(await timers(world, await world.ticket("outsider"))) == 2
    assert await timers(world, await world.ticket("agent", project="OPS")) == {}


async def test_removing_service_levels_keeps_existing_targets(
    world: World, clock: Clock, calendar_id: str
) -> None:
    key = await world.ticket()
    before = await timers(world, key)
    await set_policies(world)
    assert await timers(world, key) == before
    await world.set_status(key, "Waiting")
    assert (await timers(world, key))["resolution"] == ("paused", None)
    response = await world["manager"].delete(f"/api/v1/calendars/{calendar_id}")
    assert response.status_code == 409


async def test_customers_do_not_see_timers(world: World, clock: Clock, calendar_id: str) -> None:
    key = await world.ticket()
    assert (await world["customer"].get(f"{TICKETS}/{key}")).json()["timers"] == []
    assert (await world["customer"].get(TICKETS)).json()["items"][0]["timers"] == []


async def test_a_new_holiday_moves_due_times(world: World, clock: Clock, calendar_id: str) -> None:
    key = await world.ticket()
    body = {**CALENDAR, "holidays": ["2026-06-02"]}
    response = await world["manager"].put(f"/api/v1/calendars/{calendar_id}", json=body)
    assert response.status_code == 200, response.text
    await recalculate_due_times(calendar_id)
    assert (await timers(world, key))["resolution"][1] == "2026-06-03T17:00"
    await recalculate_due_times(str(UUID(int=1)))


async def test_sorting_by_due_time(world: World, clock: Clock, calendar_id: str) -> None:
    slow, none, fast = [
        await world.ticket("agent", priority=priority) for priority in ("normal", "low", "urgent")
    ]
    last = await world.ticket("agent", project="OPS")
    found: list[str] = []
    params: dict[str, Any] = {"sort": "due", "limit": 1}
    while True:
        page = (await world["agent"].get(TICKETS, params=params)).json()
        found += [item["key"] for item in page["items"]]
        if not page["next_cursor"]:
            break
        params["cursor"] = page["next_cursor"]
    assert found == [fast, slow, none, last]


@pytest.mark.parametrize(
    "change",
    [
        {"timezone": "Mars/Base"},
        {"periods": []},
        {"periods": [{"weekday": 0, "start": "10:00", "end": "09:00"}]},
        {
            "periods": [
                {"weekday": 0, "start": "09:00", "end": "00:00"},
                {"weekday": 0, "start": "12:00", "end": "13:00"},
            ]
        },
    ],
)
async def test_impossible_calendars_are_refused(world: World, change: dict[str, Any]) -> None:
    response = await world["manager"].post("/api/v1/calendars", json={**CALENDAR, **change})
    assert response.status_code == 422
