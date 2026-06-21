"""Add a display `sort_order` to the rule + learned-map lists.

Slice (1A.10 follow-up, 2026-06-21): the Rules tab gets drag-to-reorder on
"Your rules", "Location rules", and "Learned from your confirmations". This order
is **cosmetic only** — it controls how the lists are displayed, never how rules
match (rule precedence is still priority/specificity; learned entries still match
by exact merchant). Existing rows default to 0 and fall back to id, preserving
their current order until reordered.

Revision ID: 0009
Revises: 0008
Create Date: 2026-06-21
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("categorization_objects", "geography_rules", "learned_vendor_map")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("sort_order", sa.Integer, nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "sort_order")
