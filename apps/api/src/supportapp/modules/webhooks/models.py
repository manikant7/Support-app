from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid7

from sqlalchemy import DateTime, ForeignKey, Index, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column


class DeliveryState(StrEnum):
    PENDING = "pending"
    """Not sent yet, or to be tried again."""
    DELIVERED = "delivered"
    FAILED = "failed"


class DeliveryError(StrEnum):
    """Why the last attempt failed."""

    CONNECTION = "connection"
    TIMEOUT = "timeout"
    BLOCKED = "blocked"
    """The address must not be contacted."""
    STATUS = "status"
    """The answer was not a success. See the status code."""
    SECRET = "secret"  # noqa: S105
    """The secret cannot be decrypted any more."""
    DISABLED = "disabled"
    """The webhook was switched off before this could be sent."""


class DisabledReason(StrEnum):
    GONE = "gone"
    """The receiver answered 410, which means that it wants nothing more."""
    FAILING = "failing"
    """Nothing has worked for days."""


class Webhook(Base):
    """An address that is told what happens to tickets."""

    __tablename__ = "webhook"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(2000))
    secret: Mapped[str] = mapped_column(Text)
    """For the signature. Encrypted."""
    events: Mapped[list[str]] = mapped_column(JSONB)
    project_ids: Mapped[list[str]] = mapped_column(JSONB)
    """Empty means all projects, including future ones."""
    include_internal: Mapped[bool]
    """Whether internal notes and files are sent too."""
    is_active: Mapped[bool]
    disabled_reason: Mapped[DisabledReason | None] = mapped_column(enum_column(DisabledReason))
    """Only if it was switched off by itself."""
    failures: Mapped[int] = mapped_column(default=0)
    """Attempts that failed since the last success."""
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set while the receiver seems to be down, so that not every delivery waits for it in vain."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Delivery(Base):
    """One event for one webhook. Kept for some weeks."""

    __tablename__ = "webhook_delivery"
    __table_args__ = (
        Index(None, "webhook_id", "id"),
        Index(
            "ix_webhook_delivery_due",
            "webhook_id",
            "next_attempt_at",
            postgresql_where=text("next_attempt_at IS NOT NULL"),
        ),
        Index(None, "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    webhook_id: Mapped[UUID] = mapped_column(ForeignKey("webhook.id", ondelete="CASCADE"))
    event_id: Mapped[UUID]
    """The same for every webhook and every attempt."""
    event: Mapped[str] = mapped_column(String(40))
    ticket_key: Mapped[str | None] = mapped_column(String(30))
    body: Mapped[str] = mapped_column(Text)
    """Exactly what is sent, as it was when the event happened."""
    state: Mapped[DeliveryState] = mapped_column(enum_column(DeliveryState))
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Only while it waits for another attempt and no job exists for it."""
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    status_code: Mapped[int | None]
    error: Mapped[DeliveryError | None] = mapped_column(enum_column(DeliveryError))
    detail: Mapped[str] = mapped_column(Text, default="")
    """The beginning of the answer, or what went wrong."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    webhook: Mapped[Webhook] = relationship(lazy="raise")
