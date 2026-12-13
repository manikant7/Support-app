"""integrations"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_integrations"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connection",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("config", sa.Text(), nullable=False),
        sa.Column(
            "pause_reason",
            sa.Enum("person", "authentication", name="pausereason", native_enum=False, length=20),
            nullable=True,
        ),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection")),
        sa.UniqueConstraint("name", name=op.f("uq_connection_name")),
    )
    op.create_table(
        "project_link",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("remote_scope", sa.String(length=200), nullable=False),
        sa.Column("remote_name", sa.String(length=200), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "direction",
            sa.Enum("in", "out", "both", name="direction", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum("draft", "active", "paused", name="linkstate", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("sync_comments", sa.Boolean(), nullable=False),
        sa.Column("sync_attachments", sa.Boolean(), nullable=False),
        sa.Column("send_internal", sa.Boolean(), nullable=False),
        sa.Column("outgoing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("internal_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("poll_minutes", sa.Integer(), nullable=False),
        sa.Column(
            "import_mode",
            sa.Enum("new", "unfinished", "all", name="importmode", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cursor", sa.DateTime(timezone=True), nullable=True),
        sa.Column("listed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connection.id"],
            name=op.f("fk_project_link_connection_id_connection"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_project_link_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_link")),
        sa.UniqueConstraint(
            "connection_id", "remote_scope", name=op.f("uq_project_link_connection_id")
        ),
    )
    op.create_index(
        op.f("ix_project_link_project_id"), "project_link", ["project_id"], unique=False
    )
    op.create_index(
        "uq_project_link_outgoing",
        "project_link",
        ["connection_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("direction IN ('out', 'both')"),
    )
    op.create_table(
        "external_person",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("remote_id", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connection.id"],
            name=op.f("fk_external_person_connection_id_connection"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["user.id"], name=op.f("fk_external_person_user_id_user")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_person")),
        sa.UniqueConstraint(
            "connection_id", "remote_id", name=op.f("uq_external_person_connection_id")
        ),
    )
    op.create_index(
        op.f("ix_external_person_connection_id"),
        "external_person",
        ["connection_id", "email"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_person_user_id"), "external_person", ["user_id"], unique=False
    )
    op.create_table(
        "field_mapping",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_link_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("local_field", sa.String(length=50), nullable=False),
        sa.Column("remote_field", sa.String(length=200), nullable=False),
        sa.Column(
            "direction",
            sa.Enum("in", "out", "both", name="direction", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column(
            "conflict",
            sa.Enum(
                "local",
                "remote",
                "newest",
                "ask",
                name="conflictrule",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("to_local", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("to_remote", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_link_id"],
            ["project_link.id"],
            name=op.f("fk_field_mapping_project_link_id_project_link"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_field_mapping")),
        sa.UniqueConstraint(
            "project_link_id", "local_field", name=op.f("uq_field_mapping_project_link_id")
        ),
        sa.UniqueConstraint(
            "project_link_id", "remote_field", name="uq_field_mapping_remote_field"
        ),
    )
    op.create_table(
        "external_link",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("project_link_id", sa.Uuid(), nullable=True),
        sa.Column("ticket_id", sa.Uuid(), nullable=True),
        sa.Column("remote_id", sa.String(length=255), nullable=True),
        sa.Column("remote_key", sa.String(length=200), nullable=True),
        sa.Column("remote_url", sa.Text(), nullable=True),
        sa.Column("remote_requester", sa.String(length=200), nullable=True),
        sa.Column("bases", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sending", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("create_attempts", sa.Integer(), nullable=False),
        sa.Column("create_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("is_bulk", sa.Boolean(), nullable=False),
        sa.Column("lease", sa.Uuid(), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column(
            "review",
            sa.Enum(
                "deleted",
                "moved",
                "duplicate",
                "detached",
                name="review",
                native_enum=False,
                length=20,
            ),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("problems", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_updated_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connection.id"],
            name=op.f("fk_external_link_connection_id_connection"),
        ),
        sa.ForeignKeyConstraint(
            ["project_link_id"],
            ["project_link.id"],
            name=op.f("fk_external_link_project_link_id_project_link"),
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"], ["ticket.id"], name=op.f("fk_external_link_ticket_id_ticket")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_link")),
        sa.UniqueConstraint(
            "connection_id", "remote_id", name=op.f("uq_external_link_connection_id")
        ),
        sa.UniqueConstraint("ticket_id", "connection_id", name=op.f("uq_external_link_ticket_id")),
    )
    op.create_index(
        "ix_external_link_due",
        "external_link",
        ["due_at"],
        unique=False,
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_external_link_project_link_id"), "external_link", ["project_link_id"], unique=False
    )
    op.create_table(
        "external_attachment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_link_id", sa.Uuid(), nullable=False),
        sa.Column("attachment_id", sa.Uuid(), nullable=True),
        sa.Column("remote_id", sa.String(length=255), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["ticket_attachment.id"],
            name=op.f("fk_external_attachment_attachment_id_ticket_attachment"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["external_link_id"],
            ["external_link.id"],
            name=op.f("fk_external_attachment_external_link_id_external_link"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_attachment")),
        sa.UniqueConstraint(
            "attachment_id", "external_link_id", name=op.f("uq_external_attachment_attachment_id")
        ),
        sa.UniqueConstraint(
            "external_link_id", "remote_id", name=op.f("uq_external_attachment_external_link_id")
        ),
    )
    op.create_table(
        "external_comment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_link_id", sa.Uuid(), nullable=False),
        sa.Column("comment_id", sa.Uuid(), nullable=False),
        sa.Column("remote_id", sa.String(length=255), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["ticket_comment.id"],
            name=op.f("fk_external_comment_comment_id_ticket_comment"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["external_link_id"],
            ["external_link.id"],
            name=op.f("fk_external_comment_external_link_id_external_link"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_comment")),
        sa.UniqueConstraint(
            "comment_id", "external_link_id", name=op.f("uq_external_comment_comment_id")
        ),
        sa.UniqueConstraint(
            "external_link_id", "remote_id", name=op.f("uq_external_comment_external_link_id")
        ),
    )
    op.create_table(
        "sync_conflict",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_link_id", sa.Uuid(), nullable=False),
        sa.Column("local_field", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("local_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("remote_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("local_text", sa.Text(), nullable=False),
        sa.Column("remote_text", sa.Text(), nullable=False),
        sa.Column(
            "choice",
            sa.Enum("local", "remote", name="side", native_enum=False, length=20),
            nullable=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["external_link_id"],
            ["external_link.id"],
            name=op.f("fk_sync_conflict_external_link_id_external_link"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_conflict")),
        sa.UniqueConstraint(
            "external_link_id", "local_field", name=op.f("uq_sync_conflict_external_link_id")
        ),
    )
    op.create_table(
        "sync_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("external_link_id", sa.Uuid(), nullable=True),
        sa.Column(
            "level",
            sa.Enum("info", "warning", "error", name="loglevel", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("ticket_key", sa.String(length=50), nullable=True),
        sa.Column("remote_key", sa.String(length=200), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connection.id"],
            name=op.f("fk_sync_log_connection_id_connection"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["external_link_id"],
            ["external_link.id"],
            name=op.f("fk_sync_log_external_link_id_external_link"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_log")),
    )
    op.create_index(
        op.f("ix_sync_log_connection_id"), "sync_log", ["connection_id", "id"], unique=False
    )
    op.create_index(op.f("ix_sync_log_created_at"), "sync_log", ["created_at"], unique=False)
    op.create_index(
        op.f("ix_sync_log_external_link_id"), "sync_log", ["external_link_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_log_external_link_id"), table_name="sync_log")
    op.drop_index(op.f("ix_sync_log_created_at"), table_name="sync_log")
    op.drop_index(op.f("ix_sync_log_connection_id"), table_name="sync_log")
    op.drop_table("sync_log")
    op.drop_table("sync_conflict")
    op.drop_table("external_comment")
    op.drop_table("external_attachment")
    op.drop_index(op.f("ix_external_link_project_link_id"), table_name="external_link")
    op.drop_index(
        "ix_external_link_due",
        table_name="external_link",
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )
    op.drop_table("external_link")
    op.drop_table("field_mapping")
    op.drop_index(op.f("ix_external_person_user_id"), table_name="external_person")
    op.drop_index(op.f("ix_external_person_connection_id"), table_name="external_person")
    op.drop_table("external_person")
    op.drop_index(
        "uq_project_link_outgoing",
        table_name="project_link",
        postgresql_where=sa.text("direction IN ('out', 'both')"),
    )
    op.drop_index(op.f("ix_project_link_project_id"), table_name="project_link")
    op.drop_table("project_link")
    op.drop_table("connection")
