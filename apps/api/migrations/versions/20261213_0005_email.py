"""mailboxes, sent and received email

Revision ID: 0005_email
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_email"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "password_request",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_request")),
    )
    op.create_index(
        op.f("ix_password_request_email"), "password_request", ["email", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_password_request_ip_address"),
        "password_request",
        ["ip_address", "created_at"],
        unique=False,
    )
    op.create_table(
        "mailbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("address", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("accept_unknown", sa.Boolean(), nullable=False),
        sa.Column("staff_can_reply", sa.Boolean(), nullable=False),
        sa.Column("smtp_host", sa.String(length=255), nullable=False),
        sa.Column("smtp_port", sa.Integer(), nullable=False),
        sa.Column(
            "smtp_tls",
            sa.Enum("starttls", "tls", "none", name="tls", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("imap_host", sa.String(length=255), nullable=False),
        sa.Column("imap_port", sa.Integer(), nullable=False),
        sa.Column(
            "imap_tls",
            sa.Enum("starttls", "tls", "none", name="tls", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("imap_folder", sa.String(length=255), nullable=False),
        sa.Column(
            "sign_in",
            sa.Enum(
                "none",
                "password",
                "microsoft",
                "google",
                name="signin",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=320), nullable=False),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("receive_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uid_validity", sa.BigInteger(), nullable=True),
        sa.Column("last_uid", sa.BigInteger(), nullable=False),
        sa.Column("sending_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sending_error", sa.Text(), nullable=True),
        sa.Column("receiving_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("receiving_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_mailbox_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mailbox")),
        sa.UniqueConstraint("address", name=op.f("uq_mailbox_address")),
    )
    op.create_index(op.f("ix_mailbox_project_id"), "mailbox", ["project_id"], unique=False)
    op.create_index(
        "uq_mailbox_default",
        "mailbox",
        ["is_default"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "outgoing_email",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "message",
                "confirmation",
                "files",
                "reset",
                "invitation",
                name="outgoingkind",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("message_id", sa.String(length=400), nullable=False),
        sa.Column("mailbox_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=True),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "queued",
                "sending",
                "sent",
                "failed",
                name="outgoingstate",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailbox.id"],
            name=op.f("fk_outgoing_email_mailbox_id_mailbox"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_id"], ["user.id"], name=op.f("fk_outgoing_email_recipient_id_user")
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_outgoing_email_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outgoing_email")),
        sa.UniqueConstraint("message_id", name=op.f("uq_outgoing_email_message_id")),
    )
    op.create_index(
        "ix_outgoing_email_due",
        "outgoing_email",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('queued', 'sending')"),
    )
    op.create_index(
        op.f("ix_outgoing_email_mailbox_id"), "outgoing_email", ["mailbox_id"], unique=False
    )
    op.create_index(
        "ix_outgoing_email_problem",
        "outgoing_email",
        ["id"],
        unique=False,
        postgresql_where=sa.text("error IS NOT NULL AND state IN ('queued', 'failed')"),
    )
    op.create_index(
        op.f("ix_outgoing_email_recipient_id"),
        "outgoing_email",
        ["recipient_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outgoing_email_ticket_id"),
        "outgoing_email",
        ["ticket_id", "recipient_id"],
        unique=False,
    )
    op.create_table(
        "incoming_email",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mailbox_id", sa.Uuid(), nullable=False),
        sa.Column("uid_validity", sa.BigInteger(), nullable=False),
        sa.Column("uid", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.String(length=400), nullable=True),
        sa.Column("sender", sa.String(length=320), nullable=True),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "pending",
                "done",
                "ignored",
                "refused",
                "failed",
                name="incomingstate",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=True),
        sa.Column("comment_id", sa.Uuid(), nullable=True),
        sa.Column("files_done", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["ticket_comment.id"],
            name=op.f("fk_incoming_email_comment_id_ticket_comment"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailbox.id"],
            name=op.f("fk_incoming_email_mailbox_id_mailbox"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_incoming_email_ticket_id_ticket"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incoming_email")),
        sa.UniqueConstraint(
            "mailbox_id", "uid_validity", "uid", name=op.f("uq_incoming_email_mailbox_id")
        ),
    )
    op.create_index(
        op.f("ix_incoming_email_comment_id"), "incoming_email", ["comment_id"], unique=False
    )
    op.create_index(
        op.f("ix_incoming_email_message_id"), "incoming_email", ["message_id"], unique=False
    )
    op.create_index(
        "ix_incoming_email_pending",
        "incoming_email",
        ["mailbox_id", "next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_incoming_email_problem",
        "incoming_email",
        ["id"],
        unique=False,
        postgresql_where=sa.text(
            "reason IS NOT NULL AND state IN ('pending', 'refused', 'failed')"
        ),
    )
    op.create_index(
        op.f("ix_incoming_email_sender"), "incoming_email", ["sender", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_incoming_email_ticket_id"), "incoming_email", ["ticket_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("incoming_email")
    op.drop_table("outgoing_email")
    op.drop_table("mailbox")
    op.drop_table("password_request")
