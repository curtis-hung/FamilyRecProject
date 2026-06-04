"""Add sort_order to categories.

Existing rows get their sort_order from current alphabetical order so the UI
state stays the same after the migration runs; new rows append to the end
(seed.py and the create endpoint both compute max + 1).

The sentinel `Uncategorized` row keeps a deterministic position (`sort_order = 0`)
so it can be reliably found / hidden.

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-04
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("categories") as batch:
        batch.add_column(
            sa.Column("sort_order", sa.Integer, nullable=False, server_default=sa.text("999"))
        )

    # Backfill: sentinel goes first (0), then existing rows in alphabetical order
    # starting at 10 with stride of 10 (gaps make targeted inserts cheaper).
    op.execute(
        """
        UPDATE categories
        SET sort_order = 0
        WHERE is_sentinel = 1
        """
    )
    # Renumber non-sentinel rows by name.
    rows = op.get_bind().execute(
        sa.text(
            "SELECT id FROM categories WHERE is_sentinel = 0 ORDER BY name"
        )
    ).fetchall()
    for i, (cid,) in enumerate(rows, start=1):
        op.get_bind().execute(
            sa.text("UPDATE categories SET sort_order = :so WHERE id = :id"),
            {"so": i * 10, "id": cid},
        )


def downgrade() -> None:
    with op.batch_alter_table("categories") as batch:
        batch.drop_column("sort_order")
