from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import CustomerOrg, Team, User
from supportapp.modules.projects.models import (
    Priority,
    PriorityColumn,
    Project,
    Status,
    StatusCategory,
    TicketType,
)
from supportapp.modules.sla.models import BusinessCalendar, SlaPolicy

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class Level(StrEnum):
    """For impact and urgency, which together determine the priority."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Visibility(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    """Staff only. Never shown to customers."""


class Metric(StrEnum):
    FIRST_RESPONSE = "first_response"
    """Until staff first answer the customer. Never pauses."""
    RESOLUTION = "resolution"
    """Until the ticket is resolved. Stands still while it is waiting."""


class TimerState(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    MET = "met"
    BREACHED = "breached"
    """Took too long, whether it is finished or not."""


class Ticket(Base):
    __tablename__ = "ticket"
    __table_args__ = (
        UniqueConstraint("project_id", "number"),
        Index(None, "updated_at", "id"),
        Index(None, "created_at", "id"),
        Index(None, "priority", "id"),
        # Without it, "unfinished, most urgent first" reads past every finished ticket.
        Index(
            "ix_ticket_unfinished_priority",
            "priority",
            "id",
            postgresql_where=text("status_category IN ('new', 'open', 'waiting')"),
        ),
        Index(None, "assignee_id", "updated_at"),
        Index(None, "team_id", "updated_at"),
        Index(None, "requester_id", "updated_at"),
        Index(None, "project_id", "updated_at"),
        Index(None, "next_due_at", "id"),
        Index(None, "customer_org_id", "updated_at"),
        # For automation that depends on time.
        Index("ix_ticket_category_since", "project_id", "status_category", "category_since"),
        Index("ix_ticket_last_activity", "project_id", "last_activity_at"),
        Index(None, "search", postgresql_using="gin"),
        Index(
            "ix_ticket_title_trigram",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"))
    number: Mapped[int]
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    """Markdown."""
    type_id: Mapped[UUID] = mapped_column(ForeignKey("ticket_type.id"), index=True)
    status_id: Mapped[UUID] = mapped_column(ForeignKey("status.id"), index=True)
    status_category: Mapped[StatusCategory] = mapped_column(enum_column(StatusCategory))
    """Copied from the status, for filtering."""
    impact: Mapped[Level | None] = mapped_column(enum_column(Level))
    urgency: Mapped[Level | None] = mapped_column(enum_column(Level))
    priority: Mapped[Priority] = mapped_column(PriorityColumn)
    """Follows from impact and urgency if both are set."""
    custom_fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """Values by field ID. May still contain values of deleted fields."""
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    assignee_id: Mapped[UUID | None] = mapped_column(ForeignKey("user.id"))
    team_id: Mapped[UUID | None] = mapped_column(ForeignKey("team.id"))
    customer_org_id: Mapped[UUID | None] = mapped_column(ForeignKey("customer_org.id"))
    """The requester's organisation when the ticket was created. Its members can see it."""
    version: Mapped[int] = mapped_column(default=1)
    """Increases with every edit, so that two people cannot overwrite each other unseen."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    """When the category of its status last changed."""
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    """Like `updated_at`, but not counting what automation did."""
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """The earliest due time of its running timers, for sorting."""
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english'::regconfig, title || ' ' || description)", persisted=True),
        deferred=True,
        deferred_raiseload=True,
    )

    project: Mapped[Project] = relationship(lazy="raise")
    type: Mapped[TicketType] = relationship(lazy="raise")
    status: Mapped[Status] = relationship(lazy="raise")
    requester: Mapped[User] = relationship(lazy="raise", foreign_keys=requester_id)
    assignee: Mapped[User | None] = relationship(lazy="raise", foreign_keys=assignee_id)
    team: Mapped[Team | None] = relationship(lazy="raise")
    customer_org: Mapped[CustomerOrg | None] = relationship(lazy="raise")
    timers: Mapped[list[SlaTimer]] = relationship(lazy="raise", order_by="SlaTimer.metric")

    @property
    def key(self) -> str:
        return f"{self.project.key}-{self.number}"


class SlaTimer(Base):
    """Measures working time against a target. See `timers`.

    Both metrics are measured whenever a policy applies, even without a target, because a change
    of priority can bring one later.
    """

    __tablename__ = "sla_timer"
    __table_args__ = (
        UniqueConstraint("ticket_id", "metric"),
        # For warnings. Most timers have finished, and are not in it.
        Index(None, "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    metric: Mapped[Metric] = mapped_column(enum_column(Metric))
    policy_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sla_policy.id", ondelete="SET NULL"), index=True
    )
    calendar_id: Mapped[UUID] = mapped_column(ForeignKey("business_calendar.id"), index=True)
    target_minutes: Mapped[int | None]
    consumed_seconds: Mapped[int] = mapped_column(default=0)
    """Working time before `running_since`."""
    running_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Only while running."""
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    policy: Mapped[SlaPolicy | None] = relationship(lazy="raise")
    calendar: Mapped[BusinessCalendar] = relationship(lazy="raise")

    @property
    def remaining_seconds(self) -> int | None:
        """Not counting the time since `running_since`."""
        if self.target_minutes is None:
            return None
        return self.target_minutes * 60 - self.consumed_seconds

    @property
    def state(self) -> TimerState:
        if self.due_at is not None and self.due_at < datetime.now(UTC):
            return TimerState.BREACHED
        if self.running_since is not None:
            return TimerState.RUNNING
        if self.remaining_seconds is not None and self.remaining_seconds < 0:
            return TimerState.BREACHED
        return TimerState.PAUSED if self.completed_at is None else TimerState.MET


class Comment(Base):
    __tablename__ = "ticket_comment"
    __table_args__ = (Index(None, "ticket_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    author_name: Mapped[str | None] = mapped_column(String(200))
    """Who really wrote it, if that person has no account here. `author` then is what brought it."""
    visibility: Mapped[Visibility] = mapped_column(enum_column(Visibility))
    body: Mapped[str] = mapped_column(Text)
    """Markdown."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    author: Mapped[User] = relationship(lazy="raise")


class Attachment(Base):
    """The file itself is in object storage, under the attachment's ID."""

    __tablename__ = "ticket_attachment"
    __table_args__ = (Index(None, "ticket_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    author_name: Mapped[str | None] = mapped_column(String(200))
    """As for comments."""
    visibility: Mapped[Visibility] = mapped_column(enum_column(Visibility))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(255))
    """As claimed by the uploader. Not to be trusted."""
    size: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    author: Mapped[User] = relationship(lazy="raise")

    @property
    def is_image(self) -> bool:
        """Whether browsers can show it without running any code. SVG can contain scripts."""
        return self.content_type in IMAGE_TYPES

    @property
    def storage_path(self) -> str:
        return f"attachments/{self.id}"


class HistoryEntry(Base):
    """What changed, when and by whom. Rows are only ever added."""

    __tablename__ = "ticket_event"
    __table_args__ = (Index(None, "ticket_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    changes: Mapped[list[dict[str, str | None]]] = mapped_column(JSONB)
    """Each has field, old and new as shown at the time, and old_id and new_id for things that
    can be renamed. The field is "custom:" and a name for custom fields. Empty when the ticket
    was created."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    actor: Mapped[User] = relationship(lazy="raise")
