from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base
from supportapp.modules.identity.models import CustomerOrg


class BusinessCalendar(Base):
    """When time counts towards service levels. See `business_time` for the meaning."""

    __tablename__ = "business_calendar"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    timezone: Mapped[str] = mapped_column(String(64))
    """An IANA name, such as Europe/Berlin."""
    periods: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """Each has weekday (0 is Monday), start and end (HH:MM; an end of 00:00 is midnight)."""
    holidays: Mapped[list[str]] = mapped_column(JSONB)
    """ISO dates on which no time counts."""


class SlaPolicy(Base):
    """Target times in a project, for one customer organisation or for everyone else."""

    __tablename__ = "sla_policy"
    __table_args__ = (
        UniqueConstraint("project_id", "customer_org_id", postgresql_nulls_not_distinct=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"))
    customer_org_id: Mapped[UUID | None] = mapped_column(ForeignKey("customer_org.id"), index=True)
    calendar_id: Mapped[UUID] = mapped_column(ForeignKey("business_calendar.id"), index=True)
    targets: Mapped[dict[str, dict[str, int | None]]] = mapped_column(JSONB)
    """Minutes by priority and metric."""

    customer_org: Mapped[CustomerOrg | None] = relationship(lazy="raise")
    calendar: Mapped[BusinessCalendar] = relationship(lazy="raise")
