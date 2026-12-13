"""Outgoing webhooks, received by a real server on this machine."""

import asyncio
import base64
import contextlib
import gzip
import hashlib
import hmac
import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update

from conftest import World
from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.core.logging import configure_logging
from supportapp.modules.webhooks import delivery, tasks
from supportapp.modules.webhooks.models import Delivery, Webhook

WEBHOOKS = "/api/v1/webhooks"
ALL_EVENTS = ["ticket.created", "ticket.changed", "comment.created", "attachment.created"]


def verify(secret: str, headers: dict[str, str], body: bytes) -> bool:
    """Written from the specification, and not from the code that is tested."""
    prefix, encoded = secret.split("_", 1)
    assert prefix == "whsec"
    key = base64.b64decode(encoded, validate=True)
    assert 24 <= len(key) <= 64
    age = datetime.now(UTC).timestamp() - int(headers["webhook-timestamp"])
    assert abs(age) < 60
    signed = b".".join(
        [headers["webhook-id"].encode(), headers["webhook-timestamp"].encode(), body]
    )
    expected = hmac.digest(key, signed, hashlib.sha256)
    for signature in headers["webhook-signature"].split(" "):
        version, _, value = signature.partition(",")
        if version == "v1" and hmac.compare_digest(base64.b64decode(value), expected):
            return True
    return False


class Receiver:
    """Answers every request with `answer`, and remembers what it got."""

    def __init__(self) -> None:
        self.requests: list[tuple[dict[str, str], bytes]] = []
        self.answer = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        self.hold_until_closed = False
        self.after: Callable[[asyncio.StreamWriter], Awaitable[None]] | None = None
        self.url = ""
        self.most_at_once = 0
        self._now = 0

    def respond(self, status: int, body: str = "", headers: str = "") -> None:
        self.answer = (
            f"HTTP/1.1 {status} X\r\n{headers}Content-Length: {len(body)}\r\n\r\n{body}"
        ).encode()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
        headers = dict(line.lower().split(": ", 1) for line in head[1:] if line)
        original = dict(line.split(": ", 1) for line in head[1:] if line)
        headers |= {name.lower(): value for name, value in original.items()}
        headers["request"] = head[0]
        self.requests.append((headers, await reader.readexactly(int(headers["content-length"]))))
        self._now += 1
        self.most_at_once = max(self.most_at_once, self._now)
        try:
            if self.hold_until_closed:
                await reader.read()
            writer.write(self.answer)
            await writer.drain()
            if self.after:
                await self.after(writer)
        except ConnectionError:
            pass
        finally:
            self._now -= 1
            writer.close()

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(body) for _, body in self.requests]


@pytest.fixture
async def receiver() -> AsyncGenerator[Receiver]:
    receiver = Receiver()
    server = await asyncio.start_server(receiver.serve, "127.0.0.1", 0)
    receiver.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/hook?token=abc"
    try:
        yield receiver
    finally:
        server.close()


def hook(url: str, **values: Any) -> dict[str, Any]:
    return {"name": "Hook", "url": url, "events": ALL_EVENTS} | values


async def add(world: World, url: str, **values: Any) -> tuple[str, str]:
    response = await world["admin"].post(WEBHOOKS, json=hook(url, **values))
    assert response.status_code == 201, response.text
    return response.json()["webhook"]["id"], response.json()["secret"]


async def work() -> None:
    """Run every job that is waiting."""
    async with job_app.open_async():
        manager = job_app.job_manager
        # A worker that does not wait also leaves when the next job is only held back by a lock.
        while list(await manager.list_jobs_async(status="todo")):
            await job_app.run_worker_async(
                wait=False, install_signal_handlers=False, concurrency=10
            )
        assert list(await manager.list_jobs_async(status="failed")) == []


async def log(world: World, webhook_id: str) -> list[dict[str, Any]]:
    response = await world["admin"].get(f"{WEBHOOKS}/{webhook_id}/deliveries")
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()
    return found


async def read(world: World, webhook_id: str) -> dict[str, Any]:
    rows = (await world["admin"].get(WEBHOOKS)).json()
    [found] = [row for row in rows if row["id"] == webhook_id]
    result: dict[str, Any] = found
    return result


async def pass_time(**values: float) -> None:
    ago = timedelta(**values)
    async with transaction() as session:
        await session.execute(
            update(Delivery).values(next_attempt_at=Delivery.next_attempt_at - ago)
        )
        await session.execute(
            update(Webhook).values(
                paused_until=Webhook.paused_until - ago, failing_since=Webhook.failing_since - ago
            )
        )


async def retry() -> None:
    await tasks.queue_retries(0)
    await work()


# What is sent


async def test_events_are_signed_and_complete(world: World, receiver: Receiver) -> None:
    webhook_id, secret = await add(world, receiver.url)
    key = await world.ticket(title="Ünïcode")
    url = f"/api/v1/tickets/{key}"
    await world.set_status(key, "Open")
    await world["customer"].post(f"{url}/comments", json={"body": "Hi", "visibility": "public"})
    await world["agent"].post(
        f"{url}/attachments", files={"file": ("a.txt", b"hi")}, data={"visibility": "public"}
    )
    assert receiver.requests == [], "nothing is sent within the request"
    await work()

    for headers, body in receiver.requests:
        assert headers["request"] == "POST /hook?token=abc HTTP/1.1"
        assert headers["content-type"] == "application/json"
        assert verify(secret, headers, body)
        assert not verify(secret, headers, body + b" ")
        assert not verify("whsec_" + "A" * 43 + "=", headers, body)
        assert headers["webhook-id"] == json.loads(body)["id"]
    created, changed, commented, attached = receiver.bodies
    assert [body["type"] for body in receiver.bodies] == ALL_EVENTS
    assert {body["version"] for body in receiver.bodies} == {1}
    assert len({body["id"] for body in receiver.bodies}) == 4
    ticket = created["data"]["ticket"]
    assert (ticket["key"], ticket["title"], ticket["project"]) == (key, "Ünïcode", "SUP")
    assert ticket["status"]["name"] == "New", "as it was when the event happened"
    assert ticket["customer_org"]["name"] == "Acme"
    assert ticket["url"] == f"{get_settings().public_url}/agent/tickets/{key}"
    assert created["data"]["actor"] == {"id": world.ids["customer"], "name": "customer"}
    assert created["data"]["origin"] == "person"
    assert created["data"]["changes"] is None
    [change] = changed["data"]["changes"]
    assert (change["field"], change["old"], change["new"]) == ("status", "New", "Open")
    assert change["new_id"] == await world.status_id("Open")
    assert changed["data"]["ticket"]["status_category"] == "open"
    assert commented["data"]["comment"]["body"] == "Hi"
    assert attached["data"]["attachment"]["filename"] == "a.txt"
    assert {row["state"] for row in await log(world, webhook_id)} == {"delivered"}
    latest = (await log(world, webhook_id))[0]
    assert (latest["event"], latest["status_code"], latest["detail"]) == (
        "attachment.created",
        200,
        "ok",
    )
    assert latest["duration_ms"] is not None


async def test_only_what_was_asked_for(world: World, receiver: Receiver) -> None:
    some, _ = await add(world, receiver.url, events=["comment.created"], projects=["OPS"])
    notes, _ = await add(world, receiver.url, include_internal=True)
    off, _ = await add(world, receiver.url, is_active=False)
    plain, _ = await add(world, receiver.url)
    for project in ("SUP", "OPS"):
        key = await world.ticket(by="agent", project=project)
        for visibility in ("internal", "public"):
            await world["agent"].post(
                f"/api/v1/tickets/{key}/comments", json={"body": "x", "visibility": visibility}
            )
        await world["agent"].post(
            f"/api/v1/tickets/{key}/attachments",
            files={"file": ("a.txt", b"hi")},
            data={"visibility": "internal"},
        )
    await work()
    found = {
        name: sorted((row["ticket_key"], row["event"]) for row in await log(world, id_))
        for name, id_ in {"some": some, "notes": notes, "off": off, "plain": plain}.items()
    }
    assert found["some"] == [("OPS-1", "comment.created")]
    assert found["off"] == []
    assert found["plain"] == [
        (key, event)
        for key in ("OPS-1", "SUP-1")
        for event in ("comment.created", "ticket.created")
    ]
    assert len(found["notes"]) == 8
    # The same event has the same ID for everyone.
    async with transaction() as session:
        statement = select(func.count(Delivery.event_id.distinct()))
        assert await session.scalar(statement) == 8


async def test_nothing_is_sent_about_a_change_that_failed(world: World, receiver: Receiver) -> None:
    webhook_id, _ = await add(world, receiver.url)
    key = await world.ticket()
    response = await world["agent"].patch(
        f"/api/v1/tickets/{key}", json={"version": 9, "title": "x"}
    )
    assert response.status_code == 409
    assert len(await log(world, webhook_id)) == 1


# Failures


@pytest.mark.parametrize("status", [500, 503, 429, 408])
async def test_passing_trouble_is_tried_again_with_the_same_content(
    world: World, receiver: Receiver, status: int
) -> None:
    webhook_id, secret = await add(world, receiver.url)
    receiver.respond(status, "busy")
    key = await world.ticket(title="Before")
    await work()
    [row] = await log(world, webhook_id)
    assert (row["state"], row["attempts"], row["status_code"], row["error"], row["detail"]) == (
        "pending",
        1,
        status,
        "status",
        "busy",
    )
    await retry()
    assert len(receiver.requests) == 1, "not before its time"

    async with transaction() as session:
        await session.execute(text("UPDATE ticket SET title = 'After'"))
    receiver.respond(204)
    await pass_time(minutes=2)
    await retry()
    (first, body), (second, again) = receiver.requests
    assert body == again
    assert first["webhook-id"] == second["webhook-id"]
    assert verify(secret, second, again)
    assert json.loads(again)["data"]["ticket"]["title"] == "Before"
    [row] = await log(world, webhook_id)
    assert (row["state"], row["attempts"], row["error"]) == ("delivered", 2, None)
    assert row["ticket_key"] == key
    assert (await read(world, webhook_id))["failing_since"] is None
    await retry()
    assert len(receiver.requests) == 2


async def test_it_gives_up_after_about_a_day(world: World, receiver: Receiver) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(500)
    await world.ticket()
    await work()
    waited = timedelta()
    while (await log(world, webhook_id))[0]["state"] == "pending":
        async with transaction() as session:
            next_attempt = await session.scalar(select(Delivery.next_attempt_at))
        assert next_attempt is not None
        wait = next_attempt - datetime.now(UTC)
        assert wait > waited / 4, "longer each time"
        waited += wait
        await pass_time(seconds=wait.total_seconds() + 1)
        await retry()
    assert timedelta(hours=20) < waited < timedelta(hours=30)
    [row] = await log(world, webhook_id)
    assert (row["state"], row["attempts"], row["next_attempt_at"]) == ("failed", 8, None)
    assert len(receiver.requests) == 8
    assert (await read(world, webhook_id))["is_active"], "one bad day is not enough"
    assert (await read(world, webhook_id))["failing_since"]


@pytest.mark.parametrize("status", [301, 302, 400, 401, 404, 422])
async def test_refusals_fail_at_once(world: World, receiver: Receiver, status: int) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(status, "no", f"Location: {receiver.url}\r\n")
    await world.ticket()
    await work()
    [row] = await log(world, webhook_id)
    assert (row["state"], row["status_code"], row["next_attempt_at"]) == ("failed", status, None)
    assert len(receiver.requests) == 1, "redirects are not followed"


async def test_gone_means_gone(world: World, receiver: Receiver) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(500)
    await world.ticket()
    await work()
    receiver.respond(410)
    await world.ticket()
    await world.ticket()
    await work()
    found = await read(world, webhook_id)
    assert (found["is_active"], found["disabled_reason"]) == (False, "gone")
    rows = await log(world, webhook_id)
    assert [(row["state"], row["error"]) for row in rows] == [
        ("failed", "disabled"),
        ("failed", "status"),
        ("failed", "disabled"),
    ]
    await world.ticket()
    assert len(await log(world, webhook_id)) == 3
    assert len(receiver.requests) == 2


async def test_a_webhook_that_fails_for_days_is_switched_off(
    world: World, receiver: Receiver
) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(404)
    for _ in range(delivery.DISABLE_AFTER_FAILURES + 1):
        await world.ticket()
    await work()
    assert (await read(world, webhook_id))["is_active"], "not yet for days"
    await pass_time(days=2.9)
    await world.ticket()
    await work()
    assert (await read(world, webhook_id))["is_active"]
    await pass_time(days=0.2)
    await world.ticket()
    await work()
    found = await read(world, webhook_id)
    assert (found["is_active"], found["disabled_reason"]) == (False, "failing")

    receiver.respond(200)
    url = f"{WEBHOOKS}/{webhook_id}"
    assert (await world["admin"].put(url, json=hook(receiver.url))).status_code == 200
    found = await read(world, webhook_id)
    assert (found["is_active"], found["disabled_reason"], found["failing_since"]) == (
        True,
        None,
        None,
    )


async def test_a_few_failures_over_a_long_time_do_not_switch_it_off(
    world: World, receiver: Receiver
) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(404)
    for _ in range(3):
        await world.ticket()
        await work()
        await pass_time(days=5)
    assert (await read(world, webhook_id))["is_active"]


async def test_a_receiver_that_is_down_is_left_in_peace(world: World, receiver: Receiver) -> None:
    webhook_id, _ = await add(world, receiver.url)
    receiver.respond(503)
    for _ in range(8):
        await world.ticket()
    await work()
    assert len(receiver.requests) == delivery.PAUSE_AFTER_FAILURES
    rows = await log(world, webhook_id)
    assert {row["state"] for row in rows} == {"pending"}
    assert sorted(row["attempts"] for row in rows) == [0] * 5 + [1] * 3, "waiting is no attempt"
    await retry()
    assert len(receiver.requests) == delivery.PAUSE_AFTER_FAILURES
    receiver.respond(200)
    await pass_time(minutes=2)
    await retry()
    assert {row["state"] for row in await log(world, webhook_id)} == {"delivered"}


async def test_connection_errors_and_unusable_addresses(world: World) -> None:
    cases = {
        "http://127.0.0.1:1/": ("pending", "connection"),
        "http://does-not-exist.invalid/": ("pending", "connection"),
        f"http://{'a' * 80}.example/": ("pending", "connection"),
        "http://169.254.169.254/latest/meta-data": ("failed", "blocked"),
        "http://[::ffff:169.254.169.254]/": ("failed", "blocked"),
    }
    ids = {url: (await add(world, url))[0] for url in cases}
    await world.ticket()
    await work()
    for url, expected in cases.items():
        [row] = await log(world, ids[url])
        assert (row["state"], row["error"]) == expected, (url, row)
        assert "meta-data" not in row["detail"]


async def test_private_addresses_can_be_forbidden(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    webhook_id, _ = await add(world, receiver.url)
    monkeypatch.setattr(get_settings(), "allow_private_addresses", False)
    await world.ticket()
    await work()
    assert (await log(world, webhook_id))[0]["error"] == "blocked"
    assert receiver.requests == []


# Slow and hostile receivers


async def test_slow_receivers_time_out_and_do_not_hold_up_others(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delivery, "ATTEMPT_SECONDS", 1)
    other = Receiver()
    server = await asyncio.start_server(other.serve, "127.0.0.1", 0)
    receiver.hold_until_closed = True
    slow, _ = await add(world, receiver.url)
    async with server:
        port = server.sockets[0].getsockname()[1]
        quick, _ = await add(world, f"http://127.0.0.1:{port}/")
        for _ in range(4):
            await world.ticket()
        async with job_app.open_async():
            worker = asyncio.create_task(
                job_app.run_worker_async(install_signal_handlers=False, concurrency=10)
            )
            async with asyncio.timeout(1):
                while len(other.requests) < 4:  # noqa: ASYNC110
                    await asyncio.sleep(0.02)
            assert len(receiver.requests) == 1
            async with asyncio.timeout(10):
                while {row["error"] for row in await log(world, slow)} != {"timeout", None}:  # noqa: ASYNC110
                    await asyncio.sleep(0.1)
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker
    assert receiver.most_at_once == 1, "only one worker is kept busy"
    assert {row["state"] for row in await log(world, quick)} == {"delivered"}


async def test_only_the_beginning_of_an_answer_is_read(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = 0

    async def flood(writer: asyncio.StreamWriter) -> None:
        nonlocal sent
        for _ in range(2000):
            writer.write(b"\x00y" * 50_000)
            sent += 100_000
            await writer.drain()

    webhook_id, _ = await add(world, receiver.url)
    receiver.answer = b"HTTP/1.1 200 OK\r\n\r\n"
    receiver.after = flood
    await world.ticket()
    await work()
    [row] = await log(world, webhook_id)
    assert row["state"] == "delivered"
    assert 0 < len(row["detail"]) <= delivery.MAX_DETAIL_BYTES
    assert set(row["detail"]) == {"y"}
    assert sent < 20_000_000, "the rest was not read"

    # A little that would become a lot when it is unpacked.
    receiver.after = None
    bomb = gzip.compress(b"z" * 10_000_000)
    head = f"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: {len(bomb)}\r\n\r\n"
    receiver.answer = head.encode() + bomb
    await world.ticket()
    await work()
    row = (await log(world, webhook_id))[0]
    assert (row["state"], row["detail"]) == ("delivered", "")

    # The status counts, even if the rest never comes.
    monkeypatch.setattr(delivery, "READ_SECONDS", 0.2)
    receiver.answer = b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\nalmost"

    async def wait(_: asyncio.StreamWriter) -> None:
        await asyncio.sleep(1)

    receiver.after = wait
    await world.ticket()
    await work()
    row = (await log(world, webhook_id))[0]
    assert (row["state"], row["detail"]) == ("delivered", "almost")


# Jobs


async def test_a_job_that_runs_again_sends_nothing(world: World, receiver: Receiver) -> None:
    await add(world, receiver.url)
    await world.ticket()
    async with transaction() as session:
        delivery_id = str(await session.scalar(select(Delivery.id)))
    await tasks.deliver(delivery_id)
    await tasks.deliver(delivery_id)
    await work()
    assert len(receiver.requests) == 1


async def test_retries_are_queued_once(world: World, receiver: Receiver) -> None:
    await add(world, receiver.url)
    receiver.respond(500)
    await world.ticket()
    await work()
    await pass_time(minutes=5)
    await asyncio.gather(*(tasks.queue_retries(0) for _ in range(3)))
    async with transaction() as session:
        statement = "SELECT task_name FROM procrastinate_jobs WHERE status = 'todo'"
        assert list(await session.scalars(text(statement))) == ["webhooks.deliver"]


async def test_a_webhook_that_is_deleted_or_switched_off_meanwhile(
    world: World, receiver: Receiver
) -> None:
    deleted, _ = await add(world, receiver.url)
    off, _ = await add(world, receiver.url)
    await world.ticket()
    assert (await world["admin"].delete(f"{WEBHOOKS}/{deleted}")).status_code == 204
    body = hook(receiver.url, is_active=False)
    assert (await world["admin"].put(f"{WEBHOOKS}/{off}", json=body)).status_code == 200
    await work()
    assert receiver.requests == []
    [row] = await log(world, off)
    assert (row["state"], row["error"]) == ("failed", "disabled")
    assert (await read(world, off))["disabled_reason"] is None, "a person did it"


async def test_a_secret_that_cannot_be_read(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    webhook_id, old = await add(world, receiver.url)
    async with transaction() as session:
        stored = await session.scalar(select(Webhook.secret))
        assert stored and old not in stored
        await session.execute(text("UPDATE webhook SET secret = 'gAAAAA'"))
    await world.ticket()
    await work()
    [row] = await log(world, webhook_id)
    assert (row["state"], row["error"]) == ("failed", "secret")

    renewed = await world["admin"].post(f"{WEBHOOKS}/{webhook_id}/secret")
    secret = renewed.json()["secret"]
    assert secret != old
    again = await world["admin"].post(f"/api/v1/webhook-deliveries/{row['id']}/send")
    assert again.status_code == 202
    await work()
    assert verify(secret, *receiver.requests[0])

    monkeypatch.setattr(get_settings(), "secret_key", type(get_settings().secret_key)(""))
    response = await world["admin"].post(WEBHOOKS, json=hook(receiver.url))
    assert response.status_code == 409


async def test_old_deliveries_are_deleted(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delivery, "BATCH_SIZE", 2)
    webhook_id, _ = await add(world, receiver.url)
    for _ in range(6):
        await world.ticket()
    async with transaction() as session:
        old = select(Delivery.id).order_by(Delivery.id).limit(5)
        before = datetime.now(UTC) - timedelta(days=31)
        await session.execute(
            update(Delivery).where(Delivery.id.in_(old)).values(created_at=before)
        )
    await tasks.delete_old_deliveries(0)
    assert len(await log(world, webhook_id)) == 1


# Managing


async def test_secrets_and_addresses_stay_out_of_answers_and_logs(
    world: World, receiver: Receiver, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    before = (root.handlers, root.level)
    try:
        configure_logging(get_settings())
        webhook_id, secret = await add(world, receiver.url)
        await world.ticket()
        await work()
        logged = capsys.readouterr()
    finally:
        root.handlers, root.level = before
    assert len(receiver.requests) == 1
    assert "token=abc" not in logged.err + logged.out
    assert secret not in logged.err + logged.out
    listed = await world["admin"].get(WEBHOOKS)
    changed = await world["admin"].put(f"{WEBHOOKS}/{webhook_id}", json=hook(receiver.url))
    assert "whsec" not in listed.text + changed.text
    assert "secret" not in listed.json()[0]
    async with transaction() as session:
        arguments = await session.scalars(text("SELECT args::text FROM procrastinate_jobs"))
        assert secret not in " ".join(arguments)


async def test_testing_and_sending_again(world: World, receiver: Receiver) -> None:
    webhook_id, secret = await add(world, receiver.url, is_active=False)
    receiver.respond(500, "oops")
    response = await world["admin"].post(f"{WEBHOOKS}/{webhook_id}/test")
    assert (response.status_code, response.json()["event"]) == (202, "webhook.test")
    await work()
    headers, body = receiver.requests[0]
    assert verify(secret, headers, body)
    assert json.loads(body)["data"] == {"message": "This is a test."}
    [row] = await log(world, webhook_id)
    assert (row["state"], row["detail"]) == ("failed", "oops"), "a test is not repeated"
    assert (await read(world, webhook_id))["failing_since"] is None

    receiver.respond(400)
    await world["admin"].put(f"{WEBHOOKS}/{webhook_id}", json=hook(receiver.url))
    await world.ticket()
    await work()
    row = (await log(world, webhook_id))[0]
    receiver.respond(200)
    url = f"/api/v1/webhook-deliveries/{row['id']}/send"
    for _ in range(2):  # Twice quickly, as with a double click.
        assert (await world["admin"].post(url)).json()["state"] == "pending"
    await work()
    assert len(receiver.requests) == 3
    assert receiver.bodies[1] == receiver.bodies[2]
    assert (await log(world, webhook_id))[0]["state"] == "delivered"

    off = hook(receiver.url, is_active=False)
    await world["admin"].put(f"{WEBHOOKS}/{webhook_id}", json=off)
    assert (await world["admin"].post(url)).status_code == 409


async def test_the_log_has_pages(world: World, receiver: Receiver) -> None:
    webhook_id, _ = await add(world, receiver.url)
    keys = [await world.ticket() for _ in range(5)]
    url = f"{WEBHOOKS}/{webhook_id}/deliveries"
    found: list[str] = []
    params: dict[str, Any] = {"limit": 2}
    while page := (await world["admin"].get(url, params=params)).json():
        found += [row["ticket_key"] for row in page]
        params["before"] = page[-1]["id"]
    assert found == keys[::-1]


@pytest.mark.parametrize(
    "values",
    [
        {"url": "ftp://example.com/"},
        {"url": "javascript:alert(1)"},
        {"url": "/relative"},
        {"url": "https://"},
        {"url": "https://user:password@example.com/"},
        {"url": "https://example.com/#part"},
        {"url": "https://example.com/" + "a" * 2000},
        {"url": "https://example.com/" + "ü" * 1000},
        {"url": "http://example.com:99999/"},
        {"events": []},
        {"events": ["ticket.deleted"]},
        {"events": ["webhook.test"]},
        {"projects": ["NOPE"]},
        {"name": ""},
    ],
)
async def test_invalid_webhooks_are_refused(world: World, values: dict[str, Any]) -> None:
    body = hook("https://example.com/") | values
    assert (await world["admin"].post(WEBHOOKS, json=body)).status_code == 422


async def test_what_automation_does_is_sent_too(world: World, receiver: Receiver) -> None:
    await add(world, receiver.url, events=["ticket.changed"])
    rule = {
        "name": "Rule",
        "is_enabled": True,
        "triggers": [{"kind": "created"}],
        "actions": [{"kind": "priority", "value": "high"}],
    }
    url = "/api/v1/projects/SUP/automation-rules"
    assert (await world["manager"].post(url, json=rule)).status_code == 201
    await world.ticket()
    await work()
    [body] = receiver.bodies
    assert body["data"]["origin"] == "automation"
    assert body["data"]["actor"]["name"] == "Automation"
    assert UUID(body["data"]["actor"]["id"])
