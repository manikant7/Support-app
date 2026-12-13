"""What other modules are told about tickets, and the accounts that stand for the application."""

from collections.abc import Generator
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import World
from supportapp.core.db import transaction
from supportapp.modules.identity.service import system_user
from supportapp.modules.projects.models import Priority
from supportapp.modules.tickets import activity
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.activity import BY_AUTOMATION, Activity, caused_by
from supportapp.modules.tickets.models import Comment, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, update_ticket


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> Generator[list[tuple[str, str, str]]]:
    log: list[tuple[str, str, str]] = []

    async def record(_: AsyncSession, event: Activity) -> None:
        assert isinstance(event.entry.id, UUID)
        assert event.ticket.project.key == "SUP"
        log.append((event.kind, event.actor.name, event.origin))

    monkeypatch.setattr(activity, "_subscribers", [record])
    yield log


async def test_every_kind_of_change_is_announced(
    world: World, seen: list[tuple[str, str, str]]
) -> None:
    key = await world.ticket()
    await world.set_status(key, "Waiting")
    url = f"/api/v1/tickets/{key}"
    await world["customer"].post(f"{url}/comments", json={"body": "Hi", "visibility": "public"})
    await world["agent"].post(
        f"{url}/attachments", files={"file": ("a.txt", b"hi")}, data={"visibility": "internal"}
    )
    assert seen == [
        ("created", "customer", "person"),
        ("changed", "agent", "person"),
        ("commented", "customer", "person"),
        ("changed", "customer", "person"),  # The reply reopened it.
        ("attached", "agent", "person"),
    ]


async def test_the_application_acts_under_its_own_name(
    world: World, seen: list[tuple[str, str, str]]
) -> None:
    key = await world.ticket(by="agent", requester_id=world.ids["customer"], impact="high",
                             urgency="high")  # fmt: skip
    async with transaction() as session:
        robot = await system_user(session, "automation", "Automation")
        assert await system_user(session, "automation", "Automation") is robot
        ticket = await get_ticket(session, robot, key, lock=True)
        with caused_by(session, BY_AUTOMATION):
            await update_ticket(session, robot, ticket, TicketUpdate(version=1, priority="low"))
            comment = await add_comment(
                session,
                robot,
                ticket,
                CommentCreate(body="Hi", visibility=Visibility.PUBLIC),
                author_name="Someone Else",
            )
            assert isinstance(comment, Comment)
        assert (ticket.priority, ticket.impact, ticket.urgency) == (Priority.LOW, None, None)
        robot_id = str(robot.id)
    assert seen[1:] == [
        ("changed", "Automation", "automation"),
        ("commented", "Automation", "automation"),
    ]
    comments = (await world["customer"].get(f"/api/v1/tickets/{key}/comments")).json()
    assert (comments[0]["author"]["name"], comments[0]["author_name"]) == (
        "Automation",
        "Someone Else",
    )

    users = (await world["admin"].get("/api/v1/users")).json()
    assert "Automation" not in [user["name"] for user in users]
    promote = await world["admin"].patch(f"/api/v1/users/{robot_id}", json={"is_active": True})
    assert promote.status_code == 404
    taken = {"email": "a@system.invalid", "name": "A", "role": "customer"}
    assert (await world["admin"].post("/api/v1/users", json=taken)).status_code == 422
