"""Learned vendor map REST resource (slice 1A.7 follow-up).

Surfaces the auto-grown `merchant → category` associations in the Rules UI as a
second, separate kind of "rule": inferred-and-confirmed, distinct from the
user-authored `categorization_objects`. The operator can re-point a merchant to
a different category or forget it entirely; either way the change is re-applied
to that merchant's existing (non-manual) transactions immediately.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.categorizer import flag_for_confidence, learned_confidence
from app.db import get_session
from app.models import Category, LearnedVendorMap, Transaction
from app.transactions_api import _propagate_learning

router = APIRouter(prefix="/api/learned-map", tags=["learned-map"])


class LearnedMapOut(BaseModel):
    id: int
    merchant_normalized: str
    category_id: int
    category_name: str
    occurrence_count: int
    confidence: float
    flag: str  # green / yellow from confidence
    match_count: int  # transactions currently tagged via this entry


class LearnedMapPatch(BaseModel):
    category_id: int


def _tag_counts(s: Session) -> dict[int, int]:
    return dict(
        s.query(Transaction.categorizer_ref_id, func.count(Transaction.id))
        .filter(Transaction.categorizer_source == "learned_vendor_map")
        .filter(Transaction.categorizer_ref_id.isnot(None))
        .group_by(Transaction.categorizer_ref_id)
        .all()
    )


def _serialize(m: LearnedVendorMap, cat_name: str, count: int) -> LearnedMapOut:
    conf = learned_confidence(m.occurrence_count)
    return LearnedMapOut(
        id=m.id,
        merchant_normalized=m.merchant_normalized,
        category_id=m.category_id,
        category_name=cat_name,
        occurrence_count=m.occurrence_count,
        confidence=conf,
        flag=flag_for_confidence(conf),
        match_count=count,
    )


class ReorderBody(BaseModel):
    ids: list[int] = Field(min_length=1)


@router.get("", response_model=list[LearnedMapOut])
def list_learned(s: Session = Depends(get_session)) -> list[LearnedMapOut]:
    counts = _tag_counts(s)
    cats = {c.id: c.name for c in s.query(Category).all()}
    rows = (
        s.query(LearnedVendorMap)
        .order_by(LearnedVendorMap.sort_order, LearnedVendorMap.id)
        .all()
    )
    return [_serialize(m, cats.get(m.category_id, "?"), counts.get(m.id, 0)) for m in rows]


@router.put("/reorder", response_model=list[LearnedMapOut])
def reorder_learned(body: ReorderBody, s: Session = Depends(get_session)) -> list[LearnedMapOut]:
    """Bulk-assign the display `sort_order` from the supplied ordered ids. Cosmetic
    only — learned entries match by exact merchant, so order never affects tagging."""
    entries = {
        m.id: m for m in s.query(LearnedVendorMap).filter(LearnedVendorMap.id.in_(body.ids)).all()
    }
    missing = [i for i in body.ids if i not in entries]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown learned ids: {missing}")
    position = 10
    for eid in body.ids:
        entries[eid].sort_order = position
        position += 10
    s.flush()
    return list_learned(s)


@router.patch("/{entry_id}", response_model=LearnedMapOut)
def patch_learned(
    entry_id: int, body: LearnedMapPatch, s: Session = Depends(get_session)
) -> LearnedMapOut:
    m = s.get(LearnedVendorMap, entry_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Learned entry not found")
    cat = s.get(Category, body.category_id)
    if cat is None:
        raise HTTPException(status_code=400, detail=f"Category not found: {body.category_id}")
    if cat.is_sentinel:
        raise HTTPException(status_code=400, detail="A learned entry can't point at the sentinel category")
    m.category_id = body.category_id
    s.flush()
    _propagate_learning(s, {m.merchant_normalized})
    counts = _tag_counts(s)
    return _serialize(m, cat.name, counts.get(m.id, 0))


class DeleteLearnedResult(BaseModel):
    recategorized: int


@router.delete("/{entry_id}", response_model=DeleteLearnedResult)
def delete_learned(entry_id: int, s: Session = Depends(get_session)) -> DeleteLearnedResult:
    m = s.get(LearnedVendorMap, entry_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Learned entry not found")
    key = m.merchant_normalized
    s.delete(m)
    s.flush()
    # Same-merchant rows fall back to rules / sentinel now that the entry is gone.
    changed = _propagate_learning(s, {key})
    return DeleteLearnedResult(recategorized=len(changed))
