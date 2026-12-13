from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    Dialect,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import CustomerOrg, Team, User
from supportapp.modules.projects.models import Project

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class TicketType(StrEnum):
    INCIDENT = "incident"
    REQUEST = "request"


class Status(StrEnum):
    """The fixed categories. Configurable statuses (M2) will each belong to one of them."""

    NEW = "new"
    OPEN = "open"
    WAITING = "waiting"
    RESOLVED = "resolved"
    CLOSED = "closed"

    @property
    def is_done(self) -> bool:
        return self in (Status.RESOLVED, Status.CLOSED)


class Priority(StrEnum):
    """From least to most urgent."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Visibility(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    """Staff only. Never shown to customers."""


PRIORITY_RANKS = {priority: rank for rank, priority in enumerate(Priority, start=1)}
PRIORITY_BY_RANK = {rank: priority for priority, rank in PRIORITY_RANKS.items()}


class PriorityColumn(TypeDecorator[Priority]):
    """Stores the rank, so that the database can sort by urgency."""

    impl = SmallInteger
    cache_ok = True

    def process_bind_param(self, value: Priority | None, dialect: Dialect) -> int | None:
        return None if value is None else PRIORITY_RANKS[value]

    def process_result_value(self, value: Any | None, dialect: Dialect) -> Priority | None:
        return None if value is None else PRIORITY_BY_RANK[value]


class Ticket(Base):
    __tablename__ = "ticket"
    __table_args__ = (
        UniqueConstraint("project_id", "number"),
        Index(None, "updated_at", "id"),
        Index(None, "created_at", "id"),
        Index(None, "priority", "id"),
        Index(None, "assignee_id", "updated_at"),
        Index(None, "team_id", "updated_at"),
        Index(None, "requester_id", "updated_at"),
        Index(None, "customer_org_id", "updated_at"),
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
    type: Mapped[TicketType] = mapped_column(enum_column(TicketType))
    status: Mapped[Status] = mapped_column(enum_column(Status))
    priority: Mapped[Priority] = mapped_column(PriorityColumn)
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    assignee_id: Mapped[UUID | None] = mapped_column(ForeignKey("user.id"))
    team_id: Mapped[UUID | None] = mapped_column(ForeignKey("team.id"))
    customer_org_id: Mapped[UUID | None] = mapped_column(ForeignKey("customer_org.id"))
    """The requester's organisation when the ticket was created. Its members can see it."""
    version: Mapped[int] = mapped_column(default=1)
    """Increases with every edit, so that two people cannot overwrite each other unseen."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english'::regconfig, title || ' ' || description)", persisted=True),
        deferred=True,
        deferred_raiseload=True,
    )

    project: Mapped[Project] = relationship(lazy="raise")
    requester: Mapped[User] = relationship(lazy="raise", foreign_keys=requester_id)
    assignee: Mapped[User | None] = relationship(lazy="raise", foreign_keys=assignee_id)
    team: Mapped[Team | None] = relationship(lazy="raise")
    customer_org: Mapped[CustomerOrg | None] = relationship(lazy="raise")

    @property
    def key(self) -> str:
        return f"{self.project.key}-{self.number}"


class Comment(Base):
    __tablename__ = "ticket_comment"
    __table_args__ = (Index(None, "ticket_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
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
    """Each has field, old and new as shown at the time, and old_id and new_id for people
    and teams. Empty when the ticket was created."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    actor: Mapped[User] = relationship(lazy="raise")
