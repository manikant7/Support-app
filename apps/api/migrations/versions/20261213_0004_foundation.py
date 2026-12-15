"""system accounts, and authors without an account

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user", sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("ticket_comment", sa.Column("author_name", sa.String(200), nullable=True))
    op.add_column("ticket_attachment", sa.Column("author_name", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("ticket_attachment", "author_name")
    op.drop_column("ticket_comment", "author_name")
    op.drop_column("user", "is_system")
