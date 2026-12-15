"""Job queue tables and worker heartbeat."""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A copy of Procrastinate's schema, so this migration does not change when the library is
# upgraded. Upgrades that change the schema need their own migration.
PROCRASTINATE_SQL = Path(__file__).parent.parent / "sql" / "procrastinate_3_12_0.sql"


def upgrade() -> None:
    # A raw cursor, because the file has many statements and literal % characters.
    cursor = op.get_bind().connection.cursor()
    cursor.execute(PROCRASTINATE_SQL.read_text(encoding="utf-8"))
    cursor.close()
    op.create_table(
        "job_heartbeat",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_job_heartbeat")),
    )


def downgrade() -> None:
    raise NotImplementedError("The initial migration cannot be reverted. Drop the database.")
