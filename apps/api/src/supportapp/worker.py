"""Background worker. Run with `python -m supportapp.worker`.

`--check` exits 0 if the worker in this container is alive, for container health checks.
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

import supportapp.models
import supportapp.subscribers  # noqa: F401
from supportapp.core.config import get_settings
from supportapp.core.db import get_engine
from supportapp.core.jobs import job_app
from supportapp.core.logging import configure_logging
from supportapp.modules.automation import tasks as automation_tasks  # noqa: F401
from supportapp.modules.email import tasks as email_tasks  # noqa: F401 - registers tasks
from supportapp.modules.identity import tasks as identity_tasks  # noqa: F401 - registers tasks
from supportapp.modules.integrations import tasks as integration_tasks  # noqa: F401
from supportapp.modules.notifications import tasks as notification_tasks  # noqa: F401
from supportapp.modules.system import tasks as system_tasks
from supportapp.modules.tickets import tasks as ticket_tasks  # noqa: F401
from supportapp.modules.webhooks import tasks as webhook_tasks  # noqa: F401

ALIVE_FILE = Path(tempfile.gettempdir()) / "supportapp-worker-alive"
ALIVE_INTERVAL_SECONDS = 10
ALIVE_MAX_AGE_SECONDS = 45
# Below the 30 s that Docker Compose (as configured) and Kubernetes allow before SIGKILL.
SHUTDOWN_TIMEOUT_SECONDS = 20


async def _report_alive() -> None:
    while True:
        ALIVE_FILE.touch()
        await asyncio.sleep(ALIVE_INTERVAL_SECONDS)


async def run() -> None:
    settings = get_settings()
    configure_logging(settings)
    async with job_app.open_async():
        # Run once now, so status is accurate without waiting for the next minute.
        heartbeat = job_app.configure_task(system_tasks.heartbeat.name)
        await heartbeat.defer_async(timestamp=int(time.time()))
        alive = asyncio.create_task(_report_alive())
        try:
            await job_app.run_worker_async(
                concurrency=settings.worker_concurrency,
                shutdown_graceful_timeout=SHUTDOWN_TIMEOUT_SECONDS,
                delete_jobs="successful",
            )
        finally:
            alive.cancel()
            ALIVE_FILE.unlink(missing_ok=True)
            await get_engine().dispose()


def is_alive() -> bool:
    try:
        return time.time() - ALIVE_FILE.stat().st_mtime < ALIVE_MAX_AGE_SECONDS
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    if "--check" in sys.argv[1:]:
        sys.exit(0 if is_alive() else 1)
    asyncio.run(run())
