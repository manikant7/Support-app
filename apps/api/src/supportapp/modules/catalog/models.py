from uuid import UUID, uuid7

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base
from supportapp.modules.projects.models import Priority, PriorityColumn, Project


class CatalogItem(Base):
    """Something customers can ask for, with a form. Asking creates a ticket."""

    __tablename__ = "catalog_item"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(200))
    """A heading to list it under. May be empty."""
    summary: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str] = mapped_column(Text)
    """Markdown, shown above the form."""
    field_ids: Mapped[list[str]] = mapped_column(JSONB)
    """Custom fields to ask for, in order. May contain deleted ones."""
    type_id: Mapped[UUID] = mapped_column(ForeignKey("ticket_type.id"), index=True)
    priority: Mapped[Priority] = mapped_column(PriorityColumn)
    team_id: Mapped[UUID | None] = mapped_column(ForeignKey("team.id"), index=True)
    is_active: Mapped[bool]

    project: Mapped[Project] = relationship(lazy="raise")
