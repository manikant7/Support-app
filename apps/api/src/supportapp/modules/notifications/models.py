from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid7

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.models import Comment, Ticket


class NotificationKind(StrEnum):
    """The most important first. Of several things that happen at once, people only hear of that."""

    MENTIONED = "mentioned"
    """The only kind that customers get."""
    ASSIGNED = "assigned"
    COMMENTED = "commented"
    """On a ticket that is assigned to them or that they follow."""
    TEAM_ASSIGNED = "team_assigned"
    SLA_BREACHED = "sla_breached"
    SLA_DUE_SOON = "sla_due_soon"


class Notification(Base):
    """Deleted after some time. Primary keys sort by time, so there is no index for that."""

    __tablename__ = "notification"
    __table_args__ = (
        # Makes it safe to run a job twice.
        UniqueConstraint("user_id", "source_id", "kind"),
        Index(None, "user_id", "id", postgresql_where=text("in_app")),
        Index(
            "ix_notification_unread",
            "user_id",
            "id",
            postgresql_where=text("in_app AND read_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    source_id: Mapped[UUID]
    """The job or service level timer that caused it."""
    kind: Mapped[NotificationKind] = mapped_column(enum_column(NotificationKind))
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    comment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ticket_comment.id", ondelete="CASCADE")
    )
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("user.id"))
    """Nobody for service levels."""
    in_app: Mapped[bool]
    """If false, it was only sent by email, and is kept so that this does not happen twice."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship(lazy="raise")
    comment: Mapped[Comment | None] = relationship(lazy="raise")
    actor: Mapped[User | None] = relationship(lazy="raise", foreign_keys=actor_id)


class NotificationSettings(Base):
    """Only for people who have changed something."""

    __tablename__ = "notification_settings"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    channels: Mapped[dict[str, dict[str, bool]]] = mapped_column(JSONB)
    """Whether to use in_app and email, by kind. Kinds that are missing have their defaults."""


class Follower(Base):
    """Staff who want to hear of every comment on a ticket."""

    __tablename__ = "ticket_follower"

    ticket_id: Mapped[UUID] = mapped_column(
        ForeignKey("ticket.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
