"""Geography rules REST resource (slice 1A.8).

The third rule kind (docs/architecture.md §3.3, §5.2.C). Unlike recurring
expectations / one-off rules (which live in `categorization_objects`), geography
rules keep their own `geography_rules` table because their match shape is
different: they attribute *all* charges in a place to a cost center, with no
vendor/amount/account grammar — just a location (city + accepted variants +
state) and an optional category condition.

State normalization is the parser's job, done once at save: `match_state` is
always stored as a canonical 2-letter code (`New York` → `NY`). City variants are
stored as a JSON array and matched case-insensitively in the categorizer.

Backs the entity-cascade layer 3 (`app/categorizer.py::_match_geography`):
rule > geography > card default > sentinel. Geography matches are always
at-most-yellow — location inference is reviewable, never silently confirmed.
"""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_session
from app.ingest.location import normalize_state
from app.models import Category, CostCenter, GeographyRule, Transaction

router = APIRouter(prefix="/api/geography-rules", tags=["geography"])


# ─── Schemas ────────────────────────────────────────────────────────────────────


class GeoRuleOut(BaseModel):
    id: int
    name: Optional[str] = None
    match_city: Optional[str] = None
    match_city_variants: list[str] = Field(default_factory=list)
    match_state: Optional[str] = None
    match_category_id: Optional[int] = None
    match_category_name: Optional[str] = None
    cost_center_id: int
    cost_center_name: Optional[str] = None
    cost_center_kind: Optional[str] = None
    priority: int
    is_active: bool
    notes: Optional[str] = None
    match_count: int = 0


class GeoRuleCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    match_city: Optional[str] = Field(default=None, max_length=120)
    match_city_variants: list[str] = Field(default_factory=list)
    match_state: Optional[str] = Field(default=None, max_length=40)
    match_category_id: Optional[int] = None
    cost_center_id: int
    priority: Optional[int] = None
    notes: Optional[str] = None
    is_active: bool = True

    @model_validator(mode="after")
    def _check(self) -> "GeoRuleCreate":
        has_city = bool((self.match_city or "").strip()) or any(
            v.strip() for v in self.match_city_variants
        )
        has_state = bool((self.match_state or "").strip())
        if not has_city and not has_state:
            raise ValueError("A location rule must set a city and/or a state")
        return self


class GeoRulePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    match_city: Optional[str] = Field(default=None, max_length=120)
    match_city_variants: Optional[list[str]] = None
    match_state: Optional[str] = Field(default=None, max_length=40)
    match_category_id: Optional[int] = None
    cost_center_id: Optional[int] = None
    priority: Optional[int] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _normalized_state_or_400(raw: Optional[str]) -> Optional[str]:
    """Empty → None. A non-empty value must be a recognizable US state (code or
    full name) — else a clear 400, because a typo'd state would silently never
    match."""
    if raw is None or not raw.strip():
        return None
    code = normalize_state(raw)
    if code is None:
        raise HTTPException(status_code=400, detail=f"Unrecognized state: {raw!r}")
    return code


def _clean_variants(variants: list[str]) -> list[str]:
    seen: list[str] = []
    for v in variants:
        t = v.strip()
        if t and t not in seen:
            seen.append(t)
    return seen


def _default_priority(has_city: bool, has_state: bool, has_category: bool) -> int:
    """More conditions = more specific = higher priority (§3.3). Location counts
    as one condition; a category condition adds another."""
    return (1 if (has_city or has_state) else 0) + (1 if has_category else 0)


def _validate_targets(
    s: Session, cost_center_id: Optional[int], category_id: Optional[int]
) -> None:
    if cost_center_id is not None:
        cc = s.get(CostCenter, cost_center_id)
        if cc is None:
            raise HTTPException(status_code=400, detail=f"Cost center not found: {cost_center_id}")
        if cc.is_sentinel:
            raise HTTPException(
                status_code=400, detail="A location rule can't target a sentinel cost center"
            )
    if category_id is not None:
        cat = s.get(Category, category_id)
        if cat is None:
            raise HTTPException(status_code=400, detail=f"Category not found: {category_id}")
        if cat.is_sentinel:
            raise HTTPException(
                status_code=400, detail="A location rule can't condition on the sentinel category"
            )


def _match_counts(s: Session) -> dict[int, int]:
    return {
        rid: n
        for rid, n in s.query(Transaction.entity_ref_id, func.count(Transaction.id))
        .filter(Transaction.entity_source == "geography_rule")
        .filter(Transaction.entity_ref_id.isnot(None))
        .group_by(Transaction.entity_ref_id)
        .all()
    }


def _serialize(s: Session, r: GeographyRule, counts: dict[int, int]) -> GeoRuleOut:
    cc = s.get(CostCenter, r.cost_center_id)
    cat = s.get(Category, r.match_category_id) if r.match_category_id is not None else None
    return GeoRuleOut(
        id=r.id,
        name=r.name,
        match_city=r.match_city,
        match_city_variants=json.loads(r.match_city_variants) if r.match_city_variants else [],
        match_state=r.match_state,
        match_category_id=r.match_category_id,
        match_category_name=cat.name if cat else None,
        cost_center_id=r.cost_center_id,
        cost_center_name=cc.name if cc else None,
        cost_center_kind=cc.kind if cc else None,
        priority=r.priority,
        is_active=r.is_active,
        notes=r.notes,
        match_count=counts.get(r.id, 0),
    )


# ─── Endpoints ────────────────────────────────────────────────────────────────


class ReorderBody(BaseModel):
    ids: list[int] = Field(min_length=1)


@router.get("", response_model=list[GeoRuleOut])
def list_geography_rules(s: Session = Depends(get_session)) -> list[GeoRuleOut]:
    counts = _match_counts(s)
    rules = s.query(GeographyRule).order_by(GeographyRule.sort_order, GeographyRule.id).all()
    return [_serialize(s, r, counts) for r in rules]


@router.put("/reorder", response_model=list[GeoRuleOut])
def reorder_geography_rules(body: ReorderBody, s: Session = Depends(get_session)) -> list[GeoRuleOut]:
    """Bulk-assign the display `sort_order` from the supplied ordered ids. Cosmetic
    only — geography precedence is still most-specific/priority, not list order."""
    rules = {r.id: r for r in s.query(GeographyRule).filter(GeographyRule.id.in_(body.ids)).all()}
    missing = [i for i in body.ids if i not in rules]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown location-rule ids: {missing}")
    position = 10
    for rid in body.ids:
        rules[rid].sort_order = position
        position += 10
    s.flush()
    counts = _match_counts(s)
    ordered = s.query(GeographyRule).order_by(GeographyRule.sort_order, GeographyRule.id).all()
    return [_serialize(s, r, counts) for r in ordered]


@router.post("", response_model=GeoRuleOut, status_code=201)
def create_geography_rule(body: GeoRuleCreate, s: Session = Depends(get_session)) -> GeoRuleOut:
    _validate_targets(s, body.cost_center_id, body.match_category_id)
    state = _normalized_state_or_400(body.match_state)
    city = (body.match_city or "").strip() or None
    variants = _clean_variants(body.match_city_variants)
    has_city = bool(city) or bool(variants)
    priority = (
        body.priority
        if body.priority is not None
        else _default_priority(has_city, bool(state), body.match_category_id is not None)
    )
    rule = GeographyRule(
        name=(body.name or "").strip() or None,
        match_city=city,
        match_city_variants=json.dumps(variants) if variants else None,
        match_state=state,
        match_category_id=body.match_category_id,
        cost_center_id=body.cost_center_id,
        priority=priority,
        notes=body.notes,
        is_active=body.is_active,
    )
    s.add(rule)
    s.flush()
    return _serialize(s, rule, {})


@router.patch("/{rule_id}", response_model=GeoRuleOut)
def patch_geography_rule(
    rule_id: int, body: GeoRulePatch, s: Session = Depends(get_session)
) -> GeoRuleOut:
    rule = s.get(GeographyRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Location rule not found")

    data = body.model_dump(exclude_unset=True)
    _validate_targets(
        s,
        data.get("cost_center_id") if "cost_center_id" in data else None,
        data.get("match_category_id") if "match_category_id" in data else None,
    )

    if "match_state" in data:
        rule.match_state = _normalized_state_or_400(data.pop("match_state"))
    if "match_city" in data:
        rule.match_city = (data.pop("match_city") or "").strip() or None
    if "match_city_variants" in data:
        variants = _clean_variants(data.pop("match_city_variants") or [])
        rule.match_city_variants = json.dumps(variants) if variants else None
    for fld, val in data.items():
        setattr(rule, fld, val)

    # After applying changes, a rule must still constrain *something*.
    has_city = bool(rule.match_city) or bool(rule.match_city_variants)
    if not has_city and not rule.match_state:
        raise HTTPException(status_code=400, detail="A location rule must set a city and/or a state")

    s.flush()
    return _serialize(s, rule, _match_counts(s))


@router.delete("/{rule_id}", status_code=204)
def delete_geography_rule(rule_id: int, s: Session = Depends(get_session)) -> Response:
    rule = s.get(GeographyRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Location rule not found")
    # Detach transactions this rule tagged so we don't leave dangling refs; they
    # keep their current cost center but lose the rule pointer (a later re-run
    # re-evaluates them).
    s.query(Transaction).filter(
        Transaction.entity_source == "geography_rule",
        Transaction.entity_ref_id == rule_id,
    ).update({"entity_ref_id": None}, synchronize_session=False)
    s.delete(rule)
    s.flush()
    return Response(status_code=204)
