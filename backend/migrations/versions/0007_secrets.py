"""Add the secrets store (Anthropic API key, later the Teller key).

Slice 1A.9. A small key/value table living inside the SQLCipher-encrypted DB —
so the secret is encrypted at rest under the same passphrase, held in memory
only while unlocked, and carried by the future seed.db export naturally
(docs/decisions.md 2026-06-13; refines the architecture's "separate secrets.enc
file" wording to a DB-resident store).

Revision ID: 0007
Revises: 0006
Create Date: 2026-06-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "secrets",
        sa.Column("key", sa.String, primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column(
            "updated_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("secrets")
