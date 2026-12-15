from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import DateTime, ForeignKey, Index, SmallInteger, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.tickets.models import Ticket


class Outcome(StrEnum):
    DONE = "done"
    PARTLY = "partly"
    FAILED = "failed"


class Rule(Base):
    """What to do with tickets of a project, when, and on which conditions.

    Rules refer to statuses, types, fields, people and teams by ID, without constraints. If one of
    them is deleted, the rule stays as it is, is shown as broken and is skipped.
    """

    __tablename__ = "automation_rule"
    __table_args__ = (Index(None, "project_id", "position"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"))
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(SmallInteger)
    """Rules run in this order, and each sees what those before it did."""
    is_enabled: Mapped[bool]
    triggers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """These three as in `schemas.RuleIn`."""
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    match_any: Mapped[bool]
    """Whether one condition is enough."""
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    events: Mapped[list[str]] = mapped_column(ARRAY(String(60)))
    """What can set it off, copied from the triggers so that the database can look for it."""
    checked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Only for enabled rules that depend on time. Tickets that have been in their state since this
    moment or longer have had their turn."""
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PendingRun(Base):
    """Work for one job, which deletes the row when it is done. So it is done only once, even if the
    job runs again."""

    __tablename__ = "automation_pending"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(20))
    """The kind of trigger."""
    origin: Mapped[str | None] = mapped_column(String(60))
    changed_fields: Mapped[list[str]] = mapped_column(JSONB)
    """As in the history."""
    rule_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("automation_rule.id", ondelete="CASCADE"), index=True
    )
    """Only if time has set off a rule."""
    since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Since when the ticket was in the state that the rule waits for."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RuleRun(Base):
    """A rule that applied to a ticket. Kept for some weeks."""

    __tablename__ = "automation_run"
    __table_args__ = (
        Index(None, "rule_id", "id"),
        Index(None, "ticket_id", "rule_id", "created_at"),
        Index(None, "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    rule_id: Mapped[UUID] = mapped_column(ForeignKey("automation_rule.id", ondelete="CASCADE"))
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(20))
    outcome: Mapped[Outcome] = mapped_column(enum_column(Outcome))
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """Each has action (its position) and error."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship(lazy="raise")
