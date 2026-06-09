"""Make categorization_objects.category_id / cost_center_id nullable.

A rule may now set just one axis (e.g. a category but no cost center). The
"at least one is set" invariant is enforced in the API, not the schema.

Revision ID: 0005
Revises: 0004
Create Date: 2026-06-09
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("categorization_objects") as batch:
        batch.alter_column("category_id", existing_type=sa.Integer(), nullable=True)
        batch.alter_column("cost_center_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("categorization_objects") as batch:
        batch.alter_column("category_id", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("cost_center_id", existing_type=sa.Integer(), nullable=False)
