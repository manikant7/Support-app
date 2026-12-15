from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import Computed, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import Project


class Audience(StrEnum):
    DRAFT = "draft"
    """Staff only, and marked as unfinished."""
    STAFF = "staff"
    CUSTOMERS = "customers"
    """Customers and staff."""


class Article(Base):
    __tablename__ = "kb_article"
    __table_args__ = (Index(None, "search", postgresql_using="gin"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("project.id"), index=True)
    """Limits it to people who can see the project. Null is for everyone."""
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    """Markdown."""
    audience: Mapped[Audience] = mapped_column(enum_column(Audience))
    version: Mapped[int]
    """The number of its latest revision."""
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, title), 'A') || "
            "setweight(to_tsvector('english'::regconfig, body), 'B')",
            persisted=True,
        ),
        deferred=True,
        deferred_raiseload=True,
    )

    project: Mapped[Project | None] = relationship(lazy="joined")


class Revision(Base):
    """What an article said after each change. Rows are only ever added."""

    __tablename__ = "kb_revision"

    article_id: Mapped[UUID] = mapped_column(ForeignKey("kb_article.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    audience: Mapped[Audience] = mapped_column(enum_column(Audience))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    author: Mapped[User] = relationship(lazy="joined", innerjoin=True)
