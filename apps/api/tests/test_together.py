"""Features that meet: one email sets off automation, notifications, webhooks and more email,
and all of them hear of what happens in another system, but not of its past."""

import pytest

import supportapp.worker  # noqa: F401 - registers every task
from conftest import World
from supportapp_connectors.testing import MemoryFakeRemote
from sync_harness import Lab, comment_here, here
from test_automation import HIGH, add_rule
from test_email import Post, body_of, mail, post
from test_notifications import news
from test_webhooks import Receiver, add, receiver, work

__all__ = ["post", "receiver"]  # Fixtures.


def note(text: str) -> dict[str, str]:
    return {"kind": "note", "text": text}


async def test_a_conversation_by_email(world: World, post: Post, receiver: Receiver) -> None:
    await add(world, receiver.url)
    await add_rule(
        world,
        actions=[
            {"kind": "assignee", "target": world.ids["agent"]},
            {
                "kind": "reply",
                "text": "Hello {{requester.name}}, we are looking at {{ticket.key}}.",
            },
        ],
    )

    await post.receive(mail("customer", "It smokes.", subject="The printer is broken"))
    await work()
    [ticket] = await post.tickets()
    key = ticket["key"]
    assert (ticket["requester"]["name"], ticket["assignee"]["name"]) == ("customer", "agent")
    [confirmation, automatic] = post.smtp.sent_to("customer@example.com")
    assert f"[{key}]" in str(confirmation["subject"])
    assert f"Hello customer, we are looking at {key}" in body_of(automatic).replace("\\", "")
    assert await news(world, "agent") == ["assigned"]

    mention = f"We will repair it, [@agent2](mention:{world.ids['agent2']}) comes tomorrow."
    await post.reply("agent", key, mention)
    await post.reply("agent", key, f"Bring water, [@agent2](mention:{world.ids['agent2']}).",
                     "internal")  # fmt: skip
    await work()
    assert await news(world, "agent2") == ["mentioned", "mentioned"]
    received = post.smtp.sent_to("customer@example.com")
    assert len(received) == 3, "the internal note was not sent"
    assert "We will repair it, @agent2 comes tomorrow." in body_of(received[-1])
    for message in [*received, *post.smtp.sent_to("agent2@example.com")]:
        assert "mention:" not in message.as_string()
    hooks = [(body["type"], body["data"].get("comment")) for body in receiver.bodies]
    texts = [comment["body"] for kind, comment in hooks if kind == "comment.created"]
    assert texts[-1] == "We will repair it, @agent2 comes tomorrow."
    assert not any("water" in text for text in texts), "internal notes are off by default"

    answer = mail("customer", "Thank you!", answers=received[-1])
    await post.receive(answer)
    await work()
    comments = await post.comments(key)
    assert (comments[-1]["author"]["name"], comments[-1]["body"]) == ("customer", "Thank you!")
    assert "commented" in await news(world, "agent")
    assert len(await post.tickets()) == 1
    assert len(post.smtp.sent_to("customer@example.com")) == 3, "nobody is sent their own words"


async def test_the_past_of_another_system_is_copied_silently(
    world: World, post: Post, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add(world, receiver.url)
    triggers = [{"kind": kind} for kind in ("created", "customer_reply", "staff_reply")]
    await add_rule(world, triggers=triggers, actions=[HIGH])
    remote = MemoryFakeRemote()
    ticket_id = remote.create(
        {"summary": "Old problem", "owner": "p-agent", "reporter": "p-customer"}
    )
    remote.comment(ticket_id, "Old answer", internal=False, email="agent@example.com")
    remote.comment(ticket_id, "Old question", internal=False, email="customer@example.com")
    remote.attach(ticket_id, "old.txt", b"old")

    lab = Lab(world, monkeypatch)
    linked = await lab.connect(remote, import_mode="all")
    await lab.settle()
    await work()
    [key] = await linked.keys_here()
    comments = await post.comments(key)
    assert [(item["author"]["name"], item["body"]) for item in comments] == [
        ("agent", "Old answer"),
        ("customer", "Old question"),
    ]
    assert (await here(world, key))["priority"] == "normal", "no rule has touched it"
    assert post.smtp.sent_to("customer@example.com") == []
    assert await news(world, "agent") == []
    assert receiver.bodies == []

    # From now on, everyone hears of it, as if it had been written here.
    remote.comment(ticket_id, "New answer", internal=False, email="agent@example.com")
    await lab.settle()
    await work()
    [message] = post.smtp.sent_to("customer@example.com")
    assert "New answer" in body_of(message)
    assert await news(world, "agent") == [], "nobody is told what they did themselves"
    assert (await here(world, key))["priority"] == "high", "rules react again"

    remote.comment(ticket_id, "New question", internal=False, email="customer@example.com")
    await lab.settle()
    await work()
    assert len(post.smtp.sent_to("customer@example.com")) == 1, "not their own words"
    assert await news(world, "agent") == ["commented"]
    hooks = [body["data"] for body in receiver.bodies if body["type"] == "comment.created"]
    assert [item["comment"]["body"] for item in hooks] == ["New answer", "New question"]
    assert all(item["origin"].startswith("sync:") for item in hooks)


async def test_rules_know_who_answered_in_another_system(
    world: World, post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_rule(
        world, name="C", triggers=[{"kind": "customer_reply"}], actions=[note("customer")]
    )
    await add_rule(world, name="S", triggers=[{"kind": "staff_reply"}], actions=[note("staff")])
    remote = MemoryFakeRemote()
    lab = Lab(world, monkeypatch)
    linked = await lab.connect(remote)
    ticket_id = linked.create_there("New", reporter="p-customer")
    await lab.settle()
    for email in ("agent@example.com", "customer@example.com"):
        remote.comment(ticket_id, f"By {email}", internal=False, email=email)
        await lab.settle()
        await work()
    [key] = await linked.keys_here()
    notes = [item["body"] for item in await post.comments(key) if item["visibility"] == "internal"]
    assert notes == ["staff", "customer"]


async def test_mentions_are_only_names_in_another_system(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = MemoryFakeRemote()
    lab = Lab(world, monkeypatch)
    linked = await lab.connect(remote)
    key = await world.ticket(by="agent")
    token = f"[@agent2](mention:{world.ids['agent2']})"
    await comment_here(world, key, f"Ask {token}")
    await lab.settle()
    [comment] = await linked.comments_there(key)
    assert "Ask @agent2" in comment.body
    assert "mention:" not in comment.body

    # Nobody can be called from there, even by someone who knows how it is written here.
    assert await news(world, "agent2") == ["mentioned"]
    many = " ".join([token] * 30)
    remote.comment((await linked.there(key)).id, many, internal=False)
    await lab.settle()
    assert await news(world, "agent2") == ["commented", "mentioned"], "they follow it now"
    comments = (await world["agent"].get(f"/api/v1/tickets/{key}/comments")).json()
    assert comments[-1]["body"] == " ".join(["@agent2"] * 30)
