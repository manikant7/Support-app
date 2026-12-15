"""The activity log that administrators see."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.integrations import clock
from supportapp.modules.integrations.models import ExternalLink, LogLevel, SyncLog


def record(
    session: AsyncSession,
    connection_id: UUID,
    message: str,
    *,
    level: LogLevel = LogLevel.INFO,
    link: ExternalLink | None = None,
    ticket_key: str | None = None,
) -> None:
    """`message` must not contain texts of tickets or secrets."""
    session.add(
        SyncLog(
            connection_id=connection_id,
            external_link_id=link.id if link else None,
            level=level,
            ticket_key=ticket_key,
            remote_key=link.remote_key if link else None,
            message=message.replace("\x00", "")[:2000],
            created_at=clock.now(),
        )
    )
