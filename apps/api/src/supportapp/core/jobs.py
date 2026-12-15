"""Background jobs, stored in PostgreSQL by Procrastinate.

Delivery is at least once: a job whose worker dies is run again. Every task must
therefore be safe to run twice.
"""

from typing import Any

from procrastinate import App, PsycopgConnector
from procrastinate.tasks import Task
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings

job_app = App(connector=PsycopgConnector(conninfo=get_settings().libpq_url))


async def enqueue(
    session: AsyncSession,
    task: Task[Any, Any, Any] | str,
    *,
    lock: str | None = None,
    **kwargs: Any,
) -> int:
    """Queue `task` inside the session's transaction. Give the name of a task that belongs to a
    higher module, because that one cannot be imported.

    The job becomes visible to workers only if the transaction commits. Jobs sharing a
    `lock` never run at the same time.
    """
    connection = await session.connection()
    raw = await connection.get_raw_connection()
    name = task if isinstance(task, str) else task.name
    deferrer = job_app.configure_task(name, connection=raw.driver_connection, lock=lock)
    return await deferrer.defer_async(**kwargs)
