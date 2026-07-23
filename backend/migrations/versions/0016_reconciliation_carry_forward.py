"""Carry-forward of outstanding balances + write-offs (Phase 2, §10 slice 2.7).

Each ``reconciliation_entity_results`` row gains an **opening** balance (carried
from the previous run), a **write-off** total (explicitly forgiven this run), and
a **closing** balance (``opening + charges - reimbursements - writeoff``) — the
running total that rolls forward to the next run. A new
``reconciliation_writeoffs`` table records each operator write-off (which run,
which building, how much, and why) so it can be listed and undone; a run's
computed results are rebuilt on every recompute, but the write-offs (operator
decisions) live in their own table and survive.

Revision ID: 0016
Revises: 0015
Create Date: 2026-07-18
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Carry-forward columns on the per-building results. Default 0 keeps any
    # pre-existing rows meaning "no carry / nothing written off" until re-run.
    op.add_column(
        "reconciliation_entity_results",
        sa.Column("opening_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "reconciliation_entity_results",
        sa.Column("writeoff_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "reconciliation_entity_results",
        sa.Column("closing_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
    )

    op.create_table(
        "reconciliation_writeoffs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "reconciliation_run_id",
            sa.Integer,
            sa.ForeignKey("reconciliation_runs.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "cost_center_id", sa.Integer, sa.ForeignKey("cost_centers.id"), nullable=False
        ),
        # Positive = money owed to the family that we're forgiving (reduces the
        # closing balance so it stops rolling forward).
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("reason", sa.String, nullable=True),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()
        ),
    )


def downgrade() -> None:
    op.drop_table("reconciliation_writeoffs")
    op.drop_column("reconciliation_entity_results", "closing_cents")
    op.drop_column("reconciliation_entity_results", "writeoff_cents")
    op.drop_column("reconciliation_entity_results", "opening_cents")
