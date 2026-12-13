from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid7

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Table,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from supportapp.core.db import Base, enum_column


class Role(StrEnum):
    CUSTOMER = "customer"
    AGENT = "agent"
    MANAGER = "manager"
    ADMIN = "admin"

    @property
    def is_staff(self) -> bool:
        return self is not Role.CUSTOMER


STAFF_ROLES = [role for role in Role if role.is_staff]

# Real people who can sign in. As SQL, because queries must contain exactly the condition of a
# partial index to use it.
CURRENT_STAFF = "role <> 'customer' AND is_active AND NOT is_system"
CURRENT_CUSTOMER = "role = 'customer' AND is_active AND NOT is_system"


class CustomerOrg(Base):
    __tablename__ = "customer_org"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(200), unique=True)


team_member = Table(
    "team_member",
    Base.metadata,
    Column("team_id", ForeignKey("team.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("user.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class User(Base):
    """Never deleted, because tickets refer to their authors. Deactivated instead."""

    __tablename__ = "user"
    __table_args__ = (
        UniqueConstraint("oidc_issuer", "oidc_subject"),
        # For suggesting people while someone types. `person_words` is defined in migration 0006.
        # Two indexes, because there are usually very few staff among very many customers.
        Index(
            "ix_user_staff_words",
            text("person_words(name, email)"),
            postgresql_using="gin",
            postgresql_where=text(CURRENT_STAFF),
        ),
        Index(
            "ix_user_customer_words",
            text("person_words(name, email)"),
            postgresql_using="gin",
            postgresql_where=text(CURRENT_CUSTOMER),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    """Always lower case."""
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(enum_column(Role))
    is_active: Mapped[bool] = mapped_column(default=True)
    password_hash: Mapped[str | None]
    oidc_issuer: Mapped[str | None]
    oidc_subject: Mapped[str | None]
    customer_org_id: Mapped[UUID | None] = mapped_column(ForeignKey("customer_org.id"), index=True)
    """Only set for customers."""
    all_projects: Mapped[bool] = mapped_column(default=True, server_default=true())
    """If false, staff work only in the projects listed for them. Ignored for administrators, who
    see everything, and for customers."""
    is_system: Mapped[bool] = mapped_column(default=False, server_default=false())
    """Stands for a part of this application, such as automation, so that the history can name it.
    Nobody can sign in as it, choose it or see it in a list."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    customer_org: Mapped[CustomerOrg | None] = relationship(lazy="joined")


class Team(Base):
    __tablename__ = "team"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(200), unique=True)

    members: Mapped[list[User]] = relationship(
        secondary=team_member, lazy="raise", order_by=User.name
    )


class UserSession(Base):
    """A signed-in browser. The cookie holds a random token; only its hash is stored."""

    __tablename__ = "user_session"

    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(lazy="joined", innerjoin=True)


class PasswordLink(Base):
    """A single-use link for choosing a password. At most one per user."""

    __tablename__ = "password_link"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FailedLogin(Base):
    """Recent wrong passwords, to slow down guessing."""

    __tablename__ = "failed_login"
    __table_args__ = (
        Index(None, "email", "created_at"),
        Index(None, "ip_address", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    email: Mapped[str] = mapped_column(String(320))
    ip_address: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
