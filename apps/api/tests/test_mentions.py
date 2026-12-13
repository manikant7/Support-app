"""Mentions in comments: whom they can reach, what is stored, and what it costs."""

import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text

from conftest import World
from supportapp.core.db import get_engine, transaction
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.service import system_user
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.activity import BY_AUTOMATION, BY_EMAIL, caused_by
from supportapp.modules.tickets.mentions import MENTION, mentioned_ids, plain_mentions
from supportapp.modules.tickets.mentions import suggest as find_people
from supportapp.modules.tickets.models import Visibility
from supportapp.modules.tickets.schemas import CommentCreate
from supportapp.modules.tickets.service import add_comment


@contextmanager
def counted() -> Generator[list[str]]:
    """Collects every statement that is executed inside."""
    statements: list[str] = []

    def record(_c: Any, _cu: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def token(user_id: str, name: str = "x") -> str:
    return f"[@{name}](mention:{user_id})"


async def suggest(
    world: World, by: str, key: str, q: str = "", visibility: str = "public"
) -> list[str]:
    response = await world[by].get(
        f"/api/v1/tickets/{key}/mentionable", params={"q": q, "visibility": visibility}
    )
    assert response.status_code == 200, response.text
    return [person["name"] for person in response.json()["people"]]


async def write(
    world: World, key: str, body: str, by: str = "agent", visibility: str = "public"
) -> str:
    """Returns the text that is stored."""
    response = await world[by].post(
        f"/api/v1/tickets/{key}/comments", json={"body": body, "visibility": visibility}
    )
    assert response.status_code == 201, response.text
    stored: str = response.json()["body"]
    return stored


async def rename(name: str, new: str, email: str | None = None) -> None:
    async with transaction() as session:
        user = await session.scalar(select(User).where(User.email == f"{name}@example.com"))
        assert user is not None
        user.name = new
        if email:
            user.email = email


# Text


def test_mentions_become_plain_names_elsewhere() -> None:
    one, two = str(uuid4()), str(uuid4())
    body = f"Hi {token(one, 'Mina Park')} and {token(two, 'A')}! [link](https://a.example)"
    assert plain_mentions(body) == "Hi @Mina Park and @A! [link](https://a.example)"
    assert mentioned_ids(body) == {UUID(one), UUID(two)}
    for other in (
        "[@x](mention:1)",
        "[x](mention:" + one + ")",
        "@Mina",
        f"[@a\nb](mention:{one})",
    ):
        assert plain_mentions(other) == other


@pytest.mark.parametrize(
    "piece",
    [
        "[@",
        "[@a",
        "[@" + "a" * 49_000,
        "[@]",
        "[@x](mention:",
        "[@\\[",
        "](mention:" + "0" * 8 + "-",
        token("0" * 8 + "-0000-0000-0000-" + "0" * 11),
        "\\" * 10 + "[@",
    ],
)
def test_hostile_text_is_read_in_linear_time(piece: str) -> None:
    body = (piece * (50_000 // len(piece) + 1))[:50_000]
    started = time.perf_counter()
    assert list(MENTION.finditer(body)) == []
    plain_mentions(body)
    # Takes about a millisecond. Quadratic time would be minutes.
    assert time.perf_counter() - started < 0.2


# Who can be mentioned


async def test_internal_notes_only_reach_staff_of_the_project(world: World) -> None:
    key = await world.ticket()
    for q in ("", "a", "o", "c"):
        names = await suggest(world, "agent", key, q, "internal")
        assert not {"customer", "colleague", "outsider", "ops", "agent"} & set(names), q
    assert await suggest(world, "agent", key, "a", "internal") == ["admin", "agent2"]
    # `ops` works in the other project.
    ticket = await world.ticket("agent", project="OPS")
    assert await suggest(world, "agent", ticket, "o", "internal") == ["ops", "ops_manager"]


async def test_public_replies_also_reach_the_customers_who_see_the_ticket(world: World) -> None:
    key = await world.ticket()
    assert await suggest(world, "agent", key, "c") == ["colleague", "customer"]
    assert await suggest(world, "agent", key, "o") == []
    assert await suggest(world, "agent", key, "l") == []
    assert await suggest(world, "agent", await world.ticket("loner"), "l") == ["loner"]
    # Customers cannot open this project, even if they are the requester.
    closed = await world.ticket("agent", project="OPS", requester_id=world.ids["customer"])
    assert await suggest(world, "agent", closed, "c") == []
    assert (await suggest(world, "agent", closed, ""))[:1] == []


async def test_customers_cannot_list_staff(world: World) -> None:
    key = await world.ticket()
    version = (await world["agent"].get(f"/api/v1/tickets/{key}")).json()["version"]
    await world["agent"].patch(
        f"/api/v1/tickets/{key}", json={"version": version, "assignee_id": world.ids["agent2"]}
    )
    await write(world, key, "Secret", by="manager", visibility="internal")
    for q in ("", "a", "m", "agent", "admin"):
        assert await suggest(world, "customer", key, q) == [], q
        # What they ask for makes no difference.
        assert await suggest(world, "customer", key, q, "internal") == [], q

    await write(world, key, "Hello", by="agent")
    assert await suggest(world, "customer", key, "a") == ["agent"]
    assert await suggest(world, "customer", key) == ["agent"]
    assert await suggest(world, "colleague", key) == ["agent", "customer"]
    assert await suggest(world, "customer", key, "c") == ["colleague"]
    # Not even by address, and they never see one.
    response = await world["customer"].get(
        f"/api/v1/tickets/{key}/mentionable", params={"q": "agent", "visibility": "public"}
    )
    assert response.json() == {
        "people": [{"id": world.ids["agent"], "name": "agent", "email": None}],
        "is_complete": True,
    }
    await rename("agent", "Mina Park")
    assert await suggest(world, "customer", key, "agent") == []
    assert await suggest(world, "agent2", key, "agent") == ["Mina Park"]
    for who in ("outsider", "ops"):
        url = f"/api/v1/tickets/{key}/mentionable?visibility=public"
        assert (await world[who].get(url)).status_code == 404


async def test_people_without_an_organisation_have_no_colleagues(world: World) -> None:
    key = await world.ticket("loner")
    async with transaction() as session:
        session.add(User(email="l2@example.com", name="lonely", role=Role.CUSTOMER))
    assert await suggest(world, "loner", key, "l") == []
    assert await suggest(world, "agent", key, "l") == ["loner"]


async def test_nobody_can_mention_the_deactivated_or_the_application(world: World) -> None:
    key = await world.ticket()
    await write(world, key, "Hello", by="agent2")
    async with transaction() as session:
        robot = await system_user(session, "robot", "agent robot")
        robot_id = str(robot.id)
        ticket = await get_ticket(session, robot, key, lock=True)
        await add_comment(
            session, robot, ticket, CommentCreate(body="Beep", visibility=Visibility.PUBLIC)
        )
    url = f"/api/v1/users/{world.ids['agent2']}"
    await world["admin"].patch(url, json={"is_active": False})
    for by in ("manager", "customer"):
        assert await suggest(world, by, key, "agent") == (["agent"] if by == "manager" else [])
        assert await suggest(world, by, key) == (
            # The manager has written something by then.
            ["customer"] if by == "manager" else ["manager"]
        )
        body = f"{token(robot_id, 'robot')} {token(world.ids['agent2'], 'gone')}"
        assert await write(world, key, body, by=by) == "@robot @gone"


async def test_every_word_can_be_found_by_how_it_begins(world: World) -> None:
    key = await world.ticket()
    await rename("agent2", "Jean-Luc O'Brien_van Ölmütz", "j.picard+x@example.com")
    for q in ("jean", "LUC", "brien", "van", "öl", "jean öl", "o'b", "luc, van", "picard", "x"):
        assert await suggest(world, "agent", key, q) == ["Jean-Luc O'Brien_van Ölmütz"], q
    for q in (
        "ean",
        "jean zo",
        "example",
        "%",
        "\\",
        "jean\\",
        "':*",
        "a & b",
        "!jean",
        "car",
        "j:b",
    ):
        assert await suggest(world, "agent", key, q) == [], q
    # Only separators is like nothing: people who take part.
    assert await suggest(world, "agent", key, " -. ") == ["customer"]


async def test_at_most_eight_are_suggested(world: World) -> None:
    key = await world.ticket()
    async with transaction() as session:
        session.add_all(
            User(email=f"t{n}@example.com", name=f"Tess {n}", role=Role.AGENT) for n in range(9)
        )
    url = f"/api/v1/tickets/{key}/mentionable?visibility=public"
    answer = (await world["agent"].get(f"{url}&q=tess")).json()
    assert [person["name"] for person in answer["people"]] == [f"Tess {n}" for n in range(8)]
    assert answer["is_complete"] is False
    assert (await world["agent"].get(f"{url}&q=tess 8")).json()["is_complete"] is True
    assert (await world["agent"].get(url)).json()["is_complete"] is False


# What is stored


async def test_a_mention_gets_the_real_name(world: World) -> None:
    key = await world.ticket()
    await rename("agent2", "A*b_[c]\\ `d` <e>\n&amp; f|g")
    link = token(world.ids["agent2"], "The boss")
    stored = await write(world, key, f"Hi {link}, {link}")
    label = r"A\*b\_&#91;c&#93;\\ \`d\` \<e\> \&amp; f\|g"
    expected = token(world.ids["agent2"], label)
    assert stored == f"Hi {expected}, {expected}"
    assert mentioned_ids(stored) == {UUID(world.ids["agent2"])}
    assert plain_mentions(stored) == f"Hi @{label}, @{label}"


async def test_others_become_plain_text_whether_they_exist_or_not(world: World) -> None:
    key = await world.ticket()
    nobody = str(uuid4())
    for by, visibility, person in [
        ("agent", "internal", "customer"),
        ("agent", "public", "outsider"),
        ("agent", "public", "ops"),
        ("customer", "public", "agent2"),
        ("customer", "public", "outsider"),
    ]:
        for user_id in (world.ids[person], nobody):
            stored = await write(world, key, f"Hi {token(user_id, 'You')}!", by, visibility)
            assert stored == "Hi @You!", (by, visibility, person)
    assert "mention:" in await write(world, key, token(world.ids["colleague"]), by="customer")
    assert "mention:" in await write(world, key, token(world.ids["customer"]), by="agent")


async def make_staff(number: int) -> list[str]:
    async with transaction() as session:
        people = [
            User(email=f"s{n}@example.com", name=f"Staff {n}", role=Role.AGENT)
            for n in range(number)
        ]
        session.add_all(people)
        await session.flush()
        return [str(person.id) for person in people]


async def test_people_can_mention_twenty_others(world: World) -> None:
    key = await world.ticket()
    ids = await make_staff(21)
    body = " ".join(token(user_id) for user_id in ids[:20] * 2)
    assert len(mentioned_ids(await write(world, key, body))) == 20
    response = await world["agent"].post(
        f"/api/v1/tickets/{key}/comments",
        json={"body": " ".join(map(token, ids)), "visibility": "internal"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("origin", ["sync:1", BY_EMAIL, BY_AUTOMATION])
async def test_comments_from_elsewhere_never_fail(world: World, origin: str) -> None:
    key = await world.ticket()
    ids = await make_staff(21)
    async with transaction() as session:
        agent = await session.get(User, UUID(world.ids["agent"]))
        assert agent is not None
        ticket = await get_ticket(session, agent, key, lock=True)
        with caused_by(session, origin):
            data = CommentCreate(body=" ".join(map(token, ids)), visibility=Visibility.INTERNAL)
            comment = await add_comment(session, agent, ticket, data)
        assert len(mentioned_ids(comment.body)) == 20
        assert comment.body.endswith(" @x")


async def test_mentions_cost_the_same_however_many(world: World) -> None:
    key = await world.ticket()
    ids = await make_staff(20)
    counts = {}
    for number in (0, 1, 20):
        with counted() as statements:
            await write(world, key, "Hi " + " ".join(map(token, ids[:number])))
        counts[number] = len(statements)
    assert counts[1] == counts[20] == counts[0] + 1


async def test_suggestions_use_the_indexes(world: World) -> None:
    key = await world.ticket()
    async with transaction() as session:
        await session.execute(
            text(
                'INSERT INTO "user" (id, email, name, role, is_active)'
                " SELECT gen_random_uuid(), 'u' || n || '@example.com', md5(n::text), 'customer',"
                " true FROM generate_series(1, 20000) n"
            )
        )
        await session.execute(text('ANALYZE "user"'))
    for by in ("agent", "customer"):
        for q in ("", "a", "ab"):
            with counted() as statements:
                await suggest(world, by, key, q)
            assert len(statements) <= 5
            async with transaction() as session:
                before = await session.scalar(
                    text("SELECT seq_scan FROM pg_stat_xact_user_tables WHERE relname = 'user'")
                )
                user = await session.get(User, UUID(world.ids[by]))
                assert user is not None
                ticket = await get_ticket(session, user, key)
                await find_people(session, user, ticket, Visibility.PUBLIC, q)
                after = await session.scalar(
                    text("SELECT seq_scan FROM pg_stat_xact_user_tables WHERE relname = 'user'")
                )
                assert before == after, (by, q)
