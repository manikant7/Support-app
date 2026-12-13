from uuid import UUID, uuid7

from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base
from supportapp.modules.projects.models import Project


class CannedReply(Base):
    """Belongs to one person, or to all staff of a project or of every project."""

    __tablename__ = "canned_reply"
    __table_args__ = (
        CheckConstraint("owner_id IS NULL OR project_id IS NULL", name="personal_or_project"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    """Only for personal ones, which nobody else sees."""
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("project.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    """Markdown with placeholders."""

    project: Mapped[Project | None] = relationship(lazy="raise")
