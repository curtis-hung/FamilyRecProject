"""Add dock_snoozes (snooze flag-dock entries until a date).

Slice 1A.10. A flag-dock entry (currently: an overdue recurring bill) can be
snoozed until a date — it hides from the dock until then. Keyed by a stable
entry key like ``recurring:<rule_id>``.

Revision ID: 0008
Revises: 0007
Create Date: 2026-06-14
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dock_snoozes",
        sa.Column("entry_key", sa.String, primary_key=True),
        sa.Column("snoozed_until", sa.Date, nullable=False),
        sa.Column(
            "created_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("dock_snoozes")
