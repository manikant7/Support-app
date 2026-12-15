"""What must be true of the synchronisation with every system.

Add a system by adding its `FakeRemote` to `REMOTES`. Only that interface is used here.
"""

import asyncio
import os
import random
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from conftest import World
from supportapp.modules.integrations.engine import sync_ticket
from supportapp.modules.integrations.run import LEASE, SETTLE
from supportapp_connectors import FieldPurpose, RemoteRejected
from supportapp_connectors.testing import FakeRemote, MemoryFakeRemote
from supportapp_jira.testing import FakeJira
from supportapp_servicenow.testing import FakeServiceNow
from sync_harness import (
    CONNECTIONS,
    LINKS,
    Killed,
    Lab,
    Linked,
    attach_here,
    comment_here,
    comments_here,
    edit_here,
    files_here,
    here,
)

REMOTES: dict[str, Callable[[], FakeRemote]] = {
    "memory": MemoryFakeRemote,
    "minimal": lambda: MemoryFakeRemote(minimal=True),
    "servicenow": FakeServiceNow,
    "jira": FakeJira,
    "jira-software": lambda: FakeJira("software"),
}
SEEDS = int(os.environ.get("SYNC_SEEDS", "3"))
"""How many random stories to tell with each. Use many after changing the engine."""


@pytest.fixture(params=REMOTES)
def remote(request: pytest.FixtureRequest) -> FakeRemote:
    return REMOTES[request.param]()


@pytest.fixture
def lab(world: World, monkeypatch: pytest.MonkeyPatch) -> Lab:
    return Lab(world, monkeypatch)


@pytest.fixture
async def linked(lab: Lab, remote: FakeRemote) -> Linked:
    return await lab.connect(remote)


async def pair(linked: Linked, **fields: Any) -> str:
    """A ticket that exists on both sides."""
    key = await linked.world.ticket(by="agent", title="Shared", **fields)
    await linked.lab.settle()
    assert (await linked.there(key)).fields[linked.title] == "Shared"
    return key


async def check_same(linked: Linked, key: str) -> None:
    ours, theirs = await here(linked.world, key), await linked.there(key)
    assert theirs.fields[linked.title] == ours["title"]
    for name, purpose in (("status", FieldPurpose.STATUS), ("priority", FieldPurpose.PRIORITY)):
        if not linked.fields[purpose].writable:
            continue
        local = ours[name]["id"] if name == "status" else ours[name]
        assert (local, theirs.fields[linked.field(purpose)]) in linked.pairs[name], name


# Creating


async def test_a_ticket_from_here_is_created_there(linked: Linked) -> None:
    world = linked.world
    _, status = linked.pairs["status"][1]
    key = await world.ticket(
        by="agent",
        title="Printer broken",
        description="It **smokes**\n\n- a\n- b",
        priority="high",
        assignee_id=world.ids["agent"],
    )
    await world.set_status(key, "Open")
    await comment_here(world, key, "We are on it")
    await attach_here(world, key, "log.txt", b"hello")
    await linked.lab.settle()
    assert linked.remote.count() == 1
    theirs = await linked.there(key)
    assert theirs.fields[linked.title] == "Printer broken"
    assert "**smokes**" in str(theirs.fields[linked.description])
    assert theirs.fields[linked.status] == status
    if linked.remote.known_email == "agent@example.com":
        assert theirs.fields[linked.field(FieldPurpose.ASSIGNEE)] is not None
    [comment] = await linked.comments_there(key)
    assert "We are on it" in comment.body
    assert "agent" in comment.body  # Who wrote it, as the account is always the same.
    assert not comment.internal
    [file] = await linked.remote.connector().list_attachments(theirs.id)
    assert (file.filename, file.size) == ("log.txt", 5)
    await check_same(linked, key)


async def test_a_ticket_from_there_is_created_here(linked: Linked) -> None:
    world = linked.world
    status_here, status_there = linked.pairs["status"][2]
    remote_id = linked.create_there(
        "From there", **{linked.description: "With **text**", linked.status: status_there}
    )
    linked.remote.comment(remote_id, "Public", internal=False)
    linked.remote.comment(remote_id, "Secret", internal=True)
    linked.remote.attach(remote_id, "a.bin", b"\x00\x01")
    await linked.lab.settle()
    [key] = await linked.keys_here()
    ticket = await here(world, key)
    assert (ticket["title"], ticket["status"]["id"]) == ("From there", status_here)
    assert "**text**" in ticket["description"]
    comments = await comments_here(world, key)
    assert [(item["body"], item["visibility"]) for item in comments] == [
        ("Public", "public"),
        ("Secret", "internal"),
    ]
    assert all(item["author"]["name"] == "Remote" and item["author_name"] for item in comments)
    [file] = await files_here(world, key)
    assert (file["filename"], file["size"]) == ("a.bin", 2)
    content = await world["admin"].get(f"/api/v1/attachments/{file['id']}/content")
    assert content.content == b"\x00\x01"
    assert linked.remote.count() == 1  # It was not sent back.
    assert linked.lab.faults.writes == []


async def test_nothing_happens_without_changes(linked: Linked) -> None:
    """Whatever the other system makes of our texts, they must not go back and forth."""
    world = linked.world
    key = await pair(linked, description="Text  \n\n- one\n- two\n\n\n* three\n\n`x`  _y_ <b>&amp;")
    await comment_here(world, key, "- a\n- b")
    await linked.lab.settle()
    await linked.lab.settle()
    before_here, before_there = await here(world, key), await linked.there(key)
    linked.lab.faults.calls.clear()
    for _ in range(3):
        await linked.mark_due(key)
        await linked.lab.settle()
        linked.lab.later(minutes=10)
    assert linked.lab.faults.writes == []
    assert await here(world, key) == before_here
    assert await linked.there(key) == before_there
    assert len(await comments_here(world, key)) == len(await linked.comments_there(key)) == 1


async def test_our_text_is_not_replaced_by_what_they_made_of_it(linked: Linked) -> None:
    text = "- one\n- two  \n\n\n**three**"
    key = await pair(linked, description=text)
    await edit_here(linked.world, key, title="New title")
    await linked.lab.settle()
    linked.remote.edit((await linked.there(key)).id, {linked.title: "Newer title"})
    await linked.lab.settle()
    ticket = await here(linked.world, key)
    assert (ticket["title"], ticket["description"]) == ("Newer title", text)


# Changing


async def test_changes_go_both_ways(linked: Linked) -> None:
    world = linked.world
    key = await pair(linked)
    remote_id = (await linked.there(key)).id
    await edit_here(world, key, title="Changed here", description="New")
    await world.set_status(key, "Waiting")
    await linked.lab.settle()
    await check_same(linked, key)
    assert (await linked.there(key)).fields[linked.description] == "New"

    _, resolved = linked.pairs["status"][3 if len(linked.pairs["status"]) > 3 else -1]
    linked.remote.edit(remote_id, {linked.title: "Changed there", linked.status: resolved})
    await linked.lab.settle()
    await check_same(linked, key)
    assert (await here(world, key))["title"] == "Changed there"
    history = (await world["admin"].get(f"/api/v1/tickets/{key}/history")).json()
    assert history[-1]["actor"]["name"] == "Remote"


async def test_different_fields_on_both_sides_at_once(linked: Linked) -> None:
    key = await pair(linked)
    linked.remote.edit((await linked.there(key)).id, {linked.title: "Title from there"})
    await edit_here(linked.world, key, description="Description from here")
    await linked.lab.settle()
    ours, theirs = await here(linked.world, key), await linked.there(key)
    assert ours["title"] == theirs.fields[linked.title] == "Title from there"
    assert ours["description"] == "Description from here"
    assert theirs.fields[linked.description] == "Description from here"


async def test_a_field_can_be_emptied_on_both_sides(linked: Linked) -> None:
    key = await pair(linked, description="Something")
    await edit_here(linked.world, key, description="")
    await linked.lab.settle()
    assert (await linked.there(key)).fields[linked.description] is None
    remote_id = (await linked.there(key)).id
    linked.remote.edit(remote_id, {linked.description: "Something else"})
    await linked.lab.settle()
    linked.remote.edit(remote_id, {linked.description: None})
    await linked.lab.settle()
    assert (await here(linked.world, key))["description"] == ""


@pytest.mark.parametrize(
    ("rule", "last", "winner"),
    [
        ("local", "there", "here"),
        ("remote", "here", "there"),
        ("newest", "here", "here"),
        ("newest", "there", "there"),
    ],
)
async def test_the_same_field_on_both_sides(
    lab: Lab, remote: FakeRemote, rule: str, last: str, winner: str
) -> None:
    linked = await lab.connect(remote, conflict=rule)
    key = await pair(linked)
    remote_id = (await linked.there(key)).id

    for side in ("there", "here") if last == "here" else ("here", "there"):
        if rule == "newest":
            await asyncio.sleep(1.1)  # Some systems only know whole seconds.
        if side == "here":
            await edit_here(linked.world, key, title="Edited here")
        else:
            linked.remote.edit(remote_id, {linked.title: "Edited there"})
    await linked.lab.settle()
    await check_same(linked, key)
    assert (await here(linked.world, key))["title"] == f"Edited {winner}"


async def test_the_same_change_on_both_sides_is_no_conflict(lab: Lab, remote: FakeRemote) -> None:
    linked = await lab.connect(remote, conflict="ask")
    key = await pair(linked)
    await edit_here(linked.world, key, title="Same")
    linked.remote.edit((await linked.there(key)).id, {linked.title: "Same"})
    lab.faults.calls.clear()
    await linked.lab.settle()
    assert lab.faults.writes == []
    assert await linked.request("GET", "/api/v1/integrations/conflicts") == []


@pytest.mark.parametrize("side", ["local", "remote"])
async def test_a_person_decides(lab: Lab, remote: FakeRemote, side: str) -> None:
    linked = await lab.connect(remote, conflict="ask")
    world = linked.world
    key = await pair(linked)
    remote_id = (await linked.there(key)).id
    await edit_here(world, key, title="Ours")
    remote.edit(remote_id, {linked.title: "Theirs"})
    await comment_here(world, key, "Unrelated")
    await lab.settle()
    # Nothing is overwritten, and the rest goes on.
    assert (await here(world, key))["title"] == "Ours"
    assert (await linked.there(key)).fields[linked.title] == "Theirs"
    assert len(await linked.comments_there(key)) == 1

    [old] = await linked.request("GET", "/api/v1/integrations/conflicts")
    assert (old["local_text"], old["remote_text"], old["ticket_key"]) == ("Ours", "Theirs", key)
    remote.edit(remote_id, {linked.title: "Theirs, again"})
    await lab.settle()
    [new] = await linked.request("GET", "/api/v1/integrations/conflicts")
    assert (new["id"], new["remote_text"]) == (old["id"], "Theirs, again")

    url = f"/api/v1/tickets/{key}/conflicts/{new['id']}"
    stale = await world["agent"].post(url, json={"side": side, "revision": old["revision"]})
    assert stale.status_code == 409
    chosen = await world["agent"].post(url, json={"side": side, "revision": new["revision"]})
    assert chosen.status_code == 204
    remote.fail_next("timeout", writes=True)  # The decision survives a failure.
    await lab.settle()
    await check_same(linked, key)
    title = "Ours" if side == "local" else "Theirs, again"
    assert (await here(world, key))["title"] == title
    assert await linked.request("GET", "/api/v1/integrations/conflicts") == []


async def test_a_decision_about_an_old_value_does_not_count(lab: Lab, remote: FakeRemote) -> None:
    linked = await lab.connect(remote, conflict="ask")
    world = linked.world
    key = await pair(linked)
    remote_id = (await linked.there(key)).id
    await edit_here(world, key, title="Ours")
    remote.edit(remote_id, {linked.title: "Theirs"})
    await lab.settle()
    [conflict] = await linked.request("GET", "/api/v1/integrations/conflicts")
    remote.edit(remote_id, {linked.title: "Something nobody has seen"})
    await world["agent"].post(
        f"/api/v1/tickets/{key}/conflicts/{conflict['id']}",
        json={"side": "local", "revision": conflict["revision"]},
    )
    await lab.settle()
    assert (await linked.there(key)).fields[linked.title] == "Something nobody has seen"
    [conflict] = await linked.request("GET", "/api/v1/integrations/conflicts")
    assert (conflict["choice"], conflict["remote_text"]) == (None, "Something nobody has seen")


async def test_an_edit_here_while_it_is_synchronised(linked: Linked) -> None:
    """After everything was read there, and after something was written there."""
    world, faults = linked.world, linked.lab.faults
    key = await pair(linked)
    remote_id = (await linked.there(key)).id

    for moment in ("list_comments", "update_ticket"):
        pending: list[Awaitable[None]] = []
        real = linked.remote.connector

        def connector(moment: str = moment, pending: list[Any] = pending, real: Any = real) -> Any:
            inner = real()
            original = getattr(inner, moment)

            async def during(*args: Any) -> Any:
                result = await original(*args)
                if not pending:
                    pending.append(edit_here(world, key, title=f"During {moment}"))
                    await pending[0]
                return result

            setattr(inner, moment, during)
            return inner

        await edit_here(world, key, description=f"Before {moment}")
        linked.remote.edit(remote_id, {linked.status: linked.pairs["status"][1][1]})
        linked.remote.connector = connector  # type: ignore[method-assign]
        await linked.lab.settle()
        linked.remote.connector = real  # type: ignore[method-assign]
        assert pending
        # Without asking there, which would also lead to this ticket.
        await linked.lab.settle(poll=False)
        ours, theirs = await here(world, key), await linked.there(key)
        assert ours["title"] == theirs.fields[linked.title] == f"During {moment}"
        assert theirs.fields[linked.description] == f"Before {moment}"
    assert "update_ticket" in faults.calls


# Comments and files


async def test_comments_and_files_go_both_ways_once(linked: Linked) -> None:
    world = linked.world
    key = await pair(linked)
    remote_id = (await linked.there(key)).id
    await comment_here(world, key, "Ours 1")
    linked.remote.comment(remote_id, "Theirs 1", internal=False)
    await attach_here(world, key, "ours.txt", b"ours")
    linked.remote.attach(remote_id, "theirs.txt", b"theirs")
    await linked.lab.settle()
    await comment_here(world, key, "Ours 2")
    for _ in range(3):
        await linked.mark_due(key)
        await linked.lab.settle()
    assert Counter(item["body"] for item in await comments_here(world, key)) == Counter(
        ["Ours 1", "Theirs 1", "Ours 2"]
    )
    there = [item.body for item in await linked.comments_there(key)]
    assert len(there) == 3
    assert [text in body for text, body in zip(["Ours 1", "Ours 2"],
            [b for b in there if "Ours" in b], strict=True)] == [True, True]  # fmt: skip
    files = await linked.remote.connector().list_attachments(remote_id)
    assert sorted(file.filename for file in files) == ["ours.txt", "theirs.txt"]
    ours = [file["filename"] for file in await files_here(world, key)]
    assert sorted(ours) == ["ours.txt", "theirs.txt"]


async def test_internal_notes_stay_here_by_default(linked: Linked) -> None:
    world = linked.world
    key = await world.ticket(by="agent", title="Shared")
    await comment_here(world, key, "Secret before", internal=True)
    await attach_here(world, key, "secret.txt", b"x", internal=True)
    await linked.lab.settle()
    await comment_here(world, key, "Secret after", internal=True)
    await comment_here(world, key, "Public")
    await linked.lab.settle()
    [comment] = await linked.comments_there(key)
    assert "Public" in comment.body
    assert await linked.remote.connector().list_attachments((await linked.there(key)).id) == []


async def test_internal_notes_are_sent_as_such_if_that_is_wanted(
    lab: Lab, remote: FakeRemote
) -> None:
    linked = await lab.connect(remote)
    world = lab.world
    key = await pair(linked)
    await comment_here(world, key, "Written when notes stayed here", internal=True)
    url = f"{LINKS}/{linked.link_id}"
    response = await world["admin"].patch(url, json={"send_internal": True})
    if not remote.connector().capabilities.internal_comments:
        assert response.status_code == 409
        return
    assert response.status_code == 200
    await comment_here(world, key, "Secret", internal=True)
    await attach_here(world, key, "secret.txt", b"x", internal=True)
    await lab.settle()
    [comment] = await linked.comments_there(key)
    assert comment.internal
    assert "Secret" in comment.body
    assert await remote.connector().list_attachments((await linked.there(key)).id) == []


async def test_a_project_that_refuses_internal_notes(lab: Lab, remote: FakeRemote) -> None:
    """Although its system has them in general."""
    if not remote.connector().capabilities.internal_comments:
        pytest.skip("not supported")
    linked = await lab.connect(remote)
    world = lab.world
    key = await pair(linked)
    await linked.request("PATCH", f"{LINKS}/{linked.link_id}", {"send_internal": True})

    def refuse(name: str, _: tuple[Any, ...], internal: bool) -> None:
        if name == "add_comment" and internal:
            raise RemoteRejected("this project has no internal comments")

    lab.faults.on_call = refuse
    await comment_here(world, key, "Secret", internal=True)
    await comment_here(world, key, "Public")
    await edit_here(world, key, title="Changed")
    await lab.settle()
    await check_same(linked, key)
    assert ["Public" in comment.body for comment in await linked.comments_there(key)] == [True]
    [link] = (await world["agent"].get(f"/api/v1/tickets/{key}/links")).json()
    assert "this project has no internal comments" in link["problems"][0]
    lab.faults.calls.clear()
    await linked.mark_due(key)
    await lab.settle()
    assert lab.faults.writes == []
    shown = await linked.request("GET", f"{CONNECTIONS}/{linked.connection_id}")
    assert shown["health"] == "ok"


async def test_their_internal_comments_are_never_shown_to_customers(linked: Linked) -> None:
    world = linked.world
    key = await world.ticket(by="customer", title="Shared")
    await linked.lab.settle()
    remote_id = (await linked.there(key)).id
    linked.remote.comment(remote_id, "For customers", internal=False)
    linked.remote.comment(remote_id, "Not for customers", internal=True)
    linked.remote.attach(remote_id, "maybe.txt", b"x")
    await linked.lab.settle()
    assert [item["body"] for item in await comments_here(world, key, "customer")] == [
        "For customers"
    ]
    internal = [f.internal for f in await linked.remote.connector().list_attachments(remote_id)]
    assert len(await files_here(world, key, "customer")) == internal.count(False)
    assert len(await files_here(world, key)) == 1


# Webhooks and asking


async def test_webhooks_in_any_number_and_order(linked: Linked) -> None:
    if not linked.remote.connector().capabilities.webhooks:
        pytest.skip("not supported")
    first = linked.create_there("One")
    second = linked.create_there("Two")
    linked.remote.comment(first, "Hello", internal=False)
    for remote_id in (second, first, first, second, first):
        assert (await linked.send_webhook(remote_id)).status_code == 202
    await linked.lab.settle(poll=False)
    old = linked.remote.webhook(first)
    linked.remote.edit(first, {linked.title: "One, changed"})
    await linked.send_webhook(first)
    await linked.lab.settle(poll=False)
    await linked.world["customer"].post(
        f"{CONNECTIONS}/{linked.connection_id}/webhook", content=old.body, headers=old.headers
    )
    await linked.lab.settle(poll=False)
    key = await linked.key_of(first)
    assert len(await linked.keys_here()) == 2
    assert (await here(linked.world, key))["title"] == "One, changed"
    assert len(await comments_here(linked.world, key)) == 1
    assert linked.lab.faults.writes == []


async def test_a_webhook_that_claims_a_deletion_is_checked(linked: Linked) -> None:
    if not linked.remote.connector().capabilities.webhooks:
        pytest.skip("not supported")
    key = await pair(linked)
    await linked.send_webhook((await linked.there(key)).id, "deleted")
    await linked.lab.settle(poll=False)
    [link] = (await linked.world["agent"].get(f"/api/v1/tickets/{key}/links")).json()
    assert (link["review"], link["problems"]) == (None, [])


async def test_everything_is_found_without_webhooks(linked: Linked) -> None:
    key = await pair(linked)
    remote_id = (await linked.there(key)).id
    new = linked.create_there("New there")
    linked.remote.comment(remote_id, "Missed", internal=False)
    await linked.lab.settle()
    assert [item["body"] for item in await comments_here(linked.world, key)] == ["Missed"]
    assert (await here(linked.world, await linked.key_of(new)))["title"] == "New there"


# Failures


async def test_the_answer_to_a_creation_is_lost(linked: Linked) -> None:
    for after_effect in (False, True):
        before = linked.remote.count()
        key = await linked.world.ticket(by="agent", title="Shared")
        linked.remote.fail_next("timeout", after_effect=after_effect, writes=True)
        await linked.lab.settle()
        assert linked.remote.count() == before + 1
        await check_same(linked, key)
    assert len(await linked.keys_here()) == 2


async def test_a_creation_is_found_only_after_a_while(linked: Linked) -> None:
    remote, lab = linked.remote, linked.lab
    remote.delayed_search = True
    key = await linked.world.ticket(by="agent", title="Shared")
    remote.fail_next("timeout", after_effect=True, writes=True)
    for _ in range(4):
        await lab.run_due()
        await lab.poll()
        lab.later(seconds=SETTLE.total_seconds() / 5)
    assert remote.count() == 1
    remote.delayed_search = False
    await lab.settle()
    assert remote.count() == 1
    assert await linked.keys_here() == [key]
    await check_same(linked, key)


async def test_a_webhook_for_a_creation_whose_answer_was_lost(linked: Linked) -> None:
    """The ticket must not come back here as a new one."""
    remote, lab = linked.remote, linked.lab
    if not remote.connector().capabilities.webhooks:
        pytest.skip("not supported")
    other = linked.create_there("A real one from there")
    key = await linked.world.ticket(by="agent", title="Shared")
    remote.fail_next("timeout", after_effect=True, writes=True)
    await lab.run_due()
    scope = remote.scope
    changed = await remote.connector().list_changed(scope, lab_start(), None)
    for item in changed.items:
        await linked.send_webhook(item.ticket_id)
    await lab.settle()
    assert remote.count() == 2
    assert sorted(await linked.keys_here()) == sorted([key, await linked.key_of(other)])
    await check_same(linked, key)


def lab_start() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC) - timedelta(minutes=5)


async def test_the_answer_to_a_comment_or_file_is_lost(linked: Linked) -> None:
    world = linked.world
    key = await pair(linked)
    for number, after_effect in enumerate((False, True)):
        await comment_here(world, key, f"- Comment **{number}**\n- [link](https://a.example)")
        linked.remote.fail_next("timeout", after_effect=after_effect, writes=True)
        await linked.lab.settle()
        await attach_here(world, key, f"file{number}.txt", b"x")
        linked.remote.fail_next("timeout", after_effect=after_effect, writes=True)
        await linked.lab.settle()
        await linked.mark_due(key)
        await linked.lab.settle()
        assert len(await linked.comments_there(key)) == number + 1
        assert len(await comments_here(world, key)) == number + 1
        files = await linked.remote.connector().list_attachments((await linked.there(key)).id)
        assert len(files) == len(await files_here(world, key)) == number + 1


async def test_a_comment_or_file_is_found_only_after_a_while(linked: Linked) -> None:
    world, lab = linked.world, linked.lab
    key = await pair(linked)
    is_late = True
    real = linked.remote.connector

    def connector() -> Any:
        inner = real()
        for name in ("list_comments", "list_attachments"):

            def later(original: Any) -> Any:
                async def listed(ticket_id: str) -> Any:
                    found = await original(ticket_id)
                    return [] if is_late else found

                return listed

            setattr(inner, name, later(getattr(inner, name)))
        return inner

    linked.remote.connector = connector  # type: ignore[method-assign]
    for number, write in enumerate(("add_comment", "add_attachment")):
        is_late = True
        if write == "add_comment":
            await comment_here(world, key, "Once")
        else:
            await attach_here(world, key, "once.txt", b"once")
        linked.remote.fail_next("timeout", after_effect=True, writes=True)
        lab.faults.calls.clear()
        for _ in range(4):
            await lab.run_due()
            await linked.mark_due(key)
            lab.later(seconds=SETTLE.total_seconds() / 5)
        assert lab.faults.writes == [write], number
        is_late = False
        await lab.settle()
        assert lab.faults.writes == [write]
    files = await real().list_attachments((await linked.there(key)).id)
    assert len(files) == len(await linked.comments_there(key)) == 1


async def test_the_answer_to_a_change_is_lost(lab: Lab, remote: FakeRemote) -> None:
    linked = await lab.connect(remote, conflict="ask")
    key = await pair(linked)
    for after_effect in (False, True):
        text = f"- one\n- two {after_effect}"
        await edit_here(linked.world, key, description=text)
        remote.fail_next("timeout", after_effect=after_effect, writes=True)
        await lab.settle()
        assert (await here(linked.world, key))["description"] == text
        assert str(after_effect) in str((await linked.there(key)).fields[linked.description])
        # Our own change must not look like one of theirs.
        assert await linked.request("GET", "/api/v1/integrations/conflicts") == []


async def test_a_rate_limit_pauses_everything_for_a_while(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    keys = [await world.ticket(by="agent", title=f"Ticket {number}") for number in range(3)]
    linked.remote.fail_next("rate_limit")
    lab.faults.calls.clear()
    await lab.run_due()
    assert len(lab.faults.calls) == 1
    await lab.run_due()
    await lab.poll()
    assert len(lab.faults.calls) == 1
    shown = await linked.request("GET", f"{CONNECTIONS}/{linked.connection_id}")
    assert (shown["health"], shown["waiting"]) == ("limited", 3)
    await lab.settle()
    assert linked.remote.count() == 3
    for key in keys:
        await check_same(linked, key)


async def test_an_outage_delays_but_loses_nothing(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    key = await pair(linked)
    await edit_here(world, key, title="Changed")
    await comment_here(world, key, "Hello")
    for _ in range(4):
        linked.remote.fail_next("server_error")
    await lab.run_due()
    shown = await linked.request("GET", f"{CONNECTIONS}/{linked.connection_id}")
    assert shown["health"] == "degraded"
    issues = await linked.request("GET", "/api/v1/integrations/issues")
    assert [item["ticket_key"] for item in issues["items"]] == [key]
    assert await lab.run_due() == 0  # Not again at once.
    await lab.settle()
    await check_same(linked, key)
    assert len(await linked.comments_there(key)) == 1
    lab.later(minutes=2)
    await linked.mark_due(key)
    await lab.settle()
    shown = await linked.request("GET", f"{CONNECTIONS}/{linked.connection_id}")
    assert (shown["health"], shown["problems"]) == ("ok", 0)


async def test_refused_credentials_pause_the_connection(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    key = await pair(linked)
    await edit_here(world, key, title="Changed")
    linked.remote.fail_next("unauthorized")
    await lab.run_due()
    url = f"{CONNECTIONS}/{linked.connection_id}"
    shown = await linked.request("GET", url)
    assert (shown["health"], shown["pause_reason"]) == ("paused", "authentication")
    lab.faults.calls.clear()
    lab.later(days=2)
    new = await world.ticket(by="agent", title="Made during the pause")
    remote_id = linked.create_there("From there during the pause")
    await lab.run_due()
    await lab.poll()
    assert lab.faults.calls == []
    await linked.request("PATCH", url, {"paused": False})
    await lab.settle()
    await check_same(linked, key)
    await check_same(linked, new)
    assert await linked.key_of(remote_id)


async def test_one_refused_field_does_not_stop_the_others(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    key = await pair(linked)
    status = linked.status

    def refuse(name: str, args: tuple[Any, ...], _: bool) -> None:
        if name == "update_ticket" and status in args[1]:
            raise RemoteRejected("the workflow does not allow this")

    lab.faults.on_call = refuse
    await edit_here(world, key, title="Changed")
    await world.set_status(key, "Waiting")
    await lab.settle()
    theirs = await linked.there(key)
    assert theirs.fields[linked.title] == "Changed"
    [link] = (await world["agent"].get(f"/api/v1/tickets/{key}/links")).json()
    assert "the workflow does not allow this" in link["problems"][0]

    # It is not tried again and again, not even if something else changes.
    lab.faults.calls.clear()
    await comment_here(world, key, "Hello")
    await lab.settle()
    assert lab.faults.writes == ["add_comment"]
    lab.faults.on_call = None
    await lab.settle()
    assert lab.faults.writes == ["add_comment"]

    external = await linked.external(key)
    await linked.request("POST", f"/api/v1/integrations/tickets/{external.id}/retry")
    await lab.settle()
    await check_same(linked, key)
    issues = await linked.request("GET", "/api/v1/integrations/issues")
    assert issues == {"items": [], "total": 0}


async def test_a_refused_creation_and_comment_can_be_tried_again(linked: Linked) -> None:
    lab, world = linked.lab, linked.world

    def refuse(name: str, *_: object) -> None:
        if name in ("create_ticket", "add_comment"):
            raise RemoteRejected("a field is missing")

    lab.faults.on_call = refuse
    key = await world.ticket(by="agent", title="Shared")
    await lab.settle()
    await lab.settle()
    assert lab.faults.writes == ["create_ticket"]
    retry = f"{CONNECTIONS}/{linked.connection_id}/retry"
    lab.faults.on_call = None
    await linked.request("POST", retry)
    await lab.settle()
    assert linked.remote.count() == 1
    lab.faults.on_call = refuse
    await comment_here(world, key, "Hello")
    await lab.settle()
    issues = await linked.request("GET", "/api/v1/integrations/issues")
    assert "a field is missing" in issues["items"][0]["problems"][0]
    lab.faults.on_call = None
    await linked.mark_due(key)
    await lab.settle()
    assert await linked.comments_there(key) == []
    await linked.request("POST", retry)
    await lab.settle()
    assert len(await linked.comments_there(key)) == 1


async def test_a_bug_in_one_ticket_does_not_stop_the_others(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    first = await pair(linked)
    second = await pair(linked)
    bad = (await linked.there(first)).id

    def break_one(_: str, args: tuple[Any, ...], internal: bool) -> None:
        if args and args[0] == bad:
            raise KeyError("secret-token")

    lab.faults.on_call = break_one
    for key in (first, second):
        await edit_here(world, key, title="Changed")
    await lab.run_due()
    await check_same(linked, second)
    [link] = (await world["agent"].get(f"/api/v1/tickets/{first}/links")).json()
    assert "KeyError" in link["problems"][0]
    assert "secret-token" not in link["problems"][0]
    lab.faults.on_call = None
    await lab.settle()
    await check_same(linked, first)


# Deletion, and the rest


async def test_deletion_is_never_copied(linked: Linked) -> None:
    lab, world = linked.lab, linked.world
    key = await pair(linked)
    linked.remote.delete((await linked.there(key)).id)
    await linked.mark_due(key)
    await lab.settle()
    assert (await here(world, key))["title"] == "Shared"
    [link] = (await world["agent"].get(f"/api/v1/tickets/{key}/links")).json()
    assert link["review"] == "deleted"
    await edit_here(world, key, title="Still works")
    lab.faults.calls.clear()
    await lab.settle()
    assert lab.faults.writes == []
    assert linked.remote.count() == 0

    external = await linked.external(key)
    await linked.request("POST", f"/api/v1/integrations/tickets/{external.id}/detach")
    assert (await world["agent"].get(f"/api/v1/tickets/{key}/links")).json() == []
    issues = await linked.request("GET", "/api/v1/integrations/issues")
    assert issues["total"] == 0


async def test_a_ticket_in_two_systems(lab: Lab, remote: FakeRemote) -> None:
    first = await lab.connect(remote, "First")
    second = await lab.connect(MemoryFakeRemote(), "Second")
    world = lab.world
    key = await world.ticket(by="agent", title="Everywhere")
    await lab.settle()
    assert (first.remote.count(), second.remote.count()) == (1, 1)
    theirs = (await first.there(key)).id
    first.remote.edit(theirs, {first.title: "Changed in the first"})
    first.remote.comment(theirs, "Said in the first", internal=False)
    first.remote.comment(theirs, "Secret of the first", internal=True)
    await lab.settle()
    await check_same(first, key)
    await check_same(second, key)
    [comment] = await second.comments_there(key)
    assert "Said in the first" in comment.body
    second.remote.comment((await second.there(key)).id, "Said in the second", internal=False)
    await lab.settle()
    assert len(await first.comments_there(key)) == 3
    assert len(await second.comments_there(key)) == 2

    # And one that begins in the first also gets to the second.
    new = first.create_there("New in the first")
    await lab.settle()
    key = await first.key_of(new)
    assert (await second.there(key)).fields[second.title] == "New in the first"
    assert (first.remote.count(), second.remote.count()) == (2, 2)
    lab.faults.calls.clear()
    for linked in (first, second):
        await linked.mark_due(key)
    await lab.settle()
    assert lab.faults.writes == []


async def test_a_comment_from_a_system_whose_clock_is_behind(lab: Lab) -> None:
    """It must also reach the other one, although it seems older than the link to that."""
    remote = MemoryFakeRemote()
    first = await lab.connect(remote, "First")
    second = await lab.connect(MemoryFakeRemote(), "Second")
    key = await lab.world.ticket(by="agent", title="Everywhere")
    await lab.settle()
    theirs = (await first.there(key)).id
    remote.comment(theirs, "Said in the first", internal=False)
    remote.attach(theirs, "first.txt", b"first")
    with remote.state() as state:
        state.tickets[theirs].comments[0].created_at -= timedelta(hours=1)
        state.tickets[theirs].files[0].created_at -= timedelta(hours=1)
    await lab.settle()
    assert len(await second.comments_there(key)) == 1
    files = await second.remote.connector().list_attachments((await second.there(key)).id)
    public = [f for f in await files_here(lab.world, key) if f["visibility"] == "public"]
    assert len(files) == len(public) == 1


async def test_incoming_only_never_writes_there(lab: Lab, remote: FakeRemote) -> None:
    linked = await lab.connect(remote, direction="in")
    world = lab.world
    remote_id = linked.create_there()
    await world.ticket(by="agent", title="Only here")
    await lab.settle()
    key = await linked.key_of(remote_id)
    await edit_here(world, key, description="Changed here")
    await comment_here(world, key, "Said here")
    await attach_here(world, key, "a.txt", b"a")
    await lab.settle()
    remote.edit(remote_id, {linked.title: "Changed there"})
    await lab.settle()
    assert (await here(world, key))["title"] == "Changed there"
    assert (await here(world, key))["description"] == "Changed here"
    assert lab.faults.writes == []
    assert remote.count() == 1

    # What was said while it stayed here does not leave later.
    lab.later(seconds=1)
    await linked.request("PATCH", f"{LINKS}/{linked.link_id}", {"direction": "both"})
    await linked.mark_due(key)
    await lab.settle()
    assert await linked.comments_there(key) == []
    assert await remote.connector().list_attachments(remote_id) == []


async def test_outgoing_only_never_changes_anything_here(lab: Lab, remote: FakeRemote) -> None:
    linked = await lab.connect(remote, direction="out")
    key = await pair(linked)
    linked.create_there("Only there")
    remote_id = (await linked.there(key)).id
    remote.edit(remote_id, {linked.title: "Changed there"})
    remote.comment(remote_id, "Said there", internal=False)
    await linked.mark_due(key)
    await lab.settle()
    assert await linked.keys_here() == [key]
    assert (await here(lab.world, key))["title"] == "Shared"
    assert await comments_here(lab.world, key) == []
    await edit_here(lab.world, key, title="Changed here")
    await lab.settle()
    await check_same(linked, key)


# A worker can die at any moment


async def _attachment_names(linked: Linked, key: str) -> list[str]:
    files = await linked.remote.connector().list_attachments((await linked.there(key)).id)
    return sorted(file.filename for file in files)


async def new_here(linked: Linked) -> Callable[[], Awaitable[str]]:
    key = await linked.world.ticket(by="agent", title="New", description="- a\n- b  \n\nc")
    await linked.world.set_status(key, "Open")
    await comment_here(linked.world, key, "First *comment*")
    await comment_here(linked.world, key, "Second comment")
    await comment_here(linked.world, key, "Secret", internal=True)
    await attach_here(linked.world, key, "ours.txt", b"ours")

    async def check() -> str:
        assert [("First" in c.body, "Second" in c.body) for c in
                await linked.comments_there(key)] == [(True, False), (False, True)]  # fmt: skip
        assert len(await comments_here(linked.world, key)) == 3
        assert await _attachment_names(linked, key) == ["ours.txt"]
        assert len(await files_here(linked.world, key)) == 1
        return key

    return check


async def new_there(linked: Linked) -> Callable[[], Awaitable[str]]:
    remote_id = linked.create_there("New", **{linked.description: "- a\n- b"})
    linked.remote.comment(remote_id, "First", internal=False)
    linked.remote.comment(remote_id, "Secret", internal=True)
    linked.remote.attach(remote_id, "theirs.txt", b"theirs")

    async def check() -> str:
        key = await linked.key_of(remote_id)
        assert [(c["body"], c["visibility"]) for c in await comments_here(linked.world, key)] == [
            ("First", "public"),
            ("Secret", "internal"),
        ]
        assert len(await linked.comments_there(key)) == 2
        assert [f["filename"] for f in await files_here(linked.world, key)] == ["theirs.txt"]
        assert await _attachment_names(linked, key) == ["theirs.txt"]
        return key

    return check


async def changed_on_both_sides(linked: Linked) -> Callable[[], Awaitable[str]]:
    world = linked.world
    key = await pair(linked, description="Old")
    remote_id = (await linked.there(key)).id
    await edit_here(world, key, description="- new\n- text", priority="high")
    await comment_here(world, key, "Ours")
    await attach_here(world, key, "ours.txt", b"ours")
    linked.remote.edit(remote_id, {linked.title: "Title from there"})
    linked.remote.comment(remote_id, "Theirs", internal=False)
    linked.remote.attach(remote_id, "theirs.txt", b"theirs")

    async def check() -> str:
        ticket = await here(world, key)
        assert ticket["title"] == "Title from there"
        assert ticket["description"] == "- new\n- text"
        assert "text" in str((await linked.there(key)).fields[linked.description])
        assert sorted(c["body"] for c in await comments_here(world, key)) == ["Ours", "Theirs"]
        assert len(await linked.comments_there(key)) == 2
        names = [file["filename"] for file in await files_here(world, key)]
        assert sorted(names) == ["ours.txt", "theirs.txt"]
        assert await _attachment_names(linked, key) == ["ours.txt", "theirs.txt"]
        return key

    return check


@pytest.mark.parametrize("prepare", [new_here, new_there, changed_on_both_sides])
async def test_a_worker_dies_after_every_single_step(
    lab: Lab, remote: FakeRemote, prepare: Callable[[Linked], Awaitable[Any]]
) -> None:
    # With this rule, the engine would ask if it took its own change for one of theirs.
    linked = await lab.connect(remote, conflict="ask")
    faults = lab.faults

    check = await prepare(linked)
    await lab.poll()
    faults.points = 0
    await lab.settle()
    points = faults.points
    await check()
    assert points > 8

    for point in range(1, points + 1):
        tickets_here, tickets_there = len(await linked.keys_here()), remote.count()
        check = await prepare(linked)
        is_pair = prepare is changed_on_both_sides
        await lab.poll()
        faults.points, faults.kill_at = 0, point
        step = ""
        try:
            await lab.settle()
        except Killed as killed:
            step = f"killed at {point}, after {killed}"
        faults.kill_at = None
        # A webhook or a poll can come before anyone has noticed.
        await lab.poll()
        lab.later(seconds=LEASE.total_seconds() + 1)
        await lab.settle()
        key = await check()
        await check_same(linked, key)
        assert len(await linked.keys_here()) == min(tickets_here + 1, 100), step
        assert remote.count() == tickets_there + 1, step
        assert await linked.request("GET", "/api/v1/integrations/conflicts") == [], step
        faults.calls.clear()
        await linked.mark_due(key)
        await lab.settle()
        assert faults.writes == [], step
        assert is_pair or step


async def test_a_worker_that_was_thought_dead_comes_back(linked: Linked) -> None:
    """What it has read is older than what another one has done since."""
    world, lab = linked.world, linked.lab
    key = await pair(linked)
    link = await linked.external(key)
    remote_id = (await linked.there(key)).id
    real = linked.remote.connector
    has_slept = False

    def connector() -> Any:
        inner = real()
        original = inner.list_comments

        async def slow(ticket_id: str) -> Any:
            nonlocal has_slept
            if not has_slept:
                has_slept = True
                linked.remote.edit(remote_id, {linked.title: "Newer"})
                lab.later(seconds=LEASE.total_seconds() + 1)
                await linked.mark_due(key)
                await sync_ticket(link.id)
                assert (await here(world, key))["title"] == "Newer"
            return await original(ticket_id)

        inner.list_comments = slow  # type: ignore[method-assign]
        return inner

    linked.remote.connector = connector  # type: ignore[method-assign]
    await linked.mark_due(key)
    lab.faults.calls.clear()
    await sync_ticket(link.id)
    assert has_slept
    assert (await here(world, key))["title"] == "Newer"
    assert lab.faults.writes == []


async def test_two_runs_at_the_same_time(linked: Linked) -> None:
    """Such as when a worker is thought dead, but is only slow."""
    key = await linked.world.ticket(by="agent", title="Shared")
    await comment_here(linked.world, key, "Hello")
    link = await linked.external(key)
    await asyncio.gather(*(sync_ticket(link.id) for _ in range(5)))
    await linked.lab.settle()
    assert linked.remote.count() == 1
    assert len(await linked.comments_there(key)) == 1


# Everything at once


class Story:
    """Random things that happen on both sides. Every text is unique, to find it again."""

    def __init__(self, linked: Linked, seed: int) -> None:
        self.linked = linked
        self.random = random.Random(seed)  # noqa: S311 - must be repeatable
        self.keys: list[str] = []
        self.remote_ids: list[str] = []
        self.made_there: list[str] = []
        self.number = 0
        self.said: dict[str, tuple[str, bool]] = {}
        """Where each text was written, and whether as an internal one."""
        self.files: list[str] = []
        self.secret_files: list[str] = []

    def text(self) -> str:
        self.number += 1
        return f"word{self.number:04d}x"

    async def step(self) -> None:
        linked, world = self.linked, self.linked.world
        options: list[Callable[[], Awaitable[None]]] = [self.create_here, self.create_there]
        if self.keys:
            options += [self.edit_here, self.say_here, self.say_here, self.attach_here]
        if self.remote_ids:
            options += [self.edit_there, self.say_there, self.say_there, self.attach_there]
            options += [self.hook]
        options += [self.fail, self.work, self.work, self.work]
        assert world
        await self.random.choice(options)()
        await self.learn(linked)

    async def learn(self, linked: Linked) -> None:
        """Both sides also work on what came from the other one."""
        self.keys = await linked.keys_here()
        # The connector is not asked, as that would use up the planned failures.
        self.remote_ids = sorted({*self.made_there, *await linked.known_there()})

    async def create_here(self) -> None:
        if len(self.keys) < 8:
            await self.linked.world.ticket(by="agent", title=self.text())

    async def create_there(self) -> None:
        if len(self.remote_ids) < 8:
            self.made_there.append(self.linked.create_there(self.text()))

    async def edit_here(self) -> None:
        key = self.random.choice(self.keys)
        change = self.random.choice(
            [
                {"title": self.text()},
                {"description": f"- {self.text()}\n- b  \n\n{self.text()}"},
                {"priority": self.random.choice(self.linked.pairs["priority"])[0]}
                if "priority" in self.linked.pairs
                else {"title": self.text()},
                {"status_id": self.random.choice(self.linked.pairs["status"])[0]},
            ]
        )
        await edit_here(self.linked.world, key, **change)

    async def edit_there(self) -> None:
        linked = self.linked
        change = self.random.choice(
            [
                {linked.title: self.text()},
                {linked.description: f"{self.text()}\n\n- {self.text()}"},
                {linked.status: self.random.choice(linked.pairs["status"])[1]},
            ]
        )
        linked.remote.edit(self.random.choice(self.remote_ids), dict(change))

    async def say_here(self) -> None:
        text, internal = self.text(), self.random.random() < 0.4
        self.said[text] = ("here", internal)
        await comment_here(
            self.linked.world, self.random.choice(self.keys), f"**{text}**", internal=internal
        )

    async def say_there(self) -> None:
        text = self.text()
        remote_id = self.random.choice(self.remote_ids)
        can_hide = self.linked.remote.connector().capabilities.internal_comments
        internal = can_hide and self.random.random() < 0.4
        self.said[text] = ("there", internal)
        self.linked.remote.comment(remote_id, text, internal=internal)

    async def attach_here(self) -> None:
        name, internal = f"{self.text()}.txt", self.random.random() < 0.4
        (self.secret_files if internal else self.files).append(name)
        key = self.random.choice(self.keys)
        await attach_here(self.linked.world, key, name, name.encode(), internal=internal)

    async def attach_there(self) -> None:
        name = f"{self.text()}.txt"
        self.files.append(name)
        self.linked.remote.attach(self.random.choice(self.remote_ids), name, name.encode())

    async def hook(self) -> None:
        if self.linked.remote.connector().capabilities.webhooks:
            for _ in range(self.random.choice([1, 1, 2])):
                await self.linked.send_webhook(self.random.choice(self.remote_ids))

    async def fail(self) -> None:
        faults = self.linked.lab.faults
        if self.random.random() < 0.5:
            faults.points, faults.kill_at = 0, self.random.randrange(1, 30)
        else:
            self.linked.remote.fail_next(
                self.random.choice(["timeout", "server_error", "rate_limit"]),
                after_effect=self.random.random() < 0.5,
                writes=self.random.random() < 0.7,
            )

    async def work(self) -> None:
        lab = self.linked.lab
        lab.later(seconds=self.random.choice([0, 1, 40, 130, 400]))
        if self.linked.remote.whole_seconds:
            # Only our clock has been moved. Without this, something could happen there in the same
            # second as a change that we read minutes ago, which is impossible.
            await asyncio.sleep(1 - time.time() % 1)
        try:
            if self.random.random() < 0.5:
                await lab.poll()
            await lab.run_due()
        except Killed:
            pass

    async def finish(self) -> None:
        lab = self.linked.lab
        lab.faults.kill_at = None
        lab.later(hours=1)
        await lab.settle(patience=400)
        lab.later(minutes=20)
        await lab.settle(patience=400)


@pytest.mark.parametrize("seed", range(SEEDS))
async def test_random_stories_end_well(lab: Lab, remote: FakeRemote, seed: int) -> None:
    linked = await lab.connect(remote)
    story = Story(linked, seed)
    for _ in range(70):
        await story.step()
    await story.finish()

    keys = await linked.keys_here()
    assert len(keys) == remote.count()
    said_here: Counter[str] = Counter()
    said_there: Counter[str] = Counter()
    files_there: Counter[str] = Counter()
    files_at_home: Counter[str] = Counter()
    for key in keys:
        await check_same(linked, key)
        ticket, theirs = await here(lab.world, key), await linked.there(key)
        words = [word for word in str(ticket["description"]).split() if word.startswith("word")]
        assert all(word in str(theirs.fields[linked.description]) for word in words)
        for comment in await comments_here(lab.world, key):
            [text] = [text for text in story.said if text in comment["body"]]
            said_here[text] += 1
            assert (comment["visibility"] == "internal") is story.said[text][1]
        for item in await linked.comments_there(key):
            [text] = [text for text in story.said if text in item.body]
            said_there[text] += 1
            assert item.internal is story.said[text][1]
        files_at_home.update(file["filename"] for file in await files_here(lab.world, key))
        files_there.update(await _attachment_names(linked, key))
    assert said_here == Counter(story.said.keys())
    assert said_there == Counter(
        text for text, (side, internal) in story.said.items() if side == "there" or not internal
    )
    assert files_there == Counter(story.files)
    assert files_at_home == Counter(story.files + story.secret_files)

    lab.faults.calls.clear()
    for key in keys:
        await linked.mark_due(key)
    await lab.settle()
    assert lab.faults.writes == []


async def test_a_file_without_a_change_of_its_ticket_is_found(lab: Lab) -> None:
    """In ServiceNow, adding a file does not change the time of the ticket."""
    remote = FakeServiceNow()
    linked = await lab.connect(remote)
    start = datetime.now(UTC)
    remote.freeze(start)
    remote_id = linked.create_there()
    for _ in range(3):  # Long enough to ignore what was already read.
        await lab.settle()
        lab.later(seconds=130)
    remote.freeze(start + lab.offset)
    remote.attach(remote_id, "late.txt", b"late")
    await lab.settle()
    files = await files_here(lab.world, await linked.key_of(remote_id))
    assert [file["filename"] for file in files] == ["late.txt"]
