"""Add cost_centers.tally_threshold_cents — per-building red-flag threshold (C2).

A business building's running tally is flagged red when it's owed more than this
magnitude (or overpaid). NULL = no threshold (opt-in per building).

Revision ID: 0015
Revises: 0014
Create Date: 2026-07-15
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cost_centers", sa.Column("tally_threshold_cents", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("cost_centers", "tally_threshold_cents")
