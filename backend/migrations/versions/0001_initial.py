"""Initial Phase 1A schema.

Creates: cost_centers, accounts, categories, source_files, csv_column_mappings,
transactions (with `flag_color_effective` generated column), transaction_events,
geography_rules, settings.

Deliberately omitted (deferred from Phase 1 per docs/decisions.md 2026-06-04):
- transaction_annotations.

Revision ID: 0001
Revises:
Create Date: 2026-06-04
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cost_centers",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("slug", sa.String, nullable=False, unique=True),
        sa.Column("is_sentinel", sa.Boolean, nullable=False, server_default=sa.text("0")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("notes", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("kind IN ('personal','business')", name="ck_cost_centers_kind"),
    )

    op.create_table(
        "categories",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("slug", sa.String, nullable=False, unique=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("is_sentinel", sa.Boolean, nullable=False, server_default=sa.text("0")),
        sa.Column("proposed_by", sa.String),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )

    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("display_name", sa.String, nullable=False, unique=True),
        sa.Column("bank", sa.String),
        sa.Column("last4", sa.String),
        sa.Column(
            "default_cost_center_id",
            sa.Integer,
            sa.ForeignKey("cost_centers.id"),
        ),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("notes", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("kind IN ('credit_card','central')", name="ck_accounts_kind"),
    )

    op.create_table(
        "source_files",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id")),
        sa.Column("filename", sa.String, nullable=False),
        sa.Column("sha256", sa.String, nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("coverage_start", sa.Date),
        sa.Column("coverage_end", sa.Date),
        sa.Column("row_count", sa.Integer),
    )

    op.create_table(
        "csv_column_mappings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("mapping_signature", sa.String, nullable=False),
        sa.Column("mapping_json", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("account_id", "mapping_signature", name="uq_csv_column_mappings"),
    )

    # Transactions: built without `flag_color_effective` here; added after as a
    # generated column via raw SQL (Alembic's batch ops don't support GENERATED).
    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "account_id", sa.Integer, sa.ForeignKey("accounts.id"), nullable=False
        ),
        sa.Column("posted_date", sa.Date, nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("currency", sa.String, nullable=False, server_default=sa.text("'USD'")),
        sa.Column("description_raw", sa.Text, nullable=False),
        sa.Column("description_normalized", sa.Text, nullable=False),
        sa.Column("merchant", sa.String),
        sa.Column("location_city", sa.String),
        sa.Column("location_state", sa.String),
        sa.Column(
            "category_id", sa.Integer, sa.ForeignKey("categories.id"), nullable=False
        ),
        sa.Column(
            "cost_center_id", sa.Integer, sa.ForeignKey("cost_centers.id"), nullable=False
        ),
        sa.Column("category_flag", sa.String, nullable=False),
        sa.Column("entity_flag", sa.String, nullable=False),
        sa.Column("categorizer_source", sa.String, nullable=False),
        sa.Column("categorizer_ref_id", sa.Integer),
        sa.Column("categorizer_explanation", sa.Text),
        sa.Column("categorizer_confidence", sa.Float),
        sa.Column("entity_source", sa.String, nullable=False),
        sa.Column("entity_ref_id", sa.Integer),
        sa.Column("entity_explanation", sa.Text),
        sa.Column("entity_confidence", sa.Float),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("source_file_id", sa.Integer, sa.ForeignKey("source_files.id")),
        sa.Column("teller_category_raw", sa.String),
        sa.Column("dedupe_key", sa.String, nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "category_flag IN ('green','yellow','red')", name="ck_transactions_category_flag"
        ),
        sa.CheckConstraint(
            "entity_flag IN ('green','yellow','red')", name="ck_transactions_entity_flag"
        ),
    )

    # Generated column for the displayed flag colour. SQLite supports GENERATED
    # columns since 3.31; SQLCipher inherits this.
    op.execute(
        """
        ALTER TABLE transactions
        ADD COLUMN flag_color_effective TEXT GENERATED ALWAYS AS (
            CASE
                WHEN category_flag = 'red' OR entity_flag = 'red' THEN 'red'
                WHEN category_flag = 'yellow' OR entity_flag = 'yellow' THEN 'yellow'
                ELSE 'green'
            END
        ) STORED
        """
    )

    op.create_index(
        "ix_transactions_flag_color_effective", "transactions", ["flag_color_effective"]
    )
    op.create_index("ix_transactions_posted_date", "transactions", ["posted_date"])
    op.create_index("ix_transactions_account_id", "transactions", ["account_id"])

    op.create_table(
        "transaction_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "transaction_id", sa.Integer, sa.ForeignKey("transactions.id"), nullable=False
        ),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("payload_json", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )

    op.create_table(
        "geography_rules",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String),
        sa.Column("match_city", sa.String),
        sa.Column("match_city_variants", sa.Text),  # JSON
        sa.Column("match_state", sa.String),
        sa.Column("match_category_id", sa.Integer, sa.ForeignKey("categories.id")),
        sa.Column(
            "cost_center_id",
            sa.Integer,
            sa.ForeignKey("cost_centers.id"),
            nullable=False,
        ),
        sa.Column("priority", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("notes", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )

    op.create_table(
        "settings",
        sa.Column("key", sa.String, primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )


def downgrade() -> None:
    op.drop_table("settings")
    op.drop_table("geography_rules")
    op.drop_table("transaction_events")
    op.drop_table("transactions")
    op.drop_table("csv_column_mappings")
    op.drop_table("source_files")
    op.drop_table("accounts")
    op.drop_table("categories")
    op.drop_table("cost_centers")
