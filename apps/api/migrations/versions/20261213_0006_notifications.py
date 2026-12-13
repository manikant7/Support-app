"""notifications, followers, and indexes for mentions and due times

Revision ID: 0006_notifications
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_notifications"
down_revision: str | None = "0005_email"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The words of a name, and those of the email address before the @, which begin with an @. Not
# `to_tsvector`, whose rules would take "mina.park" for one word. Whoever changes this must also
# rebuild the indexes, and change `_SEPARATORS` in tickets/mentions.py and `words` in mentions.ts.
PERSON_WORDS = r"""
CREATE FUNCTION person_words(name text, email text) RETURNS tsvector
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
RETURN array_to_tsvector(array_remove(array_remove(string_to_array(
    regexp_replace(lower(name), '[\s.\-_''(),/+"&@]+', ' ', 'g')
    || regexp_replace(
        ' ' || split_part(lower(email), '@', 1), '[\s.\-_''(),/+"&@]+', ' @', 'g'
    ),
    ' '
), ''), '@'))
"""


def upgrade() -> None:
    op.create_table(
        "notification",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column("comment_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("in_app", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["user.id"], name="fk_notification_user_id_user", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name="fk_notification_ticket_id_ticket",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["ticket_comment.id"],
            name="fk_notification_comment_id_ticket_comment",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["user.id"], name="fk_notification_actor_id_user"),
        sa.PrimaryKeyConstraint("id", name="pk_notification"),
        sa.UniqueConstraint("user_id", "source_id", "kind", name="uq_notification_user_id"),
    )
    op.create_index(
        "ix_notification_user_id",
        "notification",
        ["user_id", "id"],
        postgresql_where=sa.text("in_app"),
    )
    op.create_index(
        "ix_notification_unread",
        "notification",
        ["user_id", "id"],
        postgresql_where=sa.text("in_app AND read_at IS NULL"),
    )
    op.create_table(
        "notification_settings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("channels", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
            name="fk_notification_settings_user_id_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_notification_settings"),
    )
    op.create_table(
        "ticket_follower",
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name="fk_ticket_follower_ticket_id_ticket",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["user.id"], name="fk_ticket_follower_user_id_user", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("ticket_id", "user_id", name="pk_ticket_follower"),
    )

    # Not built concurrently, because that would end the transaction, and with it the lock that
    # lets only one replica migrate. Writing waits for about a second per million rows.
    op.create_index("ix_project_access_project_id", "project_access", ["project_id"])
    op.create_index(
        "ix_sla_timer_due_at",
        "sla_timer",
        ["due_at"],
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )
    op.execute(PERSON_WORDS)
    for name, condition in (("staff", "role <> 'customer'"), ("customer", "role = 'customer'")):
        op.create_index(
            f"ix_user_{name}_words",
            "user",
            [sa.text("person_words(name, email)")],
            postgresql_using="gin",
            postgresql_where=sa.text(f"{condition} AND is_active AND NOT is_system"),
        )


def downgrade() -> None:
    op.drop_index("ix_user_customer_words", "user")
    op.drop_index("ix_user_staff_words", "user")
    op.execute("DROP FUNCTION person_words(text, text)")
    op.drop_index("ix_sla_timer_due_at", "sla_timer")
    op.drop_index("ix_project_access_project_id", "project_access")
    op.drop_table("ticket_follower")
    op.drop_table("notification_settings")
    op.drop_table("notification")
