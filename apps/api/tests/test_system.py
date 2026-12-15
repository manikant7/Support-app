from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from conftest import World
from supportapp.core.db import transaction
from supportapp.modules.system import service
from supportapp.modules.system.models import JobHeartbeat


async def _fail() -> None:
    raise ConnectionError("down")


async def test_probes_succeed(client: AsyncClient) -> None:
    assert (await client.get("/healthz")).status_code == 200
    assert (await client.get("/readyz")).status_code == 200


async def test_only_readiness_fails_without_a_database(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "check_database", _fail)

    assert (await client.get("/readyz")).status_code == 503
    assert (await client.get("/healthz")).status_code == 200


async def test_status_reports_each_component(world: World) -> None:
    async with transaction() as session:
        await service.record_heartbeat(session)

    body = (await world["admin"].get("/api/v1/system/status")).json()

    assert (body["database"], body["storage"], body["worker"]) == ("ok", "ok", "ok")


async def test_status_survives_failing_components(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "check_database", _fail)
    monkeypatch.setattr(service, "check_storage", _fail)

    response = await world["admin"].get("/api/v1/system/status")

    assert response.status_code == 200
    body = response.json()
    assert (body["database"], body["storage"], body["worker"]) == ("unavailable",) * 3


async def test_worker_is_unavailable_when_the_heartbeat_is_old(world: World) -> None:
    async with transaction() as session:
        old = datetime.now(UTC) - 2 * service.HEARTBEAT_MAX_AGE
        session.add(JobHeartbeat(name=service.HEARTBEAT, completed_at=old))

    body = (await world["admin"].get("/api/v1/system/status")).json()

    assert body["worker"] == "unavailable"
    assert body["worker_last_seen"] is not None
