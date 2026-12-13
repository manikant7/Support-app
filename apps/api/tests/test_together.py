"""Features that meet: one email sets off automation, notifications, webhooks and more email."""

from conftest import World
from test_automation import add_rule
from test_email import Post, body_of, mail, post
from test_notifications import news
from test_webhooks import Receiver, add, receiver, work

__all__ = ["post", "receiver"]  # Fixtures.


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
