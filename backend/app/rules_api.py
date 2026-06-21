"""Rules REST resource — recurring expectations + one-off rules (slice 1A.5).

Backs the Rules UI flat view (§5.1) and the kind-specific create/edit forms
(§5.2.A / §5.2.B). Both kinds live in `categorization_objects`; geography rules
(the third kind) come in slice 1A.7.

Amounts are signed-cents everywhere else, but a rule's amount *range* is a
positive magnitude (the operator means "between $50 and $300"); the categorizer
matches it against `abs(amount_cents)`.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import categorizer
from app.db import get_session
from app.models import Account, CategorizationObject, Category, CostCenter, Transaction

router = APIRouter(prefix="/api/rules", tags=["rules"])

_KINDS = ("recurring_expectation", "one_off_rule")
_MODES = ("substring", "regex", "exact")


# ─── Schemas ────────────────────────────────────────────────────────────────────


class RuleOut(BaseModel):
    id: int
    kind: str
    name: str
    category_id: Optional[int] = None
    category_name: Optional[str] = None
    cost_center_id: Optional[int] = None
    cost_center_name: Optional[str] = None
    cost_center_kind: Optional[str] = None
    vendor_mode: str
    vendor_pattern: str
    amount_min_cents: Optional[int] = None
    amount_max_cents: Optional[int] = None
    account_ids: list[int] = Field(default_factory=list)
    frequency: Optional[str] = None
    expected_day: Optional[int] = None
    tolerance_days: Optional[int] = None
    expected_card_id: Optional[int] = None
    typical_amount_min_cents: Optional[int] = None
    typical_amount_max_cents: Optional[int] = None
    priority: int
    is_active: bool
    notes: Optional[str] = None
    match_count: int = 0


class RuleCreate(BaseModel):
    kind: str = Field(pattern="^(recurring_expectation|one_off_rule)$")
    name: str = Field(min_length=1, max_length=120)
    category_id: Optional[int] = None
    cost_center_id: Optional[int] = None
    vendor_mode: str = Field(pattern="^(substring|regex|exact)$")
    vendor_pattern: str = Field(min_length=1, max_length=200)
    amount_min_cents: Optional[int] = Field(default=None, ge=0)
    amount_max_cents: Optional[int] = Field(default=None, ge=0)
    account_ids: list[int] = Field(default_factory=list)
    frequency: Optional[str] = None
    expected_day: Optional[int] = Field(default=None, ge=1, le=31)
    tolerance_days: Optional[int] = Field(default=None, ge=0, le=60)
    expected_card_id: Optional[int] = None
    typical_amount_min_cents: Optional[int] = Field(default=None, ge=0)
    typical_amount_max_cents: Optional[int] = Field(default=None, ge=0)
    priority: int = 0
    notes: Optional[str] = None
    is_active: bool = True

    @model_validator(mode="after")
    def _check(self) -> "RuleCreate":
        if self.category_id is None and self.cost_center_id is None:
            raise ValueError("A rule must set a category and/or a cost center")
        if (
            self.amount_min_cents is not None
            and self.amount_max_cents is not None
            and self.amount_min_cents > self.amount_max_cents
        ):
            raise ValueError("amount_min_cents must be ≤ amount_max_cents")
        if self.vendor_mode == "regex":
            try:
                re.compile(self.vendor_pattern)
            except re.error as e:
                raise ValueError(f"Invalid regex: {e}") from e
        return self


class RulePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    category_id: Optional[int] = None
    cost_center_id: Optional[int] = None
    vendor_mode: Optional[str] = Field(default=None, pattern="^(substring|regex|exact)$")
    vendor_pattern: Optional[str] = Field(default=None, min_length=1, max_length=200)
    amount_min_cents: Optional[int] = Field(default=None, ge=0)
    amount_max_cents: Optional[int] = Field(default=None, ge=0)
    account_ids: Optional[list[int]] = None
    frequency: Optional[str] = None
    expected_day: Optional[int] = Field(default=None, ge=1, le=31)
    tolerance_days: Optional[int] = Field(default=None, ge=0, le=60)
    expected_card_id: Optional[int] = None
    typical_amount_min_cents: Optional[int] = Field(default=None, ge=0)
    typical_amount_max_cents: Optional[int] = Field(default=None, ge=0)
    priority: Optional[int] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _validate_targets(
    s: Session, category_id: Optional[int], cost_center_id: Optional[int]
) -> None:
    if category_id is not None:
        cat = s.get(Category, category_id)
        if cat is None:
            raise HTTPException(status_code=400, detail=f"Category not found: {category_id}")
        if cat.is_sentinel:
            raise HTTPException(status_code=400, detail="A rule can't target the sentinel category")
    if cost_center_id is not None:
        cc = s.get(CostCenter, cost_center_id)
        if cc is None:
            raise HTTPException(status_code=400, detail=f"Cost center not found: {cost_center_id}")
        if cc.is_sentinel:
            raise HTTPException(status_code=400, detail="A rule can't target a sentinel cost center")


def _serialize(s: Session, r: CategorizationObject, counts: dict[int, int]) -> RuleOut:
    cat = s.get(Category, r.category_id) if r.category_id is not None else None
    cc = s.get(CostCenter, r.cost_center_id) if r.cost_center_id is not None else None
    return RuleOut(
        id=r.id,
        kind=r.kind,
        name=r.name,
        category_id=r.category_id,
        category_name=cat.name if cat else None,
        cost_center_id=r.cost_center_id,
        cost_center_name=cc.name if cc else None,
        cost_center_kind=cc.kind if cc else None,
        vendor_mode=r.vendor_mode,
        vendor_pattern=r.vendor_pattern,
        amount_min_cents=r.amount_min_cents,
        amount_max_cents=r.amount_max_cents,
        account_ids=json.loads(r.account_ids) if r.account_ids else [],
        frequency=r.frequency,
        expected_day=r.expected_day,
        tolerance_days=r.tolerance_days,
        expected_card_id=r.expected_card_id,
        typical_amount_min_cents=r.typical_amount_min_cents,
        typical_amount_max_cents=r.typical_amount_max_cents,
        priority=r.priority,
        is_active=r.is_active,
        notes=r.notes,
        match_count=counts.get(r.id, 0),
    )


def _match_counts(s: Session) -> dict[int, int]:
    """How many transactions each rule currently tags (either axis)."""
    counts: dict[int, int] = {}
    for ref_col in (Transaction.categorizer_ref_id, Transaction.entity_ref_id):
        for rid, n in (
            s.query(ref_col, func.count(Transaction.id))
            .filter(ref_col.isnot(None))
            .group_by(ref_col)
            .all()
        ):
            counts[rid] = counts.get(rid, 0) + n
    return counts


def _validate_accounts(s: Session, account_ids: list[int]) -> None:
    for aid in account_ids:
        if s.get(Account, aid) is None:
            raise HTTPException(status_code=400, detail=f"Account not found: {aid}")


# ─── Endpoints ────────────────────────────────────────────────────────────────


class ReorderBody(BaseModel):
    ids: list[int] = Field(min_length=1)


@router.get("", response_model=list[RuleOut])
def list_rules(kind: Optional[str] = None, s: Session = Depends(get_session)) -> list[RuleOut]:
    q = s.query(CategorizationObject)
    if kind:
        q = q.filter(CategorizationObject.kind == kind)
    counts = _match_counts(s)
    rules = q.order_by(CategorizationObject.sort_order, CategorizationObject.id).all()
    return [_serialize(s, r, counts) for r in rules]


@router.put("/reorder", response_model=list[RuleOut])
def reorder_rules(body: ReorderBody, s: Session = Depends(get_session)) -> list[RuleOut]:
    """Bulk-assign the display `sort_order` from the supplied ordered ids. Cosmetic
    only — rule precedence is still decided by specificity/priority, not list order."""
    rules = {
        r.id: r for r in s.query(CategorizationObject).filter(CategorizationObject.id.in_(body.ids)).all()
    }
    missing = [i for i in body.ids if i not in rules]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown rule ids: {missing}")
    position = 10
    for rid in body.ids:
        rules[rid].sort_order = position
        position += 10
    s.flush()
    counts = _match_counts(s)
    ordered = (
        s.query(CategorizationObject).order_by(CategorizationObject.sort_order, CategorizationObject.id).all()
    )
    return [_serialize(s, r, counts) for r in ordered]


# ─── Rule preview ("test against the last 50 transactions", §5.2) ──────────────


class RulePreviewBody(BaseModel):
    vendor_mode: str = Field(pattern="^(substring|regex|exact)$")
    vendor_pattern: str = ""
    amount_min_cents: Optional[int] = Field(default=None, ge=0)
    amount_max_cents: Optional[int] = Field(default=None, ge=0)
    account_ids: list[int] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=200)


class RulePreviewSample(BaseModel):
    id: int
    merchant: Optional[str] = None
    posted_date: date
    amount_cents: int


class RulePreviewResult(BaseModel):
    checked: int
    matched: int
    samples: list[RulePreviewSample] = Field(default_factory=list)
    error: Optional[str] = None


@router.post("/preview", response_model=RulePreviewResult)
def preview_rule(body: RulePreviewBody, s: Session = Depends(get_session)) -> RulePreviewResult:
    """Dry-run a rule's match grammar against the most recent transactions, so the
    operator sees how many it would catch before saving. Matches nothing if the
    pattern is empty or (in regex mode) doesn't compile."""
    if not body.vendor_pattern.strip():
        return RulePreviewResult(checked=0, matched=0, error="Enter a vendor pattern to test.")
    if body.vendor_mode == "regex":
        try:
            re.compile(body.vendor_pattern)
        except re.error as e:
            return RulePreviewResult(checked=0, matched=0, error=f"Invalid regex: {e}")

    transient = CategorizationObject(
        kind="one_off_rule",
        name="preview",
        vendor_mode=body.vendor_mode,
        vendor_pattern=body.vendor_pattern,
        amount_min_cents=body.amount_min_cents,
        amount_max_cents=body.amount_max_cents,
        account_ids=json.dumps(body.account_ids) if body.account_ids else None,
    )
    recent = (
        s.query(Transaction)
        .order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        .limit(body.limit)
        .all()
    )
    matched = [
        t
        for t in recent
        if categorizer.matches(
            transient,
            categorizer.TxnFacts(
                merchant=t.merchant,
                description_raw=t.description_raw,
                description_normalized=t.description_normalized,
                amount_cents=t.amount_cents,
                account_id=t.account_id,
            ),
        )
    ]
    return RulePreviewResult(
        checked=len(recent),
        matched=len(matched),
        samples=[
            RulePreviewSample(
                id=t.id, merchant=t.merchant, posted_date=t.posted_date, amount_cents=t.amount_cents
            )
            for t in matched[:8]
        ],
    )


@router.post("", response_model=RuleOut, status_code=201)
def create_rule(body: RuleCreate, s: Session = Depends(get_session)) -> RuleOut:
    _validate_targets(s, body.category_id, body.cost_center_id)
    _validate_accounts(s, body.account_ids)
    if body.expected_card_id is not None and s.get(Account, body.expected_card_id) is None:
        raise HTTPException(status_code=400, detail="Expected card not found")
    rule = CategorizationObject(
        kind=body.kind,
        name=body.name,
        category_id=body.category_id,
        cost_center_id=body.cost_center_id,
        vendor_mode=body.vendor_mode,
        vendor_pattern=body.vendor_pattern,
        amount_min_cents=body.amount_min_cents,
        amount_max_cents=body.amount_max_cents,
        account_ids=json.dumps(body.account_ids) if body.account_ids else None,
        frequency=body.frequency,
        expected_day=body.expected_day,
        tolerance_days=body.tolerance_days,
        expected_card_id=body.expected_card_id,
        typical_amount_min_cents=body.typical_amount_min_cents,
        typical_amount_max_cents=body.typical_amount_max_cents,
        priority=body.priority,
        notes=body.notes,
        is_active=body.is_active,
    )
    s.add(rule)
    s.flush()
    return _serialize(s, rule, {})


@router.patch("/{rule_id}", response_model=RuleOut)
def patch_rule(rule_id: int, body: RulePatch, s: Session = Depends(get_session)) -> RuleOut:
    rule = s.get(CategorizationObject, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")

    # Proper PATCH: only fields the client actually sent are touched, and an
    # explicit null clears that field (e.g. removing a rule's cost center).
    data = body.model_dump(exclude_unset=True)

    new_cat = data.get("category_id", rule.category_id)
    new_cc = data.get("cost_center_id", rule.cost_center_id)
    if new_cat is None and new_cc is None:
        raise HTTPException(status_code=400, detail="A rule must set a category and/or a cost center")
    _validate_targets(
        s,
        data.get("category_id") if "category_id" in data else None,
        data.get("cost_center_id") if "cost_center_id" in data else None,
    )

    if "account_ids" in data:
        ids = data.pop("account_ids") or []
        _validate_accounts(s, ids)
        rule.account_ids = json.dumps(ids) if ids else None

    mode = data.get("vendor_mode", rule.vendor_mode)
    pattern = data.get("vendor_pattern", rule.vendor_pattern)
    if mode == "regex":
        try:
            re.compile(pattern)
        except re.error as e:
            raise HTTPException(status_code=422, detail=f"Invalid regex: {e}") from e

    for fld, val in data.items():
        setattr(rule, fld, val)
    s.flush()
    return _serialize(s, rule, _match_counts(s))


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: int, s: Session = Depends(get_session)) -> Response:
    rule = s.get(CategorizationObject, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    # Detach any transactions this rule tagged so we don't leave dangling refs;
    # they keep their current category/cost-center but lose the rule pointer.
    s.query(Transaction).filter(Transaction.categorizer_ref_id == rule_id).update(
        {"categorizer_ref_id": None}, synchronize_session=False
    )
    s.query(Transaction).filter(Transaction.entity_ref_id == rule_id).update(
        {"entity_ref_id": None}, synchronize_session=False
    )
    s.delete(rule)
    s.flush()
    return Response(status_code=204)
