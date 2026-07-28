"""Lump-sum reimbursement deposit → split across buildings (Phase 2, §10 2.6 / C4).

A single deposit can reimburse several buildings at once. Splitting replaces the
one deposit with N per-building **child** reimbursement transactions — each a
normal building-tagged reimbursement — so reconciliation, dashboards, and
carry-forward (C3) see ordinary reimbursements and need no special-casing. Each
building's portion then nets that building's carry-forward running balance, which
already spans months, so one split settles across buildings *and* periods.

The original deposit is snapshotted into ``deposit_splits`` (children point back
via ``transactions.deposit_split_id``) so a split can be undone — undo deletes the
children and recreates the deposit on Needs-Review, back in the attribution queue.

``suggest_allocation`` seeds the split "oldest first": it covers buildings the
family is owed by, ordered by their oldest outstanding charge, until the deposit
is exhausted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.dashboards import _recon_start
from app.ingest.central import (
    CENTRAL_ACCOUNT_SOURCE,
    CENTRAL_SOURCE,
    get_or_create_reimbursement_category,
)
from app.models import CostCenter, DepositSplit, Transaction

# entity_source stamped on the per-building child rows of a split.
SPLIT_SOURCE = "deposit_split"


# ─── Data shapes ────────────────────────────────────────────────────────────────


@dataclass
class Allocation:
    cost_center_id: int
    amount_cents: int


@dataclass
class DepositInfo:
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str]
    amount_cents: int


@dataclass
class SuggestedAllocation:
    cost_center_id: int
    name: str
    outstanding_cents: int  # owed to the family (positive)
    suggested_cents: int  # portion of the deposit suggested for this building


@dataclass
class SplitSuggestion:
    deposit: DepositInfo
    allocations: list[SuggestedAllocation]
    unallocated_cents: int  # deposit not covered by any outstanding (operator must place)


@dataclass
class SplitInfo:
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str]
    amount_cents: int
    created_at: datetime
    allocations: list[tuple[str, int]] = field(default_factory=list)  # (building name, amount)


# ─── Helpers ────────────────────────────────────────────────────────────────────


def _buildings(s: Session) -> list[CostCenter]:
    return [
        c
        for c in s.query(CostCenter).filter_by(kind="business", is_active=True).all()
        if not c.is_sentinel
    ]


def _load_deposit(s: Session, txn_id: int) -> Transaction:
    """Fetch a splittable central deposit or raise ValueError with a clear reason."""
    t = s.get(Transaction, txn_id)
    if t is None:
        raise ValueError("Deposit not found")
    if t.source != CENTRAL_ACCOUNT_SOURCE or t.amount_cents <= 0:
        raise ValueError("Only a central-account reimbursement deposit can be split")
    if t.deposit_split_id is not None:
        raise ValueError("This row is already part of a split")
    return t


# ─── Oldest-first suggestion ────────────────────────────────────────────────────


def suggest_allocation(s: Session, txn_id: int) -> SplitSuggestion:
    """Suggest how to split ``txn_id`` across buildings: cover the buildings the
    family is owed by, oldest outstanding charge first, until the deposit runs
    out. Buildings past that point (or with no balance) aren't pre-filled."""
    deposit = _load_deposit(s, txn_id)
    recon = _recon_start(s)
    buildings = _buildings(s)
    names = {b.id: b.name for b in buildings}
    building_ids = list(names)

    owed: dict[int, int] = {}
    oldest: dict[int, Optional[date]] = {}
    if building_ids:
        signed = (
            func.sum(Transaction.amount_cents)
            if recon is None
            else func.sum(case((Transaction.posted_date >= recon, Transaction.amount_cents), else_=0))
        )
        for cc_id, total, oldest_charge in (
            s.query(
                Transaction.cost_center_id,
                signed,
                func.min(case((Transaction.amount_cents < 0, Transaction.posted_date), else_=None)),
            )
            .filter(Transaction.cost_center_id.in_(building_ids))
            .group_by(Transaction.cost_center_id)
            .all()
        ):
            due = -int(total or 0)  # signed sum < 0 means owed to the family
            if due > 0:
                owed[cc_id] = due
                oldest[cc_id] = oldest_charge

    # Oldest outstanding charge first; ties broken by larger balance.
    order = sorted(owed, key=lambda cc: (oldest.get(cc) or date.max, -owed[cc]))
    remaining = deposit.amount_cents
    allocations: list[SuggestedAllocation] = []
    for cc in order:
        if remaining <= 0:
            break
        take = min(remaining, owed[cc])
        allocations.append(SuggestedAllocation(cc, names[cc], owed[cc], take))
        remaining -= take

    return SplitSuggestion(
        deposit=DepositInfo(
            deposit.id, deposit.posted_date, deposit.description_raw, deposit.merchant,
            deposit.amount_cents,
        ),
        allocations=allocations,
        unallocated_cents=remaining,
    )


# ─── Split / undo ───────────────────────────────────────────────────────────────


def split_deposit(
    s: Session, txn_id: int, allocations: list[Allocation], *, now: Optional[datetime] = None
) -> DepositSplit:
    """Replace deposit ``txn_id`` with one reimbursement child per allocation.

    Allocations must each target a distinct active building (non-sentinel
    business cost center), be positive, and **sum to exactly the deposit's
    amount** — so no reimbursement money is created or lost. Raises ValueError on
    any violation."""
    deposit = _load_deposit(s, txn_id)

    if not allocations:
        raise ValueError("Provide at least one building allocation")
    seen: set[int] = set()
    total = 0
    valid_ids = {b.id for b in _buildings(s)}
    for a in allocations:
        if a.amount_cents <= 0:
            raise ValueError("Each allocation must be a positive amount")
        if a.cost_center_id not in valid_ids:
            raise ValueError("Each allocation must target an active building")
        if a.cost_center_id in seen:
            raise ValueError("A building appears more than once in the allocation")
        seen.add(a.cost_center_id)
        total += a.amount_cents
    if total != deposit.amount_cents:
        raise ValueError(
            f"Allocations must sum to the deposit amount ({deposit.amount_cents}); got {total}"
        )

    reimb = get_or_create_reimbursement_category(s)

    # Snapshot the original so the split can be undone, then delete it (frees its
    # dedupe_key for the first child + for a future re-import to still dedupe).
    snap = DepositSplit(
        account_id=deposit.account_id,
        posted_date=deposit.posted_date,
        transaction_date=deposit.transaction_date,
        amount_cents=deposit.amount_cents,
        currency=deposit.currency,
        description_raw=deposit.description_raw,
        description_normalized=deposit.description_normalized,
        merchant=deposit.merchant,
        notes=deposit.notes,
        dedupe_key=deposit.dedupe_key,
        created_at=now or datetime.now(),
    )
    s.add(snap)
    s.flush()
    s.delete(deposit)
    s.flush()

    for i, a in enumerate(allocations):
        s.add(
            Transaction(
                account_id=snap.account_id,
                posted_date=snap.posted_date,
                transaction_date=snap.transaction_date,
                amount_cents=a.amount_cents,
                currency=snap.currency,
                description_raw=snap.description_raw,
                description_normalized=snap.description_normalized,
                merchant=snap.merchant,
                notes=snap.notes,
                category_id=reimb.id,
                cost_center_id=a.cost_center_id,
                category_flag="green",
                entity_flag="green",
                categorizer_source=CENTRAL_SOURCE,
                categorizer_confidence=0.9,
                categorizer_explanation="Reimbursement deposit (central account).",
                entity_source=SPLIT_SOURCE,
                entity_confidence=1.0,
                entity_explanation="Portion of a lump-sum deposit split across buildings.",
                source=CENTRAL_ACCOUNT_SOURCE,
                deposit_split_id=snap.id,
                # First child keeps the original key so a re-import still dedupes;
                # the rest are salted to stay unique.
                dedupe_key=snap.dedupe_key if i == 0 else f"{snap.dedupe_key}:split:{i}",
            )
        )
    s.flush()
    return snap


def unsplit_deposit(s: Session, split_id: int) -> bool:
    """Undo a split: delete the child rows and recreate the original deposit on
    Needs-Review, so it re-enters the attribution queue. Returns False if the
    split doesn't exist."""
    snap = s.get(DepositSplit, split_id)
    if snap is None:
        return False

    for child in s.query(Transaction).filter_by(deposit_split_id=split_id).all():
        s.delete(child)
    s.flush()  # release the original dedupe_key held by the first child

    reimb = get_or_create_reimbursement_category(s)
    needs = s.query(CostCenter).filter_by(slug="needs-review").one()
    s.add(
        Transaction(
            account_id=snap.account_id,
            posted_date=snap.posted_date,
            transaction_date=snap.transaction_date,
            amount_cents=snap.amount_cents,
            currency=snap.currency,
            description_raw=snap.description_raw,
            description_normalized=snap.description_normalized,
            merchant=snap.merchant,
            notes=snap.notes,
            category_id=reimb.id,
            cost_center_id=needs.id,
            category_flag="green",
            entity_flag="red",
            categorizer_source=CENTRAL_SOURCE,
            categorizer_confidence=0.6,
            categorizer_explanation="Reimbursement deposit (central account).",
            entity_source=CENTRAL_SOURCE,
            entity_explanation="Restored from an undone split — needs review.",
            source=CENTRAL_ACCOUNT_SOURCE,
            dedupe_key=snap.dedupe_key,
        )
    )
    s.delete(snap)
    s.flush()
    return True


def list_splits(s: Session) -> list[SplitInfo]:
    """Every split (newest first) with its per-building portions — powers the
    'split deposits' list + undo."""
    names = {c.id: c.name for c in s.query(CostCenter).all()}
    children_by_split: dict[int, list[tuple[str, int]]] = {}
    for t in (
        s.query(Transaction)
        .filter(Transaction.deposit_split_id.isnot(None))
        .order_by(Transaction.id)
        .all()
    ):
        children_by_split.setdefault(t.deposit_split_id, []).append(
            (names.get(t.cost_center_id, "?"), t.amount_cents)
        )
    splits = (
        s.query(DepositSplit)
        .order_by(DepositSplit.created_at.desc(), DepositSplit.id.desc())
        .all()
    )
    return [
        SplitInfo(
            id=sp.id,
            posted_date=sp.posted_date,
            description_raw=sp.description_raw,
            merchant=sp.merchant,
            amount_cents=sp.amount_cents,
            created_at=sp.created_at,
            allocations=children_by_split.get(sp.id, []),
        )
        for sp in splits
    ]
