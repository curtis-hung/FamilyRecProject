"""Categories can be left out of totals; add Transfer + Interest.

The central (reimbursement) account statement is the account's full activity,
not just reimbursements: card payments, transfers between the family's own
accounts, brokerage moves and interest sit next to the deposits. Those rows
still get all three tags (house rules), but must never count as spending or in
a building's balance — a card payment would double-count the card's charges.

``categories.exclude_from_totals`` marks such a category (editable in Settings →
Categories). Two starter categories with it on are added once, unless a
category with that slug or name already exists (an existing one is left as the
operator made it).

Revision ID: 0019
Revises: 0018
Create Date: 2026-10-07
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STARTERS = (("transfer", "Transfer"), ("interest", "Interest"))


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column("exclude_from_totals", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    conn = op.get_bind()
    max_so = conn.execute(
        sa.text("SELECT COALESCE(MAX(sort_order), 0) FROM categories WHERE is_sentinel = 0")
    ).scalar() or 0
    for i, (slug, name) in enumerate(_STARTERS, start=1):
        exists = conn.execute(
            sa.text("SELECT 1 FROM categories WHERE slug = :slug OR lower(name) = lower(:name)"),
            {"slug": slug, "name": name},
        ).first()
        if exists:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO categories (name, slug, is_active, is_sentinel, sort_order, "
                "exclude_from_totals) VALUES (:name, :slug, 1, 0, :so, 1)"
            ),
            {"name": name, "slug": slug, "so": max_so + 10 * i},
        )


def downgrade() -> None:
    op.drop_column("categories", "exclude_from_totals")
