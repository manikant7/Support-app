"""Setting up connections and links, imports, webhooks, and what people see of it. How tickets are
kept in step is tested in test_sync_scenarios.py."""

from collections.abc import Generator
from datetime import datetime, timedelta
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import World
from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.integrations import connectors, incoming, router
from supportapp.modules.integrations.models import Connection, ExternalLink, SyncLog
from supportapp.modules.integrations.tasks import delete_old_log, wake_up
from supportapp.modules.tickets import activity
from supportapp.modules.tickets.activity import Activity
from supportapp_connectors.memory import MemoryConnector
from supportapp_connectors.testing import MemoryFakeRemote
from sync_harness import (
    CONNECTIONS,
    LINKS,
    Killed,
    Lab,
    Linked,
    comment_here,
    comments_here,
    edit_here,
    files_here,
    here,
)


@pytest.fixture
def remote() -> MemoryFakeRemote:
    return MemoryFakeRemote()


@pytest.fixture
def lab(world: World, monkeypatch: pytest.MonkeyPatch) -> Lab:
    return Lab(world, monkeypatch)


@pytest.fixture
async def draft(lab: Lab, remote: MemoryFakeRemote) -> Linked:
    return await lab.connect(remote, direction="in", begin=False)


async def start(linked: Linked, mode: str = "new") -> Any:
    return await linked.request("POST", f"{LINKS}/{linked.link_id}/start", {"import_mode": mode})


# Connectors


@pytest.fixture
def _fresh_connectors() -> Generator[None]:
    connectors.available.cache_clear()
    yield
    connectors.available.cache_clear()
    MemoryConnector.folder = None


@pytest.mark.usefixtures("_fresh_connectors")
async def test_connectors_are_found_and_broken_ones_skipped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = [
        EntryPoint("good", "supportapp_connectors.memory:MemoryConnector", connectors.GROUP),
        EntryPoint("missing", "supportapp_nothing:Nothing", connectors.GROUP),
        EntryPoint("wrong", "json:JSONDecoder", connectors.GROUP),
    ]
    monkeypatch.setattr(connectors, "entry_points", lambda group: found)
    [connector] = (await world["admin"].get("/api/v1/integrations/connectors")).json()
    assert connector["kind"] == "good"
    assert connector["secret_fields"] == ["token", "webhook_secret"]
    assert "demo-token" not in str(connector)


@pytest.mark.usefixtures("_fresh_connectors")
async def test_the_demonstration_is_off_unless_wanted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert "demo" not in connectors.available()
    connectors.available.cache_clear()
    monkeypatch.setattr(get_settings(), "demo_connector", str(tmp_path))
    assert "demo" in connectors.available()


# Connections


async def test_secrets_are_stored_encrypted_and_never_shown(
    lab: Lab, remote: MemoryFakeRemote, caplog: pytest.LogCaptureFixture
) -> None:
    lab.remotes["fake"] = remote
    admin = lab.world["admin"]
    config: dict[str, Any] = {"site": "one", "token": "s3cret-token", "webhook_secret": "s3cret-h"}
    body = {"kind": "fake", "name": "Acme", "config": config}
    created = await admin.post(CONNECTIONS, json=body)
    assert created.status_code == 201
    shown = created.json()
    assert shown["config"] == {"site": "one", "region": "europe", "compact": False}
    assert shown["stored_secrets"] == ["token", "webhook_secret"]
    url = f"{CONNECTIONS}/{shown['id']}"
    texts = [created.text, (await admin.get(url)).text, (await admin.get(CONNECTIONS)).text]
    async with transaction() as session:
        texts.append((await session.scalars(select(Connection.config))).one())

    # A setting that cannot redirect anything may change on its own.
    kept = await admin.patch(url, json={"config": {"site": "one", "compact": True}})
    assert (kept.status_code, kept.json()["stored_secrets"]) == (200, ["token", "webhook_secret"])
    # An address may not, or the secrets could be sent elsewhere.
    moved = await admin.patch(url, json={"config": {"site": "two", "compact": True}})
    assert moved.status_code == 409
    half = {"site": "two", "token": "s3cret-new"}
    assert (await admin.patch(url, json={"config": half})).status_code == 409
    full = half | {"webhook_secret": "s3cret-hook"}
    changed = await admin.patch(url, json={"config": full})
    assert (changed.status_code, changed.json()["config"]["site"]) == (200, "two")

    invalid = await admin.patch(url, json={"config": full | {"site": "NOT VALID", "region": "x"}})
    assert invalid.status_code == 422
    assert "Site:" in invalid.json()["detail"]
    texts += [moved.text, changed.text, invalid.text, caplog.text]
    assert not any("s3cret" in item for item in texts)

    again = await admin.post(CONNECTIONS, json=body)
    assert again.status_code == 409
    unknown = await admin.post(CONNECTIONS, json=body | {"kind": "nothing", "name": "Other"})
    assert unknown.status_code == 422


async def test_a_connection_can_be_tested(draft: Linked) -> None:
    url = f"{CONNECTIONS}/{draft.connection_id}"
    good = await draft.request("POST", f"{url}/test")
    assert (good["ok"], bool(good["message"])) == (True, True)
    assert (await draft.request("GET", url))["health"] == "ok"
    draft.remote.fail_next("server_error")
    bad = await draft.request("POST", f"{url}/test")
    assert bad == {"ok": False, "message": "planned failure"}
    assert (await draft.request("GET", url))["health"] == "degraded"
    draft.remote.fail_next("unauthorized")
    assert not (await draft.request("POST", f"{url}/test"))["ok"]
    assert (await draft.request("GET", url))["pause_reason"] is None  # Nothing is running yet.

    scopes = await draft.request("GET", f"{url}/scopes")
    assert scopes["items"][0]["id"] == draft.remote.scope
    draft.remote.fail_next("server_error")
    scopes = await draft.request("GET", f"{url}/scopes")
    assert scopes == {"items": [], "problem": "planned failure"}


async def test_only_an_unused_connection_can_be_deleted(draft: Linked) -> None:
    admin, url = draft.world["admin"], f"{CONNECTIONS}/{draft.connection_id}"
    await start(draft)
    assert (await admin.delete(f"{LINKS}/{draft.link_id}")).status_code == 409
    assert (await admin.delete(url)).status_code == 409
    other = await draft.lab.connect(MemoryFakeRemote(), "Unused", begin=False)
    assert (await admin.delete(f"{CONNECTIONS}/{other.connection_id}")).status_code == 204
    assert [row["name"] for row in (await admin.get(CONNECTIONS)).json()] == ["Remote"]


# Project links


async def test_a_link_begins_as_an_incoming_draft(lab: Lab, remote: MemoryFakeRemote) -> None:
    lab.remotes["fake"] = remote
    admin = lab.world["admin"]
    connection = await admin.post(CONNECTIONS, json={"kind": "fake", "name": "A", "config": {}})
    body = {"remote_scope": "desk", "remote_name": "Desk", "project": "SUP"}
    url = f"{CONNECTIONS}/{connection.json()['id']}/links"
    link = (await admin.post(url, json=body)).json()
    assert (link["state"], link["direction"], link["send_internal"]) == ("draft", "in", False)
    assert (await admin.post(url, json=body)).status_code == 409
    early = await admin.post(f"{LINKS}/{link['id']}/start", json={"import_mode": "all"})
    assert early.status_code == 409  # Nothing is mapped.


async def test_a_draft_does_nothing(draft: Linked) -> None:
    draft.create_there()
    await draft.request("PATCH", f"{LINKS}/{draft.link_id}", {"direction": "both"})
    await draft.world.ticket(by="agent")
    await draft.send_webhook(draft.create_there())
    draft.lab.faults.calls.clear()
    await draft.lab.settle()
    assert draft.lab.faults.writes == []
    assert len(await draft.keys_here()) == draft.remote.count() - 1 == 1


async def test_the_preview_shows_what_would_happen(
    draft: Linked, remote: MemoryFakeRemote
) -> None:
    admin, url = draft.world["admin"], f"{LINKS}/{draft.link_id}"
    for number in range(7):
        draft.create_there(f"Ticket {number}", body="Text", owner="p-agent")
    mapping = await draft.request("GET", f"{url}/mapping")
    status = next(row for row in mapping["mappings"] if row["local_field"] == "status")
    del status["to_local"]["10"]
    others = [row for row in mapping["mappings"] if row["local_field"] not in ("title", "status")]
    await draft.request("PUT", f"{url}/mapping", {"mappings": [status, *others]})
    await draft.request("PATCH", url, {"direction": "both"})

    remote.requests.clear()
    preview = await draft.request("POST", f"{url}/preview")
    assert not any(is_write for _, is_write in remote.requests)
    assert (preview["found"], preview["is_more"], preview["problem"]) == (7, False, None)
    assert len(preview["examples"]) == 5
    example = preview["examples"][0]
    assert {"field": "assignee", "name": None, "value": "Remote Agent"} in example["values"]
    assert "New" in example["problems"][0]
    assert {"field": "status", "name": None, "to_local": ["New"], "to_remote": []} in preview[
        "unmapped"
    ]
    assert preview["missing_required"] == ["Summary"]
    assert await draft.keys_here() == []

    remote.fail_next("server_error")
    assert (await draft.request("POST", f"{url}/preview"))["problem"] == "planned failure"
    assert (await admin.post(f"{LINKS}/{draft.connection_id}/preview")).status_code == 404


async def test_mappings_are_suggested_and_checked(draft: Linked, remote: MemoryFakeRemote) -> None:
    world, url = draft.world, f"{LINKS}/{draft.link_id}/mapping"
    fields = [
        {"name": "Deadline", "type": "date", "visibility": "internal", "required": False},
        {"name": "Place", "type": "text", "visibility": "internal", "required": False},
    ]
    saved = await world["admin"].put("/api/v1/projects/SUP/fields", json={"fields": fields})
    assert saved.status_code == 200, saved.text
    shown = await draft.request("GET", url)
    custom = {row["name"]: row["id"] for row in shown["local_fields"] if row["name"]}
    suggested = {row["local_field"]: row for row in shown["suggestions"]}
    assert suggested[custom["Deadline"]]["remote_field"] == "deadline"
    assert custom["Place"] not in suggested
    assert suggested["type"]["to_local"] or suggested["type"]["to_remote"] == {}

    good = {"local_field": custom["Deadline"], "remote_field": "deadline"}
    for bad in (
        [good, good],
        [good | {"remote_field": "effort"}],
        [good | {"remote_field": "nothing"}],
        [good | {"local_field": "nothing"}],
        [{"local_field": "status", "remote_field": "state", "to_local": {"10": "nothing"}}],
        [{"local_field": "status", "remote_field": "state", "to_local": {"nothing": "x"}}],
    ):
        response = await world["admin"].put(url, json={"mappings": bad})
        assert response.status_code == 422, bad
    await draft.request("PUT", url, {"mappings": [good]})

    remote.fail_next("server_error")
    shown = await draft.request("GET", url)
    assert (shown["problem"], len(shown["mappings"])) == ("planned failure", 1)
    assert "deadline" in [row["id"] for row in shown["remote_fields"]]  # From the last time.


async def test_custom_fields_are_synchronised(lab: Lab, remote: MemoryFakeRemote) -> None:
    world = lab.world
    fields = [
        {"name": name, "type": kind, "visibility": "internal", "required": False}
        for name, kind in (("Deadline", "date"), ("Effort", "number"), ("Blocked", "checkbox"))
    ]
    saved = await world["admin"].put("/api/v1/projects/SUP/fields", json={"fields": fields})
    assert saved.status_code == 200, saved.text
    linked = await lab.connect(remote, begin=False)
    url = f"{LINKS}/{linked.link_id}/mapping"
    shown = await linked.request("GET", url)
    await linked.request("PUT", url, {"mappings": shown["mappings"] + shown["suggestions"]})
    await start(linked)
    ids = {row["name"]: row["id"].split(":")[-1] for row in shown["local_fields"] if row["name"]}
    key = await world.ticket(by="agent", title="Shared")
    values = {ids["Deadline"]: "2030-01-02", ids["Effort"]: 2.5, ids["Blocked"]: True}
    await edit_here(world, key, custom_fields=values)
    await lab.settle()
    theirs = (await linked.there(key)).fields
    assert (str(theirs["deadline"]), theirs["effort"], theirs["blocked"]) == (
        "2030-01-02",
        2.5,
        True,
    )
    remote.edit((await linked.there(key)).id, {"effort": 3, "deadline": None, "blocked": False})
    await lab.settle()
    ours = {item["name"]: item["value"] for item in (await here(world, key))["custom_fields"]
            } if isinstance((await here(world, key))["custom_fields"], list) else {
        name: (await here(world, key))["custom_fields"].get(identifier)
        for name, identifier in ids.items()
    }  # fmt: skip
    assert (ours["Deadline"], float(ours["Effort"]), bool(ours["Blocked"])) == (None, 3, False)
    lab.faults.calls.clear()
    await linked.mark_due(key)
    await lab.settle()
    assert lab.faults.writes == []


# Imports


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    log: list[tuple[str, bool]] = []

    async def record(_: AsyncSession, event: Activity) -> None:
        log.append((event.kind, event.is_import))

    monkeypatch.setattr(activity, "_subscribers", [*activity._subscribers, record])
    return log


@pytest.mark.parametrize(("mode", "titles"), [("new", []), ("unfinished", ["Open"]),
                                              ("all", ["Closed", "Open"])])  # fmt: skip
async def test_old_tickets_are_imported_as_wanted(
    draft: Linked, remote: MemoryFakeRemote, seen: list[tuple[str, bool]], mode: str,
    titles: list[str],
) -> None:  # fmt: skip
    world, lab = draft.world, draft.lab
    ids = [draft.create_there("Open", state="20"), draft.create_there("Closed", state="50")]
    remote.comment(ids[0], "Old comment", internal=False)
    created = {}
    with remote.state() as state:
        for remote_id in ids:
            ticket = state.tickets[remote_id]
            ticket.created_at -= timedelta(days=400)
            ticket.updated_at -= timedelta(days=300)
            created[str(ticket.fields["summary"])] = ticket.created_at
            for comment in ticket.comments:
                comment.created_at -= timedelta(days=350)
    await start(draft, mode)
    new = draft.create_there("New", state="10")
    await lab.settle()
    shown = {(await here(world, key))["title"]: key for key in await draft.keys_here()}
    assert sorted(shown) == sorted([*titles, "New"])
    assert new
    for title in titles:
        ticket_here = await here(world, shown[title])
        assert datetime.fromisoformat(ticket_here["created_at"]) == created[title]
        assert datetime.fromisoformat(ticket_here["updated_at"]) < lab_now() - timedelta(days=200)
    if "Open" in titles:
        [comment_out] = await comments_here(world, shown["Open"])
        assert datetime.fromisoformat(comment_out["created_at"]) < lab_now() - timedelta(days=300)
    # Others can tell old things from new ones, so that customers hear nothing of them.
    assert [kind for kind, is_import in seen if not is_import] == ["created"]

    link = await draft.request("GET", f"{LINKS}/{draft.link_id}")
    assert link["progress"]["is_listed"]
    assert link["progress"]["waiting"] == 0
    # An old ticket that was left out stays so, but a later change of an imported one comes.
    remote.edit(ids[0], {"summary": "Open, changed"})
    await lab.settle()
    later = [(await here(world, key))["title"] for key in await draft.keys_here()]
    assert ("Open, changed" in later) is ("Open" in titles)


def lab_now() -> datetime:
    from datetime import UTC

    return datetime.now(UTC)


async def test_an_import_goes_on_after_a_crash(draft: Linked) -> None:
    lab, count = draft.lab, 130
    for number in range(count):
        draft.create_there(f"Ticket {number}")
    await start(draft, "all")
    for kill_at in (1, 2):
        lab.faults.points, lab.faults.kill_at = 0, kill_at
        with pytest.raises(Killed):
            await lab.poll()
            await lab.run_due()
    lab.later(minutes=10)
    await lab.settle()
    async with transaction() as session:
        rows = select(func.count(), func.count(ExternalLink.ticket_id)).select_from(ExternalLink)
        assert tuple((await session.execute(rows)).one()) == (count, count)
    link = await draft.request("GET", f"{LINKS}/{draft.link_id}")
    assert link["progress"] == {"is_listed": True, "found": count, "waiting": 0}


async def test_an_import_waits_in_the_background(draft: Linked) -> None:
    """New changes come first."""
    for number in range(3):
        draft.create_there(f"Old {number}")
    await start(draft, "all")
    await draft.lab.poll()
    await draft.send_webhook(draft.create_there("New"))
    await wake_up(0)
    async with transaction() as session:
        jobs = await session.execute(
            text(
                "SELECT priority FROM procrastinate_jobs "
                "WHERE task_name = 'integrations.sync_ticket' ORDER BY priority"
            )
        )
        assert [row.priority for row in jobs] == [-10, -10, -10, 0]


# Webhooks


async def test_webhooks_come_from_outside(draft: Linked, remote: MemoryFakeRemote) -> None:
    await start(draft)
    client = draft.world["customer"]
    remote_id = draft.create_there()
    url = f"{CONNECTIONS}/{draft.connection_id}/webhook"
    signed = remote.webhook(remote_id)
    foreign = {
        "Origin": "https://acme.example",
        "Sec-Fetch-Site": "cross-site",
        **{name.title(): value for name, value in signed.headers.items()},
    }
    assert (await client.post(url, content=signed.body, headers=foreign)).status_code == 202
    # Only here.
    other = await client.post("/api/v1/tickets", json={}, headers=foreign)
    assert other.status_code == 403
    assert (await client.post(f"{url}/test", headers=foreign)).status_code == 403
    await draft.lab.settle(poll=False)
    assert len(await draft.keys_here()) == 1


async def test_webhooks_tell_strangers_nothing(
    draft: Linked, remote: MemoryFakeRemote, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = draft.world["customer"]
    signed = remote.webhook("t-1")
    url = f"{CONNECTIONS}/{draft.connection_id}/webhook"
    unknown = f"{CONNECTIONS}/{draft.link_id}/webhook"
    answers = [
        await client.post(unknown, content=signed.body, headers=signed.headers),
        await client.post(f"{CONNECTIONS}/x/webhook", content=signed.body, headers=signed.headers),
        await client.post(url, content=signed.body + b" ", headers=signed.headers),
        await client.post(url, content=signed.body),
    ]
    await draft.request("PATCH", f"{CONNECTIONS}/{draft.connection_id}", {"paused": True})
    answers.append(await client.post(url, content=b"{}", headers=signed.headers))
    assert {(answer.status_code, answer.text) for answer in answers} == {
        (404, '{"detail":"no such webhook"}')
    }
    monkeypatch.setattr(router, "MAX_WEBHOOK_BYTES", 10)
    large = await client.post(url, content=signed.body, headers=signed.headers)
    assert large.status_code == 413


async def test_webhooks_during_a_pause_are_kept(draft: Linked) -> None:
    await start(draft)
    url = f"{CONNECTIONS}/{draft.connection_id}"
    await draft.request("PATCH", url, {"paused": True})
    assert (await draft.send_webhook(draft.create_there("Late"))).status_code == 202
    await draft.lab.run_due()
    assert await draft.keys_here() == []
    await draft.request("PATCH", url, {"paused": False})
    await draft.lab.settle(poll=False)
    assert len(await draft.keys_here()) == 1


async def test_webhooks_for_other_parts_of_the_system_are_ignored(
    draft: Linked, monkeypatch: pytest.MonkeyPatch
) -> None:
    await start(draft)
    remote_id = draft.create_there("Somewhere else")
    original = MemoryConnector.fetch_ticket

    async def elsewhere(self: MemoryConnector, ticket_id: str) -> Any:
        from dataclasses import replace

        return replace(await original(self, ticket_id), scope="another")

    monkeypatch.setattr(MemoryConnector, "fetch_ticket", elsewhere)
    await draft.send_webhook(remote_id)
    await draft.lab.settle(poll=False)
    assert await draft.keys_here() == []
    async with transaction() as session:
        assert await session.scalar(select(func.count()).select_from(ExternalLink)) == 0


async def test_a_moved_ticket_waits_for_a_person(
    draft: Linked, monkeypatch: pytest.MonkeyPatch
) -> None:
    await start(draft)
    remote_id = draft.create_there("Here first")
    await draft.lab.settle()
    key = await draft.key_of(remote_id)
    original = MemoryConnector.fetch_ticket

    async def elsewhere(self: MemoryConnector, ticket_id: str) -> Any:
        from dataclasses import replace

        return replace(await original(self, ticket_id), scope="another")

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "fetch_ticket", elsewhere)
        draft.remote.edit(remote_id, {"summary": "Changed elsewhere"})
        await draft.lab.settle()
        issues = await draft.request("GET", "/api/v1/integrations/issues")
        assert issues["items"][0]["review"] == "moved"
        assert (await here(draft.world, key))["title"] == "Here first"
    await draft.mark_due(key)
    await draft.lab.settle()
    assert (await here(draft.world, key))["title"] == "Changed elsewhere"


# Asking regularly


async def test_the_next_search_begins_after_what_was_kept(draft: Linked) -> None:
    await start(draft, "all")
    draft.create_there()
    await draft.lab.settle()
    asked: list[datetime] = []

    def note(name: str, args: tuple[Any, ...], _: bool) -> None:
        if name == "list_changed":
            asked.append(args[1])

    draft.lab.faults.on_call = note
    remote_id = draft.create_there("Second")
    draft.lab.faults.points, draft.lab.faults.kill_at = 0, 1  # After the answer, before saving.
    with pytest.raises(Killed):
        await draft.lab.poll()
    await draft.lab.settle()
    await draft.lab.poll()
    assert asked[0] == asked[1] < asked[2]
    changed_at = (await draft.there(await draft.key_of(remote_id))).updated_at
    assert asked[2] == changed_at - incoming.OVERLAP

    # What was found again but is not new does not cause work.
    draft.lab.later(minutes=3)
    await draft.mark_due(await draft.key_of(remote_id))
    await draft.lab.run_due()
    draft.lab.faults.calls.clear()
    await draft.lab.settle()
    assert draft.lab.faults.calls.count("fetch_ticket") <= 1


# The worker


async def _jobs() -> list[str]:
    async with transaction() as session:
        rows = await session.execute(
            text("SELECT task_name FROM procrastinate_jobs WHERE status = 'todo'")
        )
        return [row.task_name for row in rows]


async def test_the_worker_does_it(lab: Lab, remote: MemoryFakeRemote) -> None:
    linked = await lab.connect(remote)
    remote_id = linked.create_there("From there")
    key = await lab.world.ticket(by="agent", title="From here")
    for number in range(5):
        await edit_here(lab.world, key, title=f"Change {number}")
        await comment_here(lab.world, key, f"Comment {number}")
    # Many changes, one job.
    assert sorted(await _jobs()) == ["integrations.poll", "integrations.sync_ticket"]
    async with job_app.open_async():
        await job_app.run_worker_async(wait=False, install_signal_handlers=False)
    assert (await linked.there(key)).fields["summary"] == "Change 4"
    assert len(await linked.comments_there(key)) == 5
    assert await linked.key_of(remote_id)
    assert await _jobs() == []


async def test_a_lost_job_is_made_up_for(lab: Lab, remote: MemoryFakeRemote) -> None:
    linked = await lab.connect(remote)
    key = await lab.world.ticket(by="agent", title="From here")
    async with transaction() as session:
        await session.execute(text("DELETE FROM procrastinate_jobs"))
    lab.later(minutes=1)
    await wake_up(0)
    async with job_app.open_async():
        await job_app.run_worker_async(wait=False, install_signal_handlers=False)
    assert (await linked.there(key)).fields["summary"] == "From here"


# People


async def test_people_are_known_by_email_or_choice(draft: Linked, remote: MemoryFakeRemote) -> None:
    world = draft.world
    await start(draft)
    remote_id = draft.create_there(reporter="p-customer", owner="p-agent")
    stranger = draft.create_there(reporter="p-stranger", owner="p-stranger")
    remote.comment(remote_id, "By the agent", internal=False, email="agent@example.com")
    remote.comment(remote_id, "By the stranger", internal=False, email="stranger@example.net")
    await draft.lab.settle()
    key = await draft.key_of(remote_id)
    ticket = await here(world, key)
    assert (ticket["requester"]["name"], ticket["assignee"]["name"]) == ("customer", "agent")
    comments = await comments_here(world, key)
    assert [(item["author"]["name"], item["author_name"]) for item in comments] == [
        ("agent", None),
        ("Remote", "Remote Stranger"),
    ]
    other = await draft.key_of(stranger)
    ticket = await here(world, other)
    assert (ticket["requester"]["name"], ticket["assignee"]) == ("Remote", None)
    [link] = (await world["agent"].get(f"/api/v1/tickets/{other}/links")).json()
    assert link["remote_requester"] == "Remote Stranger"

    people_url = f"{CONNECTIONS}/{draft.connection_id}/people"
    [person] = await draft.request("GET", f"{people_url}?q=stranger")
    assert (person["user"], person["is_chosen"]) == (None, False)
    body = {"user_id": world.ids["agent2"]}
    await draft.request("PUT", f"/api/v1/integrations/people/{person['id']}", body)
    remote.comment(remote_id, "Again", internal=False, email="stranger@example.net")
    await draft.mark_due(other)
    await draft.lab.settle()
    assert (await comments_here(world, key))[-1]["author"]["name"] == "agent2"
    assert (await here(world, other))["assignee"]["name"] == "agent2"
    [person] = await draft.request("GET", f"{people_url}?q=stranger")
    assert (person["user"]["name"], person["is_chosen"]) == ("agent2", True)


async def test_only_those_who_may_work_in_the_project_are_assigned(
    draft: Linked, remote: MemoryFakeRemote
) -> None:
    world = draft.world
    await start(draft)
    remote_id = draft.create_there(owner="p-agent")
    await draft.lab.settle()
    key = await draft.key_of(remote_id)
    people = await draft.request("GET", f"{CONNECTIONS}/{draft.connection_id}/people")
    person = next(row for row in people if row["email"] == "agent@example.com")
    for name in ("ops", "customer"):
        body = {"user_id": world.ids[name]}
        await draft.request("PUT", f"/api/v1/integrations/people/{person['id']}", body)
        new = draft.create_there(owner="p-agent")
        await draft.lab.settle()
        ticket = await here(world, await draft.key_of(new))
        assert ticket["assignee"] is None
    assert (await here(world, key))["assignee"]["name"] == "agent"


async def test_a_remote_comment_of_a_customer_does_not_reopen(
    draft: Linked, remote: MemoryFakeRemote
) -> None:
    """Whether it is open is for the other system to say."""
    await start(draft)
    remote_id = draft.create_there(state="40", reporter="p-customer")
    await draft.lab.settle()
    key = await draft.key_of(remote_id)
    status = (await here(draft.world, key))["status"]["name"]
    remote.comment(remote_id, "Thanks", internal=False, email="customer@example.com")
    await draft.lab.settle()
    assert len(await comments_here(draft.world, key)) == 1
    assert (await here(draft.world, key))["status"]["name"] == status


# What people see


async def test_staff_only_see_links_of_their_tickets(lab: Lab, remote: MemoryFakeRemote) -> None:
    linked = await lab.connect(remote, conflict="ask")
    world = lab.world
    key = await world.ticket(by="agent", title="Shared")
    await lab.settle()
    await edit_here(world, key, title="Ours")
    remote.edit((await linked.there(key)).id, {"summary": "Theirs"})
    await lab.settle()
    url = f"/api/v1/tickets/{key}"
    [link] = (await world["agent"].get(f"{url}/links")).json()
    assert (link["remote_key"], link["connection"]) == ((await linked.there(key)).key, "Remote")
    [conflict] = link["conflicts"]
    assert (conflict["local_text"], conflict["remote_text"]) == ("Ours", "Theirs")
    choice = {"side": "local", "revision": conflict["revision"]}
    paths = [f"{url}/links/{link['id']}/sync", f"{url}/conflicts/{conflict['id']}"]
    for name, code in (("ops", 404), ("customer", 403)):
        assert (await world[name].get(f"{url}/links")).status_code == code
        for path in paths:
            assert (await world[name].post(path, json=choice)).status_code == code
    # Nor through a ticket that they can see.
    own = await world.ticket(by="ops", project="OPS")
    for path in paths:
        foreign = path.replace(key, own)
        assert (await world["ops"].post(foreign, json=choice)).status_code == 404
    for path in paths:
        assert (await world["agent"].post(path, json=choice)).status_code == 204


async def test_the_log_can_be_filtered_and_is_deleted_later(
    lab: Lab, remote: MemoryFakeRemote
) -> None:
    linked = await lab.connect(remote)
    url = "/api/v1/integrations/log"
    secret = "Very private text"  # noqa: S105
    keys = [await lab.world.ticket(by="agent", title=secret, description=secret) for _ in range(2)]
    await comment_here(lab.world, keys[0], secret)
    await lab.settle()
    everything = (await lab.world["admin"].get(url)).text
    assert secret not in everything
    shown = await linked.request("GET", f"{url}?key={keys[0].lower()}")
    assert {item["ticket_key"] for item in shown["items"]} == {keys[0]}
    assert (await linked.request("GET", f"{url}?level=error"))["items"] == []
    page = await linked.request("GET", f"{url}?limit=2&connection_id={linked.connection_id}")
    rest = await linked.request("GET", f"{url}?limit=200&cursor={page['next_cursor']}")
    total = len((await linked.request("GET", url))["items"])
    assert len(page["items"]) + len(rest["items"]) == total

    await delete_old_log(0)
    assert len((await linked.request("GET", url))["items"]) == total
    lab.later(days=31)
    await delete_old_log(0)
    async with transaction() as session:
        assert await session.scalar(select(func.count()).select_from(SyncLog)) == 0


async def test_a_file_that_is_too_large_is_mentioned(
    draft: Linked, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_attachment_mb", 0)
    await start(draft)
    remote_id = draft.create_there()
    draft.remote.attach(remote_id, "big.bin", b"12345")
    await draft.lab.settle()
    key = await draft.key_of(remote_id)
    assert await files_here(draft.world, key) == []
    [link] = (await draft.world["agent"].get(f"/api/v1/tickets/{key}/links")).json()
    assert "too large" in link["problems"][0]
