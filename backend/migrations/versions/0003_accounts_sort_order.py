"""Add sort_order to accounts.

Mirrors migration 0002 for categories: a manual ordering column so the
Accounts panel can drag-and-drop reorder cards. Existing rows are backfilled by
current alphabetical order (stride 10) so the UI state is stable across the
migration; new cards append to the end (the create endpoint computes max + 10).

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-05
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("accounts") as batch:
        batch.add_column(
            sa.Column("sort_order", sa.Integer, nullable=False, server_default=sa.text("999"))
        )

    rows = op.get_bind().execute(
        sa.text("SELECT id FROM accounts ORDER BY display_name")
    ).fetchall()
    for i, (aid,) in enumerate(rows, start=1):
        op.get_bind().execute(
            sa.text("UPDATE accounts SET sort_order = :so WHERE id = :id"),
            {"so": i * 10, "id": aid},
        )


def downgrade() -> None:
    with op.batch_alter_table("accounts") as batch:
        batch.drop_column("sort_order")
