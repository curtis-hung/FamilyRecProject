"""Reconciliation runs + per-entity results (Phase 2, §10 slices 2.3 / 2.5).

A ``reconciliation_runs`` row is one reconciliation over a date window; each
``reconciliation_entity_results`` row is a building's charges / reimbursements /
outstanding for that run.

Revision ID: 0011
Revises: 0010
Create Date: 2026-07-07
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("window_start", sa.Date, nullable=False),
        sa.Column("window_end", sa.Date, nullable=False),
        sa.Column("lag_buffer_days", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'completed'")),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()
        ),
        sa.Column("completed_at", sa.DateTime, nullable=True),
    )
    op.create_table(
        "reconciliation_entity_results",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "reconciliation_run_id",
            sa.Integer,
            sa.ForeignKey("reconciliation_runs.id"),
            nullable=False,
        ),
        sa.Column(
            "cost_center_id", sa.Integer, sa.ForeignKey("cost_centers.id"), nullable=False
        ),
        sa.Column("charges_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("reimbursements_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("outstanding_cents", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("charge_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("reimbursement_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'settled'")),
        sa.UniqueConstraint("reconciliation_run_id", "cost_center_id", name="uq_recon_entity"),
    )


def downgrade() -> None:
    op.drop_table("reconciliation_entity_results")
    op.drop_table("reconciliation_runs")
