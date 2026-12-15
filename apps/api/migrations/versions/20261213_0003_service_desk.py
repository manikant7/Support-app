"""Project access, configurable workflows, types and fields, service levels, the service
catalogue and the knowledge base.

Existing projects get the default workflow and types, and their tickets keep their status and
type. Version 0.1 cannot run on the result, so stop it first."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "business_calendar",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("periods", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("holidays", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business_calendar")),
        sa.UniqueConstraint("name", name=op.f("uq_business_calendar_name")),
    )
    op.create_table(
        "custom_field",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("hint", sa.String(length=200), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "text",
                "number",
                "date",
                "select",
                "checkbox",
                name="fieldtype",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("customer_visible", sa.Boolean(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_custom_field_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_field")),
    )
    op.create_index(
        op.f("ix_custom_field_project_id"), "custom_field", ["project_id"], unique=False
    )
    op.create_table(
        "kb_article",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "audience",
            sa.Enum("draft", "staff", "customers", name="audience", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english'::regconfig, title), 'A') || "
                "setweight(to_tsvector('english'::regconfig, body), 'B')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_kb_article_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_article")),
    )
    op.create_index(op.f("ix_kb_article_project_id"), "kb_article", ["project_id"], unique=False)
    op.create_index(
        op.f("ix_kb_article_search"), "kb_article", ["search"], unique=False, postgresql_using="gin"
    )
    op.create_table(
        "sla_policy",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("customer_org_id", sa.Uuid(), nullable=True),
        sa.Column("calendar_id", sa.Uuid(), nullable=False),
        sa.Column("targets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["calendar_id"],
            ["business_calendar.id"],
            name=op.f("fk_sla_policy_calendar_id_business_calendar"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_org_id"],
            ["customer_org.id"],
            name=op.f("fk_sla_policy_customer_org_id_customer_org"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_sla_policy_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_policy")),
        sa.UniqueConstraint(
            "project_id",
            "customer_org_id",
            name=op.f("uq_sla_policy_project_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(op.f("ix_sla_policy_calendar_id"), "sla_policy", ["calendar_id"], unique=False)
    op.create_index(
        op.f("ix_sla_policy_customer_org_id"), "sla_policy", ["customer_org_id"], unique=False
    )
    op.create_table(
        "status",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column(
            "category",
            sa.Enum(
                "new",
                "open",
                "waiting",
                "resolved",
                "closed",
                name="statuscategory",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_status_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_status")),
    )
    op.create_index(op.f("ix_status_project_id"), "status", ["project_id"], unique=False)
    op.create_table(
        "ticket_type",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_ticket_type_project_id_project")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_type")),
    )
    op.create_index(op.f("ix_ticket_type_project_id"), "ticket_type", ["project_id"], unique=False)
    op.create_table(
        "catalog_item",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.String(length=200), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("field_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("type_id", sa.Uuid(), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["project.id"], name=op.f("fk_catalog_item_project_id_project")
        ),
        sa.ForeignKeyConstraint(
            ["team_id"], ["team.id"], name=op.f("fk_catalog_item_team_id_team")
        ),
        sa.ForeignKeyConstraint(
            ["type_id"], ["ticket_type.id"], name=op.f("fk_catalog_item_type_id_ticket_type")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_item")),
    )
    op.create_index(
        op.f("ix_catalog_item_project_id"), "catalog_item", ["project_id"], unique=False
    )
    op.create_index(op.f("ix_catalog_item_team_id"), "catalog_item", ["team_id"], unique=False)
    op.create_index(op.f("ix_catalog_item_type_id"), "catalog_item", ["type_id"], unique=False)
    op.create_table(
        "kb_revision",
        sa.Column("article_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "audience",
            sa.Enum("draft", "staff", "customers", name="audience", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["article_id"], ["kb_article.id"], name=op.f("fk_kb_revision_article_id_kb_article")
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["user.id"], name=op.f("fk_kb_revision_author_id_user")
        ),
        sa.PrimaryKeyConstraint("article_id", "version", name=op.f("pk_kb_revision")),
    )
    op.create_table(
        "project_access",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_project_access_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
            name=op.f("fk_project_access_user_id_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "project_id", name=op.f("pk_project_access")),
    )
    op.create_table(
        "status_transition",
        sa.Column("from_id", sa.Uuid(), nullable=False),
        sa.Column("to_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["from_id"],
            ["status.id"],
            name=op.f("fk_status_transition_from_id_status"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["to_id"],
            ["status.id"],
            name=op.f("fk_status_transition_to_id_status"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("from_id", "to_id", name=op.f("pk_status_transition")),
    )
    op.create_table(
        "sla_timer",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column(
            "metric",
            sa.Enum("first_response", "resolution", name="metric", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("calendar_id", sa.Uuid(), nullable=False),
        sa.Column("target_minutes", sa.Integer(), nullable=True),
        sa.Column("consumed_seconds", sa.Integer(), nullable=False),
        sa.Column("running_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["calendar_id"],
            ["business_calendar.id"],
            name=op.f("fk_sla_timer_calendar_id_business_calendar"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["sla_policy.id"],
            name=op.f("fk_sla_timer_policy_id_sla_policy"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_sla_timer_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_timer")),
        sa.UniqueConstraint("ticket_id", "metric", name=op.f("uq_sla_timer_ticket_id")),
    )
    op.create_index(op.f("ix_sla_timer_calendar_id"), "sla_timer", ["calendar_id"], unique=False)
    op.create_index(op.f("ix_sla_timer_policy_id"), "sla_timer", ["policy_id"], unique=False)
    op.add_column(
        "project",
        sa.Column("restrict_transitions", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("ticket", sa.Column("type_id", sa.Uuid(), nullable=True))
    op.add_column("ticket", sa.Column("status_id", sa.Uuid(), nullable=True))
    op.alter_column("ticket", "status", new_column_name="status_category")
    op.execute("""
        INSERT INTO status (id, project_id, name, category, position)
        SELECT gen_random_uuid(), project.id, initcap(category), category, position - 1
        FROM project, unnest(ARRAY['new', 'open', 'waiting', 'resolved', 'closed'])
            WITH ORDINALITY AS categories (category, position)
    """)
    op.execute("""
        INSERT INTO ticket_type (id, project_id, name, position)
        SELECT gen_random_uuid(), project.id, types.name, types.position - 1
        FROM project, unnest(ARRAY['Request', 'Incident']) WITH ORDINALITY AS types (name, position)
    """)
    op.execute("""
        UPDATE ticket SET status_id = status.id, type_id = ticket_type.id
        FROM status, ticket_type
        WHERE status.project_id = ticket.project_id AND status.category = ticket.status_category
            AND ticket_type.project_id = ticket.project_id
            AND lower(ticket_type.name) = ticket.type
    """)
    op.alter_column("ticket", "type_id", nullable=False)
    op.alter_column("ticket", "status_id", nullable=False)
    op.drop_column("ticket", "type")
    # The history used to hold codes, and now holds names.
    op.execute("""
        UPDATE ticket_event SET changes = (
            SELECT jsonb_agg(
                CASE WHEN change->>'field' IN ('status', 'type') THEN change || jsonb_build_object(
                    'old', initcap(change->>'old'), 'new', initcap(change->>'new')
                ) ELSE change END ORDER BY position
            )
            FROM jsonb_array_elements(changes) WITH ORDINALITY AS entries (change, position)
        )
        WHERE changes @> '[{"field": "status"}]' OR changes @> '[{"field": "type"}]'
    """)
    op.add_column(
        "ticket",
        sa.Column(
            "impact",
            sa.Enum("low", "medium", "high", name="level", native_enum=False, length=20),
            nullable=True,
        ),
    )
    op.add_column(
        "ticket",
        sa.Column(
            "urgency",
            sa.Enum("low", "medium", "high", name="level", native_enum=False, length=20),
            nullable=True,
        ),
    )
    op.add_column(
        "ticket",
        sa.Column(
            "custom_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("ticket", sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_ticket_next_due_at"), "ticket", ["next_due_at", "id"], unique=False)
    op.create_index(
        "ix_ticket_unfinished_priority",
        "ticket",
        ["priority", "id"],
        unique=False,
        postgresql_where=sa.text("status_category IN ('new', 'open', 'waiting')"),
    )
    op.create_index(
        op.f("ix_ticket_project_id"), "ticket", ["project_id", "updated_at"], unique=False
    )
    op.create_index(op.f("ix_ticket_status_id"), "ticket", ["status_id"], unique=False)
    op.create_index(op.f("ix_ticket_type_id"), "ticket", ["type_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_ticket_type_id_ticket_type"), "ticket", "ticket_type", ["type_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("fk_ticket_status_id_status"), "ticket", "status", ["status_id"], ["id"]
    )
    op.add_column(
        "user",
        sa.Column("all_projects", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("Project settings would be lost. Restore a backup instead.")
