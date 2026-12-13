from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import (
    Column,
    Dialect,
    ForeignKey,
    SmallInteger,
    String,
    Table,
    Text,
    TypeDecorator,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column


class StatusCategory(StrEnum):
    """What a status means, whatever a project calls it."""

    NEW = "new"
    OPEN = "open"
    WAITING = "waiting"
    """Nothing to do until someone else acts. The time to resolution stands still."""
    RESOLVED = "resolved"
    CLOSED = "closed"
    """Final. Customers can no longer reply."""

    @property
    def is_done(self) -> bool:
        return self in (StatusCategory.RESOLVED, StatusCategory.CLOSED)


class Priority(StrEnum):
    """From least to most urgent."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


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


class FieldType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    SELECT = "select"
    CHECKBOX = "checkbox"


project_access = Table(
    "project_access",
    Base.metadata,
    Column("user_id", ForeignKey("user.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "project_id", ForeignKey("project.id", ondelete="CASCADE"), primary_key=True, index=True
    ),
)
"""The projects of staff who do not work in all of them."""


class Project(Base):
    __tablename__ = "project"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    key: Mapped[str] = mapped_column(String(10), unique=True)
    """The prefix of its ticket keys, such as OPS in OPS-12. Never changes."""
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    customer_visible: Mapped[bool] = mapped_column(default=False)
    """Whether customers can see this project and their own tickets in it."""
    is_archived: Mapped[bool] = mapped_column(default=False)
    last_ticket_number: Mapped[int] = mapped_column(default=0)
    restrict_transitions: Mapped[bool] = mapped_column(default=False, server_default=false())
    """If false, a ticket can go from any status to any other."""


status_transition = Table(
    "status_transition",
    Base.metadata,
    Column("from_id", ForeignKey("status.id", ondelete="CASCADE"), primary_key=True),
    Column("to_id", ForeignKey("status.id", ondelete="CASCADE"), primary_key=True),
)


class Status(Base):
    __tablename__ = "status"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"), index=True)
    name: Mapped[str] = mapped_column(String(50))
    category: Mapped[StatusCategory] = mapped_column(enum_column(StatusCategory))
    """Never changes, because tickets keep a copy of it."""
    position: Mapped[int] = mapped_column(SmallInteger)

    next: Mapped[list[Status]] = relationship(
        secondary=status_transition,
        primaryjoin=lambda: Status.id == status_transition.c.from_id,
        secondaryjoin=lambda: Status.id == status_transition.c.to_id,
        lazy="raise",
    )
    """Where a ticket can go from here, if the project restricts transitions."""


class TicketType(Base):
    __tablename__ = "ticket_type"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"), index=True)
    name: Mapped[str] = mapped_column(String(50))
    position: Mapped[int] = mapped_column(SmallInteger)


class CustomField(Base):
    """Tickets hold the values, by field ID. Values of a deleted field are ignored."""

    __tablename__ = "custom_field"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"), index=True)
    name: Mapped[str] = mapped_column(String(50))
    hint: Mapped[str] = mapped_column(String(200), default="")
    type: Mapped[FieldType] = mapped_column(enum_column(FieldType))
    """Never changes, because existing values would no longer fit."""
    options: Mapped[list[str]] = mapped_column(JSONB, default=list)
    """Only for SELECT."""
    required: Mapped[bool] = mapped_column(default=False)
    customer_visible: Mapped[bool] = mapped_column(default=False)
    position: Mapped[int] = mapped_column(SmallInteger)
