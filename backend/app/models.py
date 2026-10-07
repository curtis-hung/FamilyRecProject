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
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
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
    # Per-building red-flag threshold (Chunk C, §10 2.9): the running tally is "out
    # of expected range" when the building is owed more than this magnitude (cents)
    # or is overpaid. NULL = no threshold set (opt-in per building). Only business
    # cost centers use it. Added by migration 0015.
    tally_threshold_cents: Mapped[Optional[int]] = mapped_column(Integer)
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
        # At most one central (reimbursement) account — §1.2. Partial unique index;
        # created for existing DBs by migration 0010, and here for fresh schemas.
        Index("uq_one_central_account", "kind", unique=True, sqlite_where=text("kind = 'central'")),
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
    # Left out of every total — person spend, building balances, reconciliation
    # runs (migration 0019). For money that only moves between the family's own
    # accounts: card payments, transfers, interest. Editable in Settings → Categories.
    exclude_from_totals: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


def excluded_category_ids(s) -> list[int]:
    """Ids of categories left out of totals (dashboards, reconciliation)."""
    return [cid for (cid,) in s.query(Category.id).filter(Category.exclude_from_totals.is_(True))]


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
    # The file as CSV text + the mapping it was read with (migration 0018), so the
    # mapping can be fixed after import (ingest/remap.py). NULL on older imports.
    content_text: Mapped[Optional[str]] = mapped_column(Text)
    mapping_json: Mapped[Optional[str]] = mapped_column(Text)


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
    # Indexed (migration 0012): filtered constantly by the dashboards, reconcile,
    # and flag-dock surfaces.
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False, index=True
    )

    category_flag: Mapped[str] = mapped_column(String, nullable=False)
    entity_flag: Mapped[str] = mapped_column(String, nullable=False)
    # Displayed flag colour = the more severe of the two sub-flags. A STORED
    # generated + indexed column (created by migration 0001). Declared here with
    # `Computed` so the model-built test schema has it too, letting queries filter
    # and group on this one indexed column instead of recomputing from the two raw
    # flags. Read-only: the DB computes it, so it's excluded from INSERT/UPDATE.
    flag_color_effective: Mapped[str] = mapped_column(
        String,
        Computed(
            "CASE "
            "WHEN category_flag = 'red' OR entity_flag = 'red' THEN 'red' "
            "WHEN category_flag = 'yellow' OR entity_flag = 'yellow' THEN 'yellow' "
            "ELSE 'green' END",
            persisted=True,
        ),
    )

    categorizer_source: Mapped[str] = mapped_column(String, nullable=False)
    # Indexed (migration 0012): the flag dock's overdue check filters on the two
    # rule-ref columns to find a recurring rule's past matches.
    categorizer_ref_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    categorizer_explanation: Mapped[Optional[str]] = mapped_column(Text)
    categorizer_confidence: Mapped[Optional[float]]

    entity_source: Mapped[str] = mapped_column(String, nullable=False)
    entity_ref_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    entity_explanation: Mapped[Optional[str]] = mapped_column(Text)
    entity_confidence: Mapped[Optional[float]]

    source: Mapped[str] = mapped_column(String, nullable=False)
    # Indexed (migration 0012): "delete an import" and import-history counts
    # filter/group by this.
    source_file_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("source_files.id"), index=True
    )
    teller_category_raw: Mapped[Optional[str]] = mapped_column(String)  # Phase 3

    # Free-text notes the operator types in the grid (migration 0013). Not a
    # categorization axis — editing it never re-runs the cascade or learns.
    notes: Mapped[Optional[str]] = mapped_column(Text)

    # Set on the per-building child rows a lump-sum deposit was split into
    # (§10 2.6, migration 0017); NULL for everything else. Points at the snapshot
    # of the original deposit so the split can be undone.
    deposit_split_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("deposit_splits.id"), index=True
    )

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
    # Indexed (migration 0012): read per-transaction by the "Why?" panel and
    # cascade-deleted with a transaction / import / account.
    transaction_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("transactions.id"), nullable=False, index=True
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
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # display only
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


# ─── Categorization objects (rules + recurring expectations) ───────────────────


class CategorizationObject(Base):
    """Unified user-authored rule (docs/architecture.md §5.2).

    Slice 1A.5 implements two kinds via the `kind` discriminator:
    `recurring_expectation` and `one_off_rule`. They share a match grammar
    (vendor pattern + optional amount range + optional account constraint) and
    both set a category and cost center. Geography rules (the third kind) keep
    their own `geography_rules` table and arrive in slice 1A.7.

    Amount range is stored as a **positive magnitude** in cents and matched
    against `abs(transaction.amount_cents)` — the operator thinks in dollars
    ("between $50 and $300"), not signed cents.
    """

    __tablename__ = "categorization_objects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # 'recurring_expectation' | 'one_off_rule'
    name: Mapped[str] = mapped_column(String, nullable=False)

    # Both axes are optional, but a rule must set at least one (enforced in the
    # API): e.g. "tag Utilities but leave the cost center to me". An unset axis
    # falls through to the next cascade layer / sentinel.
    category_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("categories.id"))
    cost_center_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("cost_centers.id"))

    # Match grammar (shared).
    vendor_mode: Mapped[str] = mapped_column(String, nullable=False)  # 'substring'|'regex'|'exact'
    vendor_pattern: Mapped[str] = mapped_column(String, nullable=False)
    amount_min_cents: Mapped[Optional[int]] = mapped_column(Integer)  # magnitude
    amount_max_cents: Mapped[Optional[int]] = mapped_column(Integer)  # magnitude
    account_ids: Mapped[Optional[str]] = mapped_column(Text)  # JSON list; NULL = any account

    # Recurring-only fields (NULL for one-off rules).
    frequency: Mapped[Optional[str]] = mapped_column(String)  # 'monthly'|'quarterly'|'annual'|'custom'
    expected_day: Mapped[Optional[int]] = mapped_column(Integer)
    tolerance_days: Mapped[Optional[int]] = mapped_column(Integer)
    expected_card_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("accounts.id"))
    typical_amount_min_cents: Mapped[Optional[int]] = mapped_column(Integer)
    typical_amount_max_cents: Mapped[Optional[int]] = mapped_column(Integer)

    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # display only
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

    __table_args__ = (
        CheckConstraint(
            "kind IN ('recurring_expectation','one_off_rule')", name="ck_catobj_kind"
        ),
        CheckConstraint(
            "vendor_mode IN ('substring','regex','exact')", name="ck_catobj_vendor_mode"
        ),
    )


# ─── Learned vendor map (auto-grown merchant → category) ───────────────────────


class LearnedVendorMap(Base):
    """Auto-grown `merchant → category` lookup (docs/architecture.md §3.1 layer 3).

    Written silently whenever the operator confirms/corrects a transaction's
    *category* (the entity axis is not learned this way — who/which-building is
    not merchant-deterministic). Applied in the category cascade after explicit
    rules: a match is green once it's been confirmed enough times, else yellow
    ("learned, worth a glance"). Confidence is derived from `occurrence_count`.

    Keyed on `merchant_normalized` only for slice 1A.7 (the optional per-account
    scoping in §3.1 is deferred).
    """

    __tablename__ = "learned_vendor_map"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    merchant_normalized: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    category_id: Mapped[int] = mapped_column(Integer, ForeignKey("categories.id"), nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # display only
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


# ─── Learned deposit → building attribution (Phase 2, Chunk C) ─────────────────


class DepositAttributionMap(Base):
    """Learned ``deposit payer → building`` attribution for the central account.

    Beyond the literal building-name-in-description match
    (``ingest/central.match_building``), this remembers the operator's explicit
    assignments: when they attribute a central deposit to a building in the grid,
    the payer's normalized key is stored here, so future deposits from the same
    payer auto-attribute — even when the statement carries the *management
    company's* name (or a check number), not the building's. Editable in the
    Reconcile tab. An uncertain deposit still falls to ``Needs-Review`` rather
    than guessing (the map only holds payers the operator has confirmed)."""

    __tablename__ = "deposit_attribution_map"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payer_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False
    )
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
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


# ─── Secrets (API keys; encrypted at rest by SQLCipher) ────────────────────────


class Secret(Base):
    """API keys and other secrets, stored inside the SQLCipher-encrypted DB
    (slice 1A.9). Separate table from `settings` so the seed.db export (§8.4) can
    treat secrets explicitly. The value is the raw secret; it is protected only
    by the DB encryption + the passphrase held in process memory."""

    __tablename__ = "secrets"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


# ─── Flag-dock snoozes (slice 1A.10) ───────────────────────────────────────────


class DockSnooze(Base):
    """A snoozed flag-dock entry, hidden until `snoozed_until`. Keyed by a stable
    entry key (e.g. `recurring:<rule_id>`)."""

    __tablename__ = "dock_snoozes"

    entry_key: Mapped[str] = mapped_column(String, primary_key=True)
    snoozed_until: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )


# ─── Reconciliation runs (Phase 2, §10 slices 2.3 / 2.5) ───────────────────────


class ReconciliationRun(Base):
    """One reconciliation over a date window (docs/architecture.md §10 2.3).

    A run sums each building's charges and reimbursements within
    ``[window_start, window_end]`` and persists the per-entity results. Computed
    synchronously on create (status ``'completed'``); the ``lag_buffer_days`` and
    a draft/blocked lifecycle become meaningful with coverage gating (chunk C).
    """

    __tablename__ = "reconciliation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)
    lag_buffer_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String, nullable=False, default="completed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class ReconciliationEntityResult(Base):
    """Per-building result for a run (docs/architecture.md §10 2.5 + 2.7).

    ``charges_cents`` / ``reimbursements_cents`` are positive magnitudes.
    ``outstanding_cents = charges - reimbursements`` is the **period delta** for
    this window alone (positive = the window added to what's owed).

    Carry-forward (slice 2.7): ``opening_cents`` is the balance rolled in from the
    previous run, ``writeoff_cents`` is what the operator explicitly forgave this
    run, and

        closing_cents = opening_cents + outstanding_cents - writeoff_cents

    is the **running balance** that rolls forward to the next run (positive = still
    owed to the family, negative = overpaid, zero = settled). ``status`` reflects
    ``closing_cents``."""

    __tablename__ = "reconciliation_entity_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reconciliation_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("reconciliation_runs.id"), nullable=False
    )
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False
    )
    opening_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    charges_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reimbursements_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outstanding_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    writeoff_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    closing_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    charge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reimbursement_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String, nullable=False, default="settled")

    __table_args__ = (
        UniqueConstraint("reconciliation_run_id", "cost_center_id", name="uq_recon_entity"),
    )


class ReconciliationWriteoff(Base):
    """An explicit operator decision to forgive part of a building's outstanding
    balance in a given run (docs/architecture.md §10 2.7).

    A write-off reduces that run's ``closing_cents`` so the amount stops rolling
    forward. It lives in its own table (not recomputed with the results) so it
    survives re-runs; deleting the run removes its write-offs. ``amount_cents`` is
    positive (money owed to the family that we're no longer expecting)."""

    __tablename__ = "reconciliation_writeoffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reconciliation_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("reconciliation_runs.id"), nullable=False, index=True
    )
    cost_center_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cost_centers.id"), nullable=False
    )
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )


class DepositSplit(Base):
    """Snapshot of a lump-sum reimbursement deposit that was split across several
    buildings (docs/architecture.md §10 2.6).

    Splitting replaces the one deposit with N per-building child reimbursement
    transactions (each pointing back via ``transactions.deposit_split_id``), so
    reconciliation / dashboards / carry-forward see ordinary per-building
    reimbursements and need no special-casing. This row preserves the original so
    the split can be undone — undo deletes the children and recreates the deposit."""

    __tablename__ = "deposit_splits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer, ForeignKey("accounts.id"), nullable=False)
    posted_date: Mapped[date] = mapped_column(Date, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False, default="USD")
    description_raw: Mapped[str] = mapped_column(Text, nullable=False)
    description_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    merchant: Mapped[Optional[str]] = mapped_column(String)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )


# Secret keys + the model setting key (slice 1A.9).
SECRET_ANTHROPIC_API_KEY = "anthropic_api_key"
SETTING_CLAUDE_MODEL = "claude_model"
SETTING_CLAUDE_AUTO_CLASSIFY = "claude_auto_classify"
DEFAULT_CLAUDE_MODEL = "claude-sonnet-4-6"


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
