from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import Project
from supportapp.modules.tickets.models import Attachment, Comment, Ticket


class Direction(StrEnum):
    IN = "in"
    """From the remote system to here."""
    OUT = "out"
    BOTH = "both"

    @property
    def incoming(self) -> bool:
        return self is not Direction.OUT

    @property
    def outgoing(self) -> bool:
        return self is not Direction.IN


class ConflictRule(StrEnum):
    """Who wins if both sides have changed a field."""

    LOCAL = "local"
    REMOTE = "remote"
    NEWEST = "newest"
    ASK = "ask"


class Side(StrEnum):
    LOCAL = "local"
    REMOTE = "remote"


class PauseReason(StrEnum):
    PERSON = "person"
    AUTHENTICATION = "authentication"
    """The remote system refuses the credentials, or they cannot be read."""


class LinkState(StrEnum):
    DRAFT = "draft"
    """Being set up. Nothing has been copied."""
    ACTIVE = "active"
    PAUSED = "paused"
    """What happens is remembered and copied later."""


class ImportMode(StrEnum):
    """Which of the remote tickets that exist at the start come here."""

    NEW = "new"
    """None of them."""
    UNFINISHED = "unfinished"
    ALL = "all"


class Review(StrEnum):
    """Why a person has to look at a linked ticket. It is not synchronised until then."""

    DELETED = "deleted"
    """The remote ticket no longer exists, or the account cannot see it."""
    MOVED = "moved"
    """The remote ticket is now in another scope."""
    DUPLICATE = "duplicate"
    """The remote ticket already belongs to another ticket here."""
    DETACHED = "detached"
    """A person has ended the link. The row stays, or the remote ticket would come here again."""


class LogLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


def _time() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True))


def _maybe_time() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True))


class Connection(Base):
    """An account in another system."""

    __tablename__ = "connection"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    kind: Mapped[str] = mapped_column(String(50))
    """The name of the connector's entry point. Never changes."""
    name: Mapped[str] = mapped_column(String(200), unique=True)
    config: Mapped[str] = mapped_column(Text)
    """Encrypted JSON."""
    pause_reason: Mapped[PauseReason | None] = mapped_column(enum_column(PauseReason))
    """Set while paused."""
    blocked_until: Mapped[datetime | None] = _maybe_time()
    """The remote system asked for a break."""
    last_success_at: Mapped[datetime | None] = _maybe_time()
    last_error_at: Mapped[datetime | None] = _maybe_time()
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _time()

    @property
    def is_paused(self) -> bool:
        return self.pause_reason is not None


class ProjectLink(Base):
    """Says that tickets in a part of the remote system belong to one of our projects."""

    __tablename__ = "project_link"
    __table_args__ = (
        UniqueConstraint("connection_id", "remote_scope"),
        # Otherwise it would be unclear where a new ticket goes.
        Index(
            "uq_project_link_outgoing",
            "connection_id",
            "project_id",
            unique=True,
            postgresql_where=text("direction IN ('out', 'both')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connection.id"))
    remote_scope: Mapped[str] = mapped_column(String(200))
    remote_name: Mapped[str] = mapped_column(String(200))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("project.id"), index=True)
    direction: Mapped[Direction] = mapped_column(enum_column(Direction))
    state: Mapped[LinkState] = mapped_column(enum_column(LinkState))
    sync_comments: Mapped[bool]
    sync_attachments: Mapped[bool]
    send_internal: Mapped[bool]
    """Whether internal notes go to the remote system, as internal notes."""
    outgoing_since: Mapped[datetime | None] = _maybe_time()
    """Comments and files from before are not sent, because nobody expected that when writing."""
    internal_since: Mapped[datetime | None] = _maybe_time()
    """The same for internal notes."""
    poll_minutes: Mapped[int]
    import_mode: Mapped[ImportMode] = mapped_column(enum_column(ImportMode))
    started_at: Mapped[datetime | None] = _maybe_time()
    """Remote tickets from before are imported silently."""
    cursor: Mapped[datetime | None] = _maybe_time()
    """By the remote system's clock: every change up to here is known."""
    listed_at: Mapped[datetime | None] = _maybe_time()
    """When everything that existed at the start had been found."""
    poll_at: Mapped[datetime | None] = _maybe_time()
    remote_fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    """What the remote fields were when someone last looked at the mapping."""

    connection: Mapped[Connection] = relationship(lazy="raise")
    project: Mapped[Project] = relationship(lazy="raise")
    mappings: Mapped[list[FieldMapping]] = relationship(
        lazy="raise", order_by="FieldMapping.position", cascade="all, delete-orphan"
    )


class FieldMapping(Base):
    __tablename__ = "field_mapping"
    __table_args__ = (
        UniqueConstraint("project_link_id", "local_field"),
        UniqueConstraint("project_link_id", "remote_field", name="uq_field_mapping_remote_field"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_link_id: Mapped[UUID] = mapped_column(ForeignKey("project_link.id", ondelete="CASCADE"))
    position: Mapped[int]
    local_field: Mapped[str] = mapped_column(String(50))
    """See `LocalField`. "custom:" and an ID for a custom field."""
    remote_field: Mapped[str] = mapped_column(String(200))
    direction: Mapped[Direction] = mapped_column(enum_column(Direction))
    """Only as far as the project link's direction allows."""
    conflict: Mapped[ConflictRule] = mapped_column(enum_column(ConflictRule))
    to_local: Mapped[dict[str, str]] = mapped_column(JSONB)
    """For choices: our value by remote value. Several remote values can have the same."""
    to_remote: Mapped[dict[str, str]] = mapped_column(JSONB)


class ExternalPerson(Base):
    __tablename__ = "external_person"
    __table_args__ = (
        UniqueConstraint("connection_id", "remote_id"),
        Index(None, "connection_id", "email"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connection.id", ondelete="CASCADE"))
    remote_id: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    """Lower case. Finds the user here, unless an administrator has chosen one."""
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("user.id"), index=True)

    user: Mapped[User | None] = relationship(lazy="raise")


class ExternalLink(Base):
    """A ticket here, a ticket there, or both, and what has to be done about them.

    A change on either side only sets `due_at` and increases `requests`. Work that is due is thus
    remembered here and not in the queue, whose jobs are only reminders.
    """

    __tablename__ = "external_link"
    __table_args__ = (
        UniqueConstraint("connection_id", "remote_id"),
        UniqueConstraint("ticket_id", "connection_id"),
        Index(None, "project_link_id"),
        Index("ix_external_link_due", "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connection.id"))
    project_link_id: Mapped[UUID | None] = mapped_column(ForeignKey("project_link.id"))
    """Unknown until a ticket from a webhook has been read."""
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("ticket.id"))
    """None until it has come here, and always if it does not have to."""
    remote_id: Mapped[str | None] = mapped_column(String(255))
    """None until it has been created there."""
    remote_key: Mapped[str | None] = mapped_column(String(200))
    remote_url: Mapped[str | None] = mapped_column(Text)
    remote_requester: Mapped[str | None] = mapped_column(String(200))
    """Who asked, if that person has no account here."""

    bases: Mapped[dict[str, dict[str, Any]]] = mapped_column(JSONB, default=dict)
    """By local field, the values of both sides, "local" and "remote", when they last agreed. They
    are separate, because a conversion can lose details: a side has changed only if it differs from
    its own value."""
    sending: Mapped[dict[str, dict[str, Any]]] = mapped_column(JSONB, default=dict)
    """By local field, what is being written to the remote system: "local", "remote" as sent, and
    "there", which it replaces. If something is left here, it is not known whether that worked."""
    create_attempts: Mapped[int] = mapped_column(default=0)
    create_started_at: Mapped[datetime | None] = _maybe_time()
    """Set before a remote ticket is created, until it is known what happened."""

    due_at: Mapped[datetime | None] = _maybe_time()
    """When there is something to do next. None if nothing is."""
    requests: Mapped[int] = mapped_column(default=0)
    """Counts the reasons, to notice one that comes while the ticket is being synchronised."""
    is_bulk: Mapped[bool] = mapped_column(default=False)
    """Part of an import, so that others go first."""
    lease: Mapped[UUID | None]
    """Who is at work. Every step checks that it is still the one."""
    lease_until: Mapped[datetime | None] = _maybe_time()
    failures: Mapped[int] = mapped_column(default=0)
    """In a row."""

    review: Mapped[Review | None] = mapped_column(enum_column(Review))
    error: Mapped[str | None] = mapped_column(Text)
    """Why the last attempt did not finish."""
    problems: Mapped[dict[str, dict[str, Any]]] = mapped_column(JSONB, default=dict)
    """By local field, why its value could not be copied: "text". If the remote system refused it,
    also the values of both sides then, "local" and "there", to not try the same again."""

    first_seen_at: Mapped[datetime] = _time()
    last_synced_at: Mapped[datetime | None] = _maybe_time()
    read_at: Mapped[datetime | None] = _maybe_time()
    """When the remote ticket was last read, by our clock."""
    remote_updated_at: Mapped[datetime | None] = _maybe_time()
    """By the remote clock."""
    remote_updated_seen_at: Mapped[datetime | None] = _maybe_time()
    """When we first saw that value, by our clock."""

    connection: Mapped[Connection] = relationship(lazy="raise")
    project_link: Mapped[ProjectLink | None] = relationship(lazy="raise")
    ticket: Mapped[Ticket | None] = relationship(lazy="raise")
    conflicts: Mapped[list[SyncConflict]] = relationship(
        lazy="raise", order_by="SyncConflict.created_at", viewonly=True
    )


class ExternalComment(Base):
    """A comment that exists on both sides, or is being sent."""

    __tablename__ = "external_comment"
    __table_args__ = (
        UniqueConstraint("external_link_id", "remote_id"),
        UniqueConstraint("comment_id", "external_link_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    external_link_id: Mapped[UUID] = mapped_column(
        ForeignKey("external_link.id", ondelete="CASCADE")
    )
    comment_id: Mapped[UUID] = mapped_column(ForeignKey("ticket_comment.id", ondelete="CASCADE"))
    remote_id: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime | None] = _maybe_time()
    """Set before it is sent, until it is known what happened."""
    error: Mapped[str | None] = mapped_column(Text)
    """The remote system refused it."""

    comment: Mapped[Comment] = relationship(lazy="raise")


class ExternalAttachment(Base):
    """As for comments. One that could not be copied has no counterpart, but an error."""

    __tablename__ = "external_attachment"
    __table_args__ = (
        UniqueConstraint("external_link_id", "remote_id"),
        UniqueConstraint("attachment_id", "external_link_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    external_link_id: Mapped[UUID] = mapped_column(
        ForeignKey("external_link.id", ondelete="CASCADE")
    )
    attachment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ticket_attachment.id", ondelete="CASCADE")
    )
    remote_id: Mapped[str | None] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime | None] = _maybe_time()
    error: Mapped[str | None] = mapped_column(Text)

    attachment: Mapped[Attachment | None] = relationship(lazy="raise")


class SyncConflict(Base):
    """Both sides changed a field, and a person has to decide. Deleted when that is settled."""

    __tablename__ = "sync_conflict"
    __table_args__ = (UniqueConstraint("external_link_id", "local_field"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    external_link_id: Mapped[UUID] = mapped_column(
        ForeignKey("external_link.id", ondelete="CASCADE")
    )
    local_field: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(100))
    local_value: Mapped[Any] = mapped_column(JSONB)
    remote_value: Mapped[Any] = mapped_column(JSONB)
    local_text: Mapped[str] = mapped_column(Text)
    """As people read it."""
    remote_text: Mapped[str] = mapped_column(Text)
    choice: Mapped[Side | None] = mapped_column(enum_column(Side))
    revision: Mapped[int] = mapped_column(default=0)
    """Increases when one of the values changes, so that nobody decides about an old one."""
    created_at: Mapped[datetime] = _time()

    external_link: Mapped[ExternalLink] = relationship(lazy="raise")


class SyncLog(Base):
    """What was done, for administrators. Holds no texts of tickets. Kept for 30 days."""

    __tablename__ = "sync_log"
    __table_args__ = (
        Index(None, "created_at"),
        Index(None, "connection_id", "id"),
        Index(None, "external_link_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connection.id", ondelete="CASCADE"))
    external_link_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("external_link.id", ondelete="SET NULL")
    )
    level: Mapped[LogLevel] = mapped_column(enum_column(LogLevel))
    ticket_key: Mapped[str | None] = mapped_column(String(50))
    remote_key: Mapped[str | None] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _time()
