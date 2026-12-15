import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from importlib.metadata import version

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.core.storage import check_storage
from supportapp.modules.system.models import JobHeartbeat
from supportapp.modules.system.schemas import ComponentState, SystemStatus

log = structlog.stdlib.get_logger(__name__)

HEARTBEAT = "heartbeat"
# The heartbeat runs every minute, so this tolerates one missed run.
HEARTBEAT_MAX_AGE = timedelta(seconds=150)
CHECK_TIMEOUT_SECONDS = 5


async def record_heartbeat(session: AsyncSession) -> None:
    statement = insert(JobHeartbeat).values(name=HEARTBEAT, completed_at=func.clock_timestamp())
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[JobHeartbeat.name],
            set_={"completed_at": statement.excluded.completed_at},
        )
    )


async def check_database() -> None:
    async with transaction() as session:
        await session.execute(text("SELECT 1"))


async def is_healthy(name: str, check: Callable[[], Awaitable[None]]) -> bool:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await check()
    except Exception:
        log.warning("health_check_failed", component=name, exc_info=True)
        return False
    return True


async def _last_heartbeat() -> datetime | None:
    async with transaction() as session:
        return await session.scalar(
            select(JobHeartbeat.completed_at).where(JobHeartbeat.name == HEARTBEAT)
        )


def _state(healthy: bool) -> ComponentState:
    return "ok" if healthy else "unavailable"


async def get_status() -> SystemStatus:
    database_ok, storage_ok = await asyncio.gather(
        is_healthy("database", check_database), is_healthy("storage", check_storage)
    )
    last_seen = await _last_heartbeat() if database_ok else None
    worker_ok = last_seen is not None and datetime.now(UTC) - last_seen < HEARTBEAT_MAX_AGE
    return SystemStatus(
        version=version("supportapp"),
        database=_state(database_ok),
        storage=_state(storage_ok),
        worker=_state(worker_ok),
        worker_last_seen=last_seen,
    )
