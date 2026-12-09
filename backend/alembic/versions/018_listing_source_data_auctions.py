"""listings.source_data JSON for auction meta (datetime, bids, …).

Revision ID: 018
Revises: 017
"""

from alembic import op
import sqlalchemy as sa


revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        rows = bind.execute(sa.text(f"PRAGMA table_info({table})")).fetchall()
        return any(row[1] == column for row in rows)
    rows = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_name = :table AND column_name = :column
            """
        ),
        {"table": table, "column": column},
    ).fetchall()
    return bool(rows)


def upgrade() -> None:
    if not _has_column("listings", "source_data"):
        op.add_column("listings", sa.Column("source_data", sa.JSON(), nullable=True))


def downgrade() -> None:
    if _has_column("listings", "source_data"):
        op.drop_column("listings", "source_data")
