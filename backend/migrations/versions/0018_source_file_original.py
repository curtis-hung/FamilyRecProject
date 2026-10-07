"""Keep each import's original file + the mapping it was read with.

``source_files.content_text`` is the statement as CSV text (an ``.xlsx`` is
stored after conversion) and ``source_files.mapping_json`` is the column mapping
used to read it. Together they let the operator fix an account's mapping after
import ("Fix mapping" on the Accounts tab): the app re-reads the stored file
under the corrected mapping and updates the existing rows in place. Both are
NULL for imports made before this migration — those need one delete + re-import
to become fixable. The DB is SQLCipher-encrypted, and the seed.db export strips
``source_files`` entirely, so the stored statements never ship.

Revision ID: 0018
Revises: 0017
Create Date: 2026-10-06
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("source_files", sa.Column("content_text", sa.Text(), nullable=True))
    op.add_column("source_files", sa.Column("mapping_json", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("source_files", "mapping_json")
    op.drop_column("source_files", "content_text")
