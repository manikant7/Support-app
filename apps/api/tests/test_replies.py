"""Canned replies, and the placeholders that they share with automation."""

from typing import Any

import pytest
from markdown_it import MarkdownIt
from sqlalchemy import update

from conftest import World
from supportapp.core.db import transaction
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.templates import (
    PLACEHOLDERS,
    check_template,
    escape_markdown,
    render,
)

REPLIES = "/api/v1/canned-replies"
WORD_JOINER = "\u2060"


# Placeholders


@pytest.mark.parametrize(
    "text",
    [
        "",
        "No placeholders, { some } braces }}",
        *(f"a {{{{{name}}}}} b" for name in PLACEHOLDERS),
        "{{ ticket.key }}{{ticket.title}}",
        "{{{ticket.key}}}",
    ],
)
def test_known_placeholders_are_accepted(text: str) -> None:
    assert check_template(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "{{ticket.description}}",
        "{{Ticket.key}}",
        "{{}}",
        "{{ticket.key",
        "{{ticket.key}",
        "{{{{ticket.key}}}}x{{",
        "{{ticket.key + 1}}",
        "{{ticket.__class__}}",
        "{{me.name}}",
    ],
)
def test_unknown_placeholders_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="placeholder"):
        check_template(text)


def test_values_are_inserted_once() -> None:
    values = {"ticket.title": "{{requester.name}} {{ticket.title}}", "requester.name": "Eve"}
    text = "{{ticket.title}} / {{ requester.name }} / {{team.name}}."
    assert render(text, values) == "{{requester.name}} {{ticket.title}} / Eve / ."
    # A backslash in a value is not an instruction for the replacement either.
    assert render("{{ticket.title}}", {"ticket.title": r"\g<0> \1"}) == r"\\g\<0\> \\1"


def test_plain_text_is_one_line() -> None:
    values = {"ticket.title": "a *b*\r\nBcc: eve@example.com"}
    assert (
        render("Re: {{ticket.title}}\n", values, markdown=False) == "Re: a *b* Bcc: eve@example.com"
    )


@pytest.mark.parametrize(
    "value",
    [
        "[click](https://evil.example)",
        "![pixel](https://evil.example/p.png)",
        "<https://evil.example>",
        "<script>alert(1)</script>",
        "<b>bold</b>",
        "**bold** _em_ `code` ~~gone~~",
        "# Heading",
        "- item",
        "+ item",
        "1. item",
        "1234) item",
        "12) item",
        "> quote",
        "---",
        "===",
        "***",
        "```",
        "~~~",
        "    code",
        "a\n\n# Heading\n\nb",
        "a | b\n--- | ---\nc | d",
        "&lt;b&gt; &#42; &copy;",
        "\\*not escaped\\*",
        "[a]: https://evil.example",
        "[^1]",
        "a  \nb",
        "ends with \\",
    ],
)
def test_values_look_the_same_in_markdown(value: str) -> None:
    """Another program reads the Markdown, and must find nothing but text."""
    plain = " ".join(value.split())
    for before, after in (("", ""), ("Title: ", "."), ("Hi\n", "\nBye"), ("**", "**")):
        html = MarkdownIt("gfm-like", {"linkify": False}).render(
            before + escape_markdown(value) + after
        )
        shown = (
            html.replace("<p>", "").replace("</p>", "").replace("<strong>", "**")
            .replace("</strong>", "**").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&amp;", "&").strip()
        )  # fmt: skip
        assert shown.replace(WORD_JOINER, "") == before + plain + after


def test_addresses_and_mentions_are_interrupted() -> None:
    """Many programs turn these into links, even without any Markdown."""
    assert escape_markdown("https://evil.example") == f"https:/{WORD_JOINER}/evil.example"
    assert escape_markdown("WWW.evil.example") == f"WWW{WORD_JOINER}.evil.example"
    assert escape_markdown("a@evil.example @manager") == (
        f"a@{WORD_JOINER}evil.example @{WORD_JOINER}manager"
    )


def test_ordinary_names_stay_as_they_are() -> None:
    for value in ("Müller & Söhne (Berlin)", "Version 2.5-1: it's slow!", "502 error, 50%", "C#"):
        assert escape_markdown(value) == value


# Canned replies


def reply(**values: Any) -> dict[str, Any]:
    return {"title": "Hello", "body": "Hello", "is_personal": False, "project": None} | values


async def add(world: World, by: str, expected: int = 201, **values: Any) -> str:
    response = await world[by].post(REPLIES, json=reply(**values))
    assert response.status_code == expected, response.text
    return str(response.json().get("id"))


async def titles(world: World, by: str, url: str = REPLIES) -> set[str]:
    response = await world[by].get(url)
    assert response.status_code == 200, response.text
    return {item["title"] for item in response.json()}


async def test_who_sees_which_replies(world: World) -> None:
    await add(world, "manager", title="Everywhere")
    await add(world, "manager", title="Support", project="SUP")
    await add(world, "ops_manager", title="Operations", project="OPS")
    await add(world, "agent", title="Mine", is_personal=True)

    assert await titles(world, "agent") == {"Everywhere", "Support", "Operations", "Mine"}
    assert await titles(world, "admin") == {"Everywhere", "Support", "Operations"}
    assert await titles(world, "ops") == {"Everywhere", "Operations"}

    key = await world.ticket()
    url = f"/api/v1/tickets/{key}/canned-replies"
    assert await titles(world, "agent", url) == {"Everywhere", "Support", "Mine"}
    assert (await world["ops"].get(url)).status_code == 404
    assert (await world["customer"].get(url)).status_code == 403


async def test_who_manages_which_replies(world: World) -> None:
    await add(world, "agent", 403)
    await add(world, "agent", 403, project="SUP")
    # These would also appear in projects that the manager cannot see.
    await add(world, "ops_manager", 403)
    await add(world, "ops_manager", 404, project="SUP")
    await add(world, "manager", 422, is_personal=True, project="SUP")
    await add(world, "manager", 404, project="NOPE")

    shared = await add(world, "manager", title="Everywhere")
    ops = await add(world, "manager", title="Operations", project="OPS")
    support = await add(world, "manager", title="Support", project="SUP")
    personal = await add(world, "agent", title="Mine", is_personal=True)
    for by, reply_id, status in [
        ("agent", shared, 403),
        ("ops_manager", shared, 403),
        ("ops_manager", support, 404),
        ("admin", personal, 404),
        ("agent2", personal, 404),
        ("ops_manager", ops, 200),
        ("admin", shared, 200),
        ("agent", personal, 200),
    ]:
        is_personal = reply_id == personal
        project = "OPS" if reply_id == ops else None
        body = reply(title="New", is_personal=is_personal, project=project)
        response = await world[by].put(f"{REPLIES}/{reply_id}", json=body)
        assert response.status_code == status, (by, response.text)
        if status != 200:
            assert (await world[by].delete(f"{REPLIES}/{reply_id}")).status_code == status
    # What someone may edit cannot be turned into something they may not.
    body = reply(project=None)
    assert (await world["ops_manager"].put(f"{REPLIES}/{ops}", json=body)).status_code == 403
    assert (await world["agent"].put(f"{REPLIES}/{personal}", json=body)).status_code == 403

    listed = (await world["agent"].get(REPLIES)).json()
    editable = {item["id"] for item in listed if item["can_edit"]}
    assert editable == {personal}
    assert (await world["agent"].delete(f"{REPLIES}/{personal}")).status_code == 204
    assert (await world["manager"].delete(f"{REPLIES}/{ops}")).status_code == 204
    assert await titles(world, "agent") == {"New", "Support"}


async def test_placeholders_are_filled_in_for_a_ticket(world: World) -> None:
    async with transaction() as session:
        name = "[Eve](https://evil.example) {{me.name}}"
        await session.execute(update(User).where(User.name == "customer").values(name=name))
    body = "Hello {{requester.name}},\n\n**{{ticket.key}}** of {{customer.name}}: {{me.name}}"
    await add(world, "manager", body=body)
    assert (await world["manager"].get(REPLIES)).json()[0]["body"] == body
    key = await world.ticket()
    [found] = (await world["agent"].get(f"/api/v1/tickets/{key}/canned-replies")).json()
    escaped = f"\\[Eve\\](https:/{WORD_JOINER}/evil.example) {{{{me.name}}}}"
    assert found["text"] == f"Hello {escaped},\n\n**{key}** of Acme: agent"
    assert found["is_personal"] is False


async def test_unknown_placeholders_are_explained(world: World) -> None:
    response = await world["manager"].post(REPLIES, json=reply(body="{{ticket.password}}"))
    assert response.status_code == 422
    assert "there is no placeholder {{ticket.password}}" in response.text
    await add(world, "manager", 422, body=" ")
    await add(world, "manager", 422, title="")
