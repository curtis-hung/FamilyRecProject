"""Add indexes on hot filter/join columns (backend audit, 2026-07-08).

The reporting surfaces (dashboards, reconciliation, flag dock, the "Why?" panel)
repeatedly filter transactions by ``cost_center_id`` and join
``transaction_events`` by ``transaction_id``; import/account deletes filter by
``source_file_id``; the dock's overdue check filters by the two rule-ref columns.
None of these were indexed, so each query scanned the whole table. These indexes
are pure-additive (no behaviour change) — reads get faster, writes pay a small
maintenance cost, which is the right trade for this read-heavy app.

Revision ID: 0012
Revises: 0011
Create Date: 2026-07-08
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_transactions_cost_center_id", "transactions", ["cost_center_id"]
    )
    op.create_index(
        "ix_transactions_source_file_id", "transactions", ["source_file_id"]
    )
    op.create_index(
        "ix_transactions_categorizer_ref_id", "transactions", ["categorizer_ref_id"]
    )
    op.create_index(
        "ix_transactions_entity_ref_id", "transactions", ["entity_ref_id"]
    )
    op.create_index(
        "ix_transaction_events_transaction_id", "transaction_events", ["transaction_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_transaction_events_transaction_id", table_name="transaction_events")
    op.drop_index("ix_transactions_entity_ref_id", table_name="transactions")
    op.drop_index("ix_transactions_categorizer_ref_id", table_name="transactions")
    op.drop_index("ix_transactions_source_file_id", table_name="transactions")
    op.drop_index("ix_transactions_cost_center_id", table_name="transactions")
