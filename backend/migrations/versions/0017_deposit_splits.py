"""Lump-sum deposit split across buildings (Phase 2, §10 slice 2.6 / C4).

A single reimbursement deposit can be split into per-building child rows so one
lump sum settles several buildings at once. Each child is a normal per-building
reimbursement transaction (so reconciliation / dashboards / carry-forward are
unchanged); the original deposit is snapshotted into ``deposit_splits`` so the
split can be undone, and each child points back via ``transactions.deposit_split_id``.

Revision ID: 0017
Revises: 0016
Create Date: 2026-07-23
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Snapshot of the original deposit, enough to recreate it verbatim on undo.
    op.create_table(
        "deposit_splits",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("posted_date", sa.Date, nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("currency", sa.String, nullable=False, server_default=sa.text("'USD'")),
        sa.Column("description_raw", sa.Text, nullable=False),
        sa.Column("description_normalized", sa.Text, nullable=False),
        sa.Column("merchant", sa.String, nullable=True),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("dedupe_key", sa.String, nullable=False),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()
        ),
    )
    # Plain indexed column — no inline FK, because SQLite can't ALTER-ADD a
    # constrained column without a full table rebuild (which would risk the
    # STORED generated flag_color_effective column). SQLite doesn't enforce FKs
    # by default anyway; the model keeps the ForeignKey for the ORM, and the
    # index name matches its `index=True` default (ix_transactions_deposit_split_id).
    op.add_column("transactions", sa.Column("deposit_split_id", sa.Integer, nullable=True))
    op.create_index(
        "ix_transactions_deposit_split_id", "transactions", ["deposit_split_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_transactions_deposit_split_id", table_name="transactions")
    op.drop_column("transactions", "deposit_split_id")
    op.drop_table("deposit_splits")
