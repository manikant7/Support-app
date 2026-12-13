from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid7

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column
from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import Project


class Tls(StrEnum):
    STARTTLS = "starttls"
    """Starts without encryption, and refuses to go on if the server does not offer it."""
    TLS = "tls"
    NONE = "none"


class SignIn(StrEnum):
    NONE = "none"
    PASSWORD = "password"  # noqa: S105
    MICROSOFT = "microsoft"
    """Microsoft 365, as an application (client credentials)."""
    GOOGLE = "google"
    """Google Workspace, as a service account with domain-wide delegation. Refresh tokens end when
    the person changes their password, so they do not suit a server."""


class Mailbox(Base):
    """An address that this application sends from, and may receive at."""

    __tablename__ = "mailbox"
    __table_args__ = (
        Index("uq_mailbox_default", "is_default", unique=True, postgresql_where=text("is_default")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    address: Mapped[str] = mapped_column(String(320), unique=True)
    """Always lower case."""
    name: Mapped[str] = mapped_column(String(200))
    """What recipients see beside the address."""
    is_default: Mapped[bool]
    """Used for everything that belongs to no project with a mailbox."""
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("project.id"), index=True)
    """Email about its tickets comes from here, and new tickets go there. Required for receiving."""
    accept_unknown: Mapped[bool]
    """Whether people without an account can open tickets, which creates a customer account."""
    staff_can_reply: Mapped[bool]
    """Whether an answer by staff to one of our emails goes to the customer. Otherwise it becomes an
    internal note."""

    smtp_host: Mapped[str] = mapped_column(String(255))
    smtp_port: Mapped[int]
    smtp_tls: Mapped[Tls] = mapped_column(enum_column(Tls))
    imap_host: Mapped[str] = mapped_column(String(255))
    """Empty if it only sends."""
    imap_port: Mapped[int]
    imap_tls: Mapped[Tls] = mapped_column(enum_column(Tls))
    imap_folder: Mapped[str] = mapped_column(String(255))

    sign_in: Mapped[SignIn] = mapped_column(enum_column(SignIn))
    username: Mapped[str] = mapped_column(String(320))
    tenant_id: Mapped[str] = mapped_column(String(200))
    client_id: Mapped[str] = mapped_column(String(200))
    """This and the tenant only for Microsoft."""
    secret: Mapped[str | None] = mapped_column(Text)
    """Encrypted: a password, client secret or the JSON key of a service account."""

    receive_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """Older messages are not ours. Set when receiving is set up."""
    uid_validity: Mapped[int | None] = mapped_column(BigInteger)
    last_uid: Mapped[int] = mapped_column(BigInteger, default=0)
    """Everything up to here is in `incoming_email`."""
    sending_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sending_error: Mapped[str | None] = mapped_column(Text)
    receiving_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receiving_error: Mapped[str | None] = mapped_column(Text)
    """None if the last attempt worked."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project | None] = relationship(lazy="raise")


class OutgoingKind(StrEnum):
    MESSAGE = "message"
    CONFIRMATION = "confirmation"
    FILES = "files"
    RESET = "reset"
    """This and the next contain a password link, which is made when sending, so that it is never
    stored."""
    INVITATION = "invitation"


class OutgoingState(StrEnum):
    QUEUED = "queued"
    SENDING = "sending"
    """If the worker dies now, nobody knows whether it was sent. It is then sent again, under the
    same Message-ID, by which most servers recognise a duplicate."""
    SENT = "sent"
    FAILED = "failed"


class OutgoingEmail(Base):
    __tablename__ = "outgoing_email"
    __table_args__ = (
        Index(
            "ix_outgoing_email_due",
            "next_attempt_at",
            postgresql_where=text("state IN ('queued', 'sending')"),
        ),
        Index(
            "ix_outgoing_email_problem",
            "id",
            postgresql_where=text("error IS NOT NULL AND state IN ('queued', 'failed')"),
        ),
        Index(None, "ticket_id", "recipient_id"),
        Index(None, "recipient_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    kind: Mapped[OutgoingKind] = mapped_column(enum_column(OutgoingKind))
    message_id: Mapped[str] = mapped_column(String(400), unique=True)
    """Random, and sent to nobody but the recipient. So an answer that names it comes from someone
    who has the recipient's email."""
    mailbox_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("mailbox.id", ondelete="SET NULL"), index=True
    )
    """Without one, a mailbox is chosen when sending."""
    recipient_id: Mapped[UUID] = mapped_column(ForeignKey("user.id"))
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    """Markdown. Emptied after sending."""
    state: Mapped[OutgoingState] = mapped_column(enum_column(OutgoingState))
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """While sending, when to assume that the worker died."""
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    recipient: Mapped[User] = relationship(lazy="raise")


class IncomingState(StrEnum):
    PENDING = "pending"
    DONE = "done"
    IGNORED = "ignored"
    """Deliberately: an automatic answer, a duplicate, or our own."""
    REFUSED = "refused"
    """The sender may not write here. An administrator can look and try again."""
    FAILED = "failed"


class IncomingEmail(Base):
    """A message in a mailbox. The message itself stays on the mail server."""

    __tablename__ = "incoming_email"
    __table_args__ = (
        UniqueConstraint("mailbox_id", "uid_validity", "uid"),
        Index(
            "ix_incoming_email_pending",
            "mailbox_id",
            "next_attempt_at",
            postgresql_where=text("state = 'pending'"),
        ),
        Index(
            "ix_incoming_email_problem",
            "id",
            postgresql_where=text(
                "reason IS NOT NULL AND state IN ('pending', 'refused', 'failed')"
            ),
        ),
        Index(None, "message_id"),
        Index(None, "sender", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    mailbox_id: Mapped[UUID] = mapped_column(ForeignKey("mailbox.id", ondelete="CASCADE"))
    uid_validity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[str | None] = mapped_column(String(400))
    """Or a hash of the message if it has no usable one. None until it has been read."""
    sender: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(300), default="")
    state: Mapped[IncomingState] = mapped_column(enum_column(IncomingState))
    reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ticket_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ticket.id", ondelete="SET NULL"), index=True
    )
    """Set as soon as its text is there. The files follow one by one."""
    comment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ticket_comment.id", ondelete="SET NULL"), index=True
    )
    """None if it opened the ticket."""
    files_done: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    mailbox: Mapped[Mailbox] = relationship(lazy="raise")


class PasswordRequest(Base):
    """Recent uses of "Forgot password?", to limit them."""

    __tablename__ = "password_request"
    __table_args__ = (Index(None, "email", "created_at"), Index(None, "ip_address", "created_at"))

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    email: Mapped[str] = mapped_column(String(320))
    ip_address: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
