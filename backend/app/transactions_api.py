"""Transactions REST resource — powers the grid (slice 1A.4).

Endpoints:
- ``GET /api/transactions`` — filtered, paginated list of grid-ready rows
  (each row already carries the account / category / cost-center display fields
  the grid needs, so the frontend doesn't join client-side).
- ``GET /api/transactions/flag-counts`` — red / yellow / green totals for the
  flag dock.
- ``PATCH /api/transactions/{id}`` — manual override of category and/or cost
  center. This is the single backend path for every user edit (inline grid edit
  now, side panel later): it stamps the edited axis as ``manual_user`` /
  confidence 1.0 / green and writes a ``transaction_events`` audit row.
- ``POST /api/transactions/bulk`` — apply the same override to many rows at once
  (the grid's bulk-apply toolbar).

The effective flag colour is computed in Python here (max of the two sub-flags)
rather than read from the generated ``flag_color_effective`` column, so the same
logic works in unit tests against a plain SQLite schema.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, model_validator
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app import categorizer
from app.db import get_session
from app.models import (
    Account,
    Category,
    CostCenter,
    Transaction,
    TransactionEvent,
    sentinel_flag_color,
)

router = APIRouter(prefix="/api/transactions", tags=["transactions"])

_FLAG_RANK = {"green": 0, "yellow": 1, "red": 2}


def _effective(category_flag: str, entity_flag: str) -> str:
    return category_flag if _FLAG_RANK[category_flag] >= _FLAG_RANK[entity_flag] else entity_flag


# ─── Output shape ──────────────────────────────────────────────────────────────


class TransactionOut(BaseModel):
    id: int
    posted_date: date
    transaction_date: date
    amount_cents: int
    currency: str
    description_raw: str
    merchant: Optional[str] = None

    account_id: int
    account_display_name: str
    account_bank: Optional[str] = None
    account_last4: Optional[str] = None

    category_id: int
    category_name: str
    cost_center_id: int
    cost_center_name: str
    cost_center_kind: str  # 'personal' | 'business' → drives the Person/Business badge

    category_flag: str
    entity_flag: str
    flag_color_effective: str

    categorizer_source: str
    entity_source: str


class TransactionList(BaseModel):
    rows: list[TransactionOut]
    total: int
    limit: int
    offset: int


def _serialize(t: Transaction, acct: Account, cat: Category, cc: CostCenter) -> TransactionOut:
    return TransactionOut(
        id=t.id,
        posted_date=t.posted_date,
        transaction_date=t.transaction_date,
        amount_cents=t.amount_cents,
        currency=t.currency,
        description_raw=t.description_raw,
        merchant=t.merchant,
        account_id=acct.id,
        account_display_name=acct.display_name,
        account_bank=acct.bank,
        account_last4=acct.last4,
        category_id=cat.id,
        category_name=cat.name,
        cost_center_id=cc.id,
        cost_center_name=cc.name,
        cost_center_kind=cc.kind,
        category_flag=t.category_flag,
        entity_flag=t.entity_flag,
        flag_color_effective=_effective(t.category_flag, t.entity_flag),
        categorizer_source=t.categorizer_source,
        entity_source=t.entity_source,
    )


# ─── Filtering ─────────────────────────────────────────────────────────────────


def _apply_flag_filter(q, flag: str):
    """`flag` ∈ {all, review, red, yellow, green}. 'review' (default) = the
    operator's daily queue: anything not fully green."""
    cat, ent = Transaction.category_flag, Transaction.entity_flag
    not_green = or_(cat != "green", ent != "green")
    is_red = or_(cat == "red", ent == "red")
    if flag == "all":
        return q
    if flag == "red":
        return q.filter(is_red)
    if flag == "green":
        return q.filter(and_(cat == "green", ent == "green"))
    if flag == "yellow":
        return q.filter(and_(not_green, ~is_red))
    # default: review = yellow + red
    return q.filter(not_green)


@router.get("", response_model=TransactionList)
def list_transactions(
    flag: Annotated[str, Query(pattern="^(all|review|red|yellow|green)$")] = "review",
    account_id: Optional[int] = None,
    category_id: Optional[int] = None,
    cost_center_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    q: Optional[str] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
    offset: Annotated[int, Query(ge=0)] = 0,
    s: Session = Depends(get_session),
) -> TransactionList:
    base = s.query(Transaction)
    base = _apply_flag_filter(base, flag)
    if account_id is not None:
        base = base.filter(Transaction.account_id == account_id)
    if category_id is not None:
        base = base.filter(Transaction.category_id == category_id)
    if cost_center_id is not None:
        base = base.filter(Transaction.cost_center_id == cost_center_id)
    if date_from is not None:
        base = base.filter(Transaction.posted_date >= date_from)
    if date_to is not None:
        base = base.filter(Transaction.posted_date <= date_to)
    if q:
        needle = f"%{q.strip().lower()}%"
        base = base.filter(
            or_(
                Transaction.description_normalized.like(needle),
                func.lower(Transaction.merchant).like(needle),
            )
        )

    total = base.with_entities(func.count(Transaction.id)).scalar() or 0
    txns = (
        base.order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )

    # Resolve the display dimensions in bulk to avoid N+1 lookups.
    accounts = {a.id: a for a in s.query(Account).all()}
    categories = {c.id: c for c in s.query(Category).all()}
    cost_centers = {c.id: c for c in s.query(CostCenter).all()}
    rows = [
        _serialize(t, accounts[t.account_id], categories[t.category_id], cost_centers[t.cost_center_id])
        for t in txns
    ]
    return TransactionList(rows=rows, total=total, limit=limit, offset=offset)


# ─── Flag counts (dock) ────────────────────────────────────────────────────────


class FlagCounts(BaseModel):
    red: int
    yellow: int
    green: int
    total: int


@router.get("/flag-counts", response_model=FlagCounts)
def flag_counts(
    account_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    s: Session = Depends(get_session),
) -> FlagCounts:
    q = s.query(Transaction.category_flag, Transaction.entity_flag, func.count(Transaction.id))
    if account_id is not None:
        q = q.filter(Transaction.account_id == account_id)
    if date_from is not None:
        q = q.filter(Transaction.posted_date >= date_from)
    if date_to is not None:
        q = q.filter(Transaction.posted_date <= date_to)
    rows = q.group_by(Transaction.category_flag, Transaction.entity_flag).all()
    counts = {"red": 0, "yellow": 0, "green": 0}
    for cat_flag, ent_flag, n in rows:
        counts[_effective(cat_flag, ent_flag)] += n
    total = sum(counts.values())
    return FlagCounts(red=counts["red"], yellow=counts["yellow"], green=counts["green"], total=total)


# ─── Manual override (single + bulk) ───────────────────────────────────────────


class OverrideBody(BaseModel):
    category_id: Optional[int] = None
    cost_center_id: Optional[int] = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "OverrideBody":
        if self.category_id is None and self.cost_center_id is None:
            raise ValueError("Provide category_id and/or cost_center_id")
        return self


class BulkOverrideBody(OverrideBody):
    ids: list[int]

    @model_validator(mode="after")
    def _has_ids(self) -> "BulkOverrideBody":
        if not self.ids:
            raise ValueError("ids must be non-empty")
        return self


def _apply_override(
    s: Session, t: Transaction, category_id: Optional[int], cost_center_id: Optional[int]
) -> None:
    """Apply a manual override to one transaction and record an audit event.

    The user is the authority, so a manual edit to a *real* category/cost-center
    becomes manual_user / 1.0 / green (docs/architecture.md §3.4, §4.3). But the
    §3.4 exception "any sentinel is red" wins: manually choosing a sentinel
    (Uncategorized / Unassigned-Personal / Unassigned-Business / Needs-Review)
    means "still unresolved", so that axis stays red and remains in the review
    queue. The cascade is not re-run.
    """
    changes: dict[str, dict] = {}
    if category_id is not None and category_id != t.category_id:
        cat = s.get(Category, category_id)
        is_sentinel = bool(cat and cat.is_sentinel)
        changes["category"] = {"from": t.category_id, "to": category_id}
        t.category_id = category_id
        t.category_flag = sentinel_flag_color(cat.slug) if is_sentinel else "green"
        t.categorizer_source = "manual_user"
        t.categorizer_confidence = None if is_sentinel else 1.0
        t.categorizer_ref_id = None
        t.categorizer_explanation = (
            "Manually set to a sentinel (still to resolve)." if is_sentinel else "Set manually by the operator."
        )
    if cost_center_id is not None and cost_center_id != t.cost_center_id:
        cc = s.get(CostCenter, cost_center_id)
        is_sentinel = bool(cc and cc.is_sentinel)
        changes["cost_center"] = {"from": t.cost_center_id, "to": cost_center_id}
        t.cost_center_id = cost_center_id
        t.entity_flag = sentinel_flag_color(cc.slug) if is_sentinel else "green"
        t.entity_source = "manual_user"
        t.entity_confidence = None if is_sentinel else 1.0
        t.entity_ref_id = None
        t.entity_explanation = (
            "Manually set to a sentinel (still to resolve)." if is_sentinel else "Set manually by the operator."
        )
    if changes:
        s.add(
            TransactionEvent(
                transaction_id=t.id,
                kind="manual_override",
                payload_json=json.dumps(changes),
            )
        )


def _validate_targets(
    s: Session, category_id: Optional[int], cost_center_id: Optional[int]
) -> None:
    if category_id is not None and s.get(Category, category_id) is None:
        raise HTTPException(status_code=400, detail=f"Category not found: {category_id}")
    if cost_center_id is not None:
        cc = s.get(CostCenter, cost_center_id)
        if cc is None:
            raise HTTPException(status_code=400, detail=f"Cost center not found: {cost_center_id}")


@router.patch("/{txn_id}", response_model=TransactionOut)
def override_transaction(
    txn_id: int, body: OverrideBody, s: Session = Depends(get_session)
) -> TransactionOut:
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    _validate_targets(s, body.category_id, body.cost_center_id)
    _apply_override(s, t, body.category_id, body.cost_center_id)
    s.flush()
    acct = s.get(Account, t.account_id)
    cat = s.get(Category, t.category_id)
    cc = s.get(CostCenter, t.cost_center_id)
    return _serialize(t, acct, cat, cc)


class BulkResult(BaseModel):
    updated: int


@router.post("/bulk", response_model=BulkResult)
def bulk_override(body: BulkOverrideBody, s: Session = Depends(get_session)) -> BulkResult:
    _validate_targets(s, body.category_id, body.cost_center_id)
    txns = s.query(Transaction).filter(Transaction.id.in_(body.ids)).all()
    for t in txns:
        _apply_override(s, t, body.category_id, body.cost_center_id)
    s.flush()
    return BulkResult(updated=len(txns))


class RecategorizeResult(BaseModel):
    updated: int
    total: int


@router.post("/recategorize", response_model=RecategorizeResult)
def recategorize(s: Session = Depends(get_session)) -> RecategorizeResult:
    """Re-run the rules cascade over every transaction, **per axis**, skipping
    any axis a user set manually (manual edits always win, §3.5). Used by the
    Rules UI's "Re-run rules" action and after creating/editing a rule."""
    rules = categorizer.load_rules(s)
    sentinels = categorizer.load_sentinels(s)
    txns = s.query(Transaction).all()
    updated = 0
    for t in txns:
        cat_manual = t.categorizer_source == "manual_user"
        ent_manual = t.entity_source == "manual_user"
        if cat_manual and ent_manual:
            continue
        res = categorizer.categorize(
            categorizer.TxnFacts(
                merchant=t.merchant,
                description_raw=t.description_raw,
                description_normalized=t.description_normalized,
                amount_cents=t.amount_cents,
                account_id=t.account_id,
            ),
            rules,
            sentinels,
        )
        changed = False
        if not cat_manual:
            if (t.category_id, t.category_flag, t.categorizer_ref_id) != (
                res.category_id,
                res.category_flag,
                res.categorizer_ref_id,
            ):
                changed = True
            t.category_id = res.category_id
            t.category_flag = res.category_flag
            t.categorizer_source = res.categorizer_source
            t.categorizer_ref_id = res.categorizer_ref_id
            t.categorizer_confidence = res.categorizer_confidence
            t.categorizer_explanation = res.categorizer_explanation
        if not ent_manual:
            if (t.cost_center_id, t.entity_flag, t.entity_ref_id) != (
                res.cost_center_id,
                res.entity_flag,
                res.entity_ref_id,
            ):
                changed = True
            t.cost_center_id = res.cost_center_id
            t.entity_flag = res.entity_flag
            t.entity_source = res.entity_source
            t.entity_ref_id = res.entity_ref_id
            t.entity_confidence = res.entity_confidence
            t.entity_explanation = res.entity_explanation
        if changed:
            updated += 1
    s.flush()
    return RecategorizeResult(updated=updated, total=len(txns))
