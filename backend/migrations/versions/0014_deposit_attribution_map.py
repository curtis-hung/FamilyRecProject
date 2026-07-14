"""Add deposit_attribution_map — learned deposit-payer → building (Chunk C).

Remembers the operator's explicit central-deposit attributions so future
deposits from the same payer auto-attribute even when the statement names the
management company rather than the building.

Revision ID: 0014
Revises: 0013
Create Date: 2026-07-14
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "deposit_attribution_map",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("payer_key", sa.String, nullable=False),
        sa.Column(
            "cost_center_id", sa.Integer, sa.ForeignKey("cost_centers.id"), nullable=False
        ),
        sa.Column("occurrence_count", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()
        ),
        sa.Column(
            "updated_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()
        ),
        sa.UniqueConstraint("payer_key", name="uq_deposit_payer_key"),
    )


def downgrade() -> None:
    op.drop_table("deposit_attribution_map")
