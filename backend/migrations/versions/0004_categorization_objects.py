"""Add categorization_objects (rules + recurring expectations).

Unified user-authored rule table for slice 1A.5 — `recurring_expectation` and
`one_off_rule` kinds. Geography rules keep their own table (slice 1A.7).

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "categorization_objects",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("category_id", sa.Integer, sa.ForeignKey("categories.id"), nullable=False),
        sa.Column(
            "cost_center_id", sa.Integer, sa.ForeignKey("cost_centers.id"), nullable=False
        ),
        sa.Column("vendor_mode", sa.String, nullable=False),
        sa.Column("vendor_pattern", sa.String, nullable=False),
        sa.Column("amount_min_cents", sa.Integer),
        sa.Column("amount_max_cents", sa.Integer),
        sa.Column("account_ids", sa.Text),  # JSON list; NULL = any
        sa.Column("frequency", sa.String),
        sa.Column("expected_day", sa.Integer),
        sa.Column("tolerance_days", sa.Integer),
        sa.Column("expected_card_id", sa.Integer, sa.ForeignKey("accounts.id")),
        sa.Column("typical_amount_min_cents", sa.Integer),
        sa.Column("typical_amount_max_cents", sa.Integer),
        sa.Column("priority", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("notes", sa.Text),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "kind IN ('recurring_expectation','one_off_rule')", name="ck_catobj_kind"
        ),
        sa.CheckConstraint(
            "vendor_mode IN ('substring','regex','exact')", name="ck_catobj_vendor_mode"
        ),
    )
    op.create_index("ix_catobj_kind", "categorization_objects", ["kind"])
    op.create_index("ix_catobj_is_active", "categorization_objects", ["is_active"])


def downgrade() -> None:
    op.drop_table("categorization_objects")
