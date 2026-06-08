"""SQLAlchemy declarative models for Phase 1A.

The shape mirrors docs/architecture.md §1, §2, §3.3.

Notable conventions:
- Money is stored as signed integer cents (see §2 sign convention).
- Sentinel rows in `cost_centers` / `categories` are real, populated values; the
  schema enforces NOT NULL on the FK columns that reference them.
- `flag_color_effective` is a generated column (computed from category_flag and
  entity_flag) so the grid query can sort/filter on it directly.
- `transaction_annotations` is intentionally absent per the architecture
  revision (docs/decisions.md, 2026-06-04): item-level review is deferred
  entirely from Phase 1.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ─── Cost centers (people + buildings + sentinels) ─────────────────────────────


class CostCenter(Base):
    __tablename__ = "cost_centers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # 'personal' | 'business'
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    is_sentinel: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )

    __table_args__ = (CheckConstraint("kind IN ('personal','business')", name="ck_cost_centers_kind"),)


# ─── Accounts (cards + central account) ────────────────────────────────────────


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # 'credit_card' | 'central'
    display_name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    bank: Mapped[Optional[str]] = mapped_column(String)
    last4: Mapped[Optional[str]] = mapped_column(String)
    default_cost_center_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("cost_centers.id")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=999)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )

    default_cost_center: Mapped[Optional[CostCenter]] = relationship()

    __table_args__ = (
        CheckConstraint("kind IN ('credit_card','central')", name="ck_accounts_kind"),
    )


# ─── Categories ────────────────────────────────────────────────────────────────


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_sentinel: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    proposed_by: Mapped[Optional[str]] = mapped_column(String)  # NULL | 'claude_api' | 'user'
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=999)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


# ─── Source files (uploaded CSVs / Excel) ─────────────────────────────────────


class SourceFile(Base):
    __tablename__ = "source_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("accounts.id"))
    filename: Mapped[str] = mapped_column(String, nullable=False)
    sha256: Mapped[str] = mapped_column(String, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    coverage_start: Mapped[Optional[date]] = mapped_column(Date)
    coverage_end: Mapped[Optional[date]] = mapped_column(Date)
    row_count: Mapped[Optional[int]] = mapped_column(Integer)


# ─── CSV column-mapping memory ─────────────────────────────────────────────────


class CsvColumnMapping(Base):
    __tablename__ = "csv_column_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer, ForeignKey("accounts.id"), nullable=False)
    mapping_signature: Mapped[str] = mapped_column(String, nullable=False)
    mapping_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )

    __table_args__ = (
        UniqueConstraint("account_id", "mapping_signature", name="uq_csv_column_mappings"),
    )


# ─── Transactions ──────────────────────────────────────────────────────────────


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer, ForeignKey("accounts.id"), nullable=False)

    posted_date: Mapped[date] = mapped_column(Date, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False, default="USD")

    description_raw: Mapped[str] = mapped_column(Text, nullable=False)
    description_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    merchant: Mapped[Optional[str]] = mapped_column(String)
    location_city: Mapped[Optional[str]] = mapped_column(String)
    location_state: Mapped[Optional[str]] = mapped_column(String)

    category_id: Mapped[int] = mapped_column(Integer, ForeignKey("categories.id"), nullable=False)
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False
    )

    category_flag: Mapped[str] = mapped_column(String, nullable=False)
    entity_flag: Mapped[str] = mapped_column(String, nullable=False)
    # `flag_color_effective` is a generated column — defined in the migration.

    categorizer_source: Mapped[str] = mapped_column(String, nullable=False)
    categorizer_ref_id: Mapped[Optional[int]] = mapped_column(Integer)
    categorizer_explanation: Mapped[Optional[str]] = mapped_column(Text)
    categorizer_confidence: Mapped[Optional[float]]

    entity_source: Mapped[str] = mapped_column(String, nullable=False)
    entity_ref_id: Mapped[Optional[int]] = mapped_column(Integer)
    entity_explanation: Mapped[Optional[str]] = mapped_column(Text)
    entity_confidence: Mapped[Optional[float]]

    source: Mapped[str] = mapped_column(String, nullable=False)
    source_file_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("source_files.id"))
    teller_category_raw: Mapped[Optional[str]] = mapped_column(String)  # Phase 3

    dedupe_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )

    __table_args__ = (
        CheckConstraint(
            "category_flag IN ('green','yellow','red')", name="ck_transactions_category_flag"
        ),
        CheckConstraint(
            "entity_flag IN ('green','yellow','red')", name="ck_transactions_entity_flag"
        ),
    )


# ─── Transaction events (audit) ────────────────────────────────────────────────


class TransactionEvent(Base):
    __tablename__ = "transaction_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("transactions.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload_json: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )


# ─── Geography rules (§3.3) ────────────────────────────────────────────────────


class GeographyRule(Base):
    __tablename__ = "geography_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(String)
    match_city: Mapped[Optional[str]] = mapped_column(String)
    match_city_variants: Mapped[Optional[str]] = mapped_column(Text)  # JSON array
    match_state: Mapped[Optional[str]] = mapped_column(String)  # 2-letter
    match_category_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("categories.id"))
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


# ─── Settings (key/value scalar store) ─────────────────────────────────────────


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


# Reserved sentinel slugs (db.py & seed.py treat these as immovable).
SENTINEL_COST_CENTER_SLUGS = {
    "unassigned-personal",
    "unassigned-business",
    "needs-review",
}
SENTINEL_CATEGORY_SLUG = "uncategorized"

# The flag colour each sentinel carries wherever it lands — at ingest or when a
# user manually picks it (docs/decisions.md 2026-06-08):
#   red    = needs a decision: no category (Uncategorized), or we don't even
#            know personal-vs-business (Needs-Review).
#   yellow = a to-do: the side is known but the specific entity isn't
#            (Unassigned-Personal = "personal, but who?"; Unassigned-Business =
#            "business, but which building?"). Inferred tags (geography / card
#            default, later slices) are yellow for the same "worth a glance" reason.
SENTINEL_FLAG_COLOR = {
    "uncategorized": "red",
    "needs-review": "red",
    "unassigned-personal": "yellow",
    "unassigned-business": "yellow",
}


def sentinel_flag_color(slug: str) -> str:
    """Flag colour for a sentinel slug; defaults to red for safety."""
    return SENTINEL_FLAG_COLOR.get(slug, "red")
