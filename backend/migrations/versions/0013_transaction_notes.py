"""Add transactions.notes — free-text notes the operator types in the grid.

Revision ID: 0013
Revises: 0012
Create Date: 2026-07-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("transactions", sa.Column("notes", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("transactions", "notes")
