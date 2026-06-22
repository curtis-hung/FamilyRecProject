"""Enforce at-most-one central account (Phase 2, slice 2.1).

There is exactly one ``accounts`` row with ``kind = 'central'`` — the family's
reimbursement bank account (docs/architecture.md §1.2). A partial UNIQUE index
enforces *at most* one such row at the DB level (SQLite supports partial
indexes); "at least one" is the app's job — the row is created when the trainer
sets up the central account. Credit-card rows are unaffected (the index only
covers ``kind = 'central'``).

Revision ID: 0010
Revises: 0009
Create Date: 2026-06-21
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "uq_one_central_account"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "accounts",
        ["kind"],
        unique=True,
        sqlite_where=sa.text("kind = 'central'"),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="accounts")
