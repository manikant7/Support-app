"""Live events, carried between processes by PostgreSQL LISTEN/NOTIFY.

Events only say that something changed. Receivers fetch the details through the API, which
applies their permissions. A receiver that disconnects misses events, so it must refetch
when it reconnects.
"""

import asyncio
import json
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from itertools import batched
from uuid import UUID

import psycopg
import structlog
from sqlalchemy import ARRAY, Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings

log = structlog.stdlib.get_logger(__name__)

CHANNEL = "supportapp_events"
QUEUE_SIZE = 100
RECONNECT_SECONDS = 2
# PostgreSQL refuses more than 8000 bytes. An ID takes 40.
MAX_READERS = 150


async def publish(session: AsyncSession, kind: str, **data: str) -> None:
    """Announce a change. It is sent when the transaction commits, and not if it fails."""
    await session.execute(select(func.pg_notify(CHANNEL, json.dumps({"kind": kind, **data}))))


async def publish_to(session: AsyncSession, kind: str, user_ids: Iterable[UUID]) -> None:
    """Announce something that only concerns these people. Nobody else hears of it, and they do not
    hear of each other, because whatever passes events on must look at "to" and remove it."""
    events = [
        json.dumps({"kind": kind, "to": [str(user_id) for user_id in some]})
        for some in batched(user_ids, MAX_READERS, strict=False)
    ]
    if events:
        await session.execute(
            select(func.pg_notify(CHANNEL, func.unnest(cast(events, ARRAY(Text)))))
        )


class EventBus:
    """Passes events from one database connection to every subscriber in this process."""

    def __init__(self) -> None:
        # None tells a subscriber that it may have missed events and should reconnect.
        self._subscribers: set[asyncio.Queue[str | None]] = set()

    @contextmanager
    def subscribe(self) -> Generator[asyncio.Queue[str | None]]:
        queue: asyncio.Queue[str | None] = asyncio.Queue(QUEUE_SIZE)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    def _send(self, event: str) -> None:
        for queue in self._subscribers:
            if queue.full():
                self._reset(queue)
            else:
                queue.put_nowait(event)

    @staticmethod
    def _reset(queue: asyncio.Queue[str | None]) -> None:
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)

    def disconnect_all(self) -> None:
        for queue in self._subscribers:
            self._reset(queue)

    async def run(self) -> None:
        """Listen until cancelled, reconnecting when the database connection is lost."""
        while True:
            try:
                connection = await psycopg.AsyncConnection.connect(
                    get_settings().libpq_url,
                    autocommit=True,
                    connect_timeout=5,
                    keepalives_idle=30,
                    keepalives_interval=10,
                )
                async with connection:
                    await connection.execute(f"LISTEN {CHANNEL}")
                    # Anything published before LISTEN took effect was missed.
                    self.disconnect_all()
                    async for notification in connection.notifies():
                        self._send(notification.payload)
            except Exception:  # Whatever happens, live updates must come back.
                log.warning("event_listener_disconnected", exc_info=True)
            await asyncio.sleep(RECONNECT_SECONDS)


bus = EventBus()
