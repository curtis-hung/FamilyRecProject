"""Learned deposit → building map REST resource (Phase 2, Chunk C).

Surfaces the auto-grown ``deposit payer → building`` attributions (learned when
the operator assigns a central deposit to a building in the grid) so they're
visible and editable in the Reconcile tab — matching logic must never be hidden
in code (house rules). The operator can re-point a payer to a different building
or forget it; forgetting sends that payer's deposits back to Needs-Review.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_session
from app.ingest.central import CENTRAL_SOURCE, DEPOSIT_MAP_SOURCE
from app.models import CostCenter, DepositAttributionMap, Transaction

router = APIRouter(prefix="/api/deposit-map", tags=["deposit-map"])


class DepositMapOut(BaseModel):
    id: int
    payer_key: str
    cost_center_id: int
    cost_center_name: str
    occurrence_count: int
    match_count: int  # central deposits currently attributed via this entry


class DepositMapPatch(BaseModel):
    cost_center_id: int


def _match_counts(s: Session) -> dict[int, int]:
    return dict(
        s.query(Transaction.entity_ref_id, func.count(Transaction.id))
        .filter(Transaction.entity_source == DEPOSIT_MAP_SOURCE)
        .filter(Transaction.entity_ref_id.isnot(None))
        .group_by(Transaction.entity_ref_id)
        .all()
    )


def _serialize(m: DepositAttributionMap, cc_name: str, count: int) -> DepositMapOut:
    return DepositMapOut(
        id=m.id,
        payer_key=m.payer_key,
        cost_center_id=m.cost_center_id,
        cost_center_name=cc_name,
        occurrence_count=m.occurrence_count,
        match_count=count,
    )


def _require_building(s: Session, cost_center_id: int) -> CostCenter:
    cc = s.get(CostCenter, cost_center_id)
    if cc is None:
        raise HTTPException(status_code=400, detail=f"Cost center not found: {cost_center_id}")
    if cc.is_sentinel or cc.kind != "business":
        raise HTTPException(status_code=400, detail="A deposit rule must point at a building")
    return cc


@router.get("", response_model=list[DepositMapOut])
def list_deposit_map(s: Session = Depends(get_session)) -> list[DepositMapOut]:
    counts = _match_counts(s)
    names = {c.id: c.name for c in s.query(CostCenter).all()}
    rows = s.query(DepositAttributionMap).order_by(DepositAttributionMap.payer_key).all()
    return [_serialize(m, names.get(m.cost_center_id, "?"), counts.get(m.id, 0)) for m in rows]


@router.patch("/{entry_id}", response_model=DepositMapOut)
def patch_deposit_map(
    entry_id: int, body: DepositMapPatch, s: Session = Depends(get_session)
) -> DepositMapOut:
    m = s.get(DepositAttributionMap, entry_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Deposit rule not found")
    cc = _require_building(s, body.cost_center_id)
    m.cost_center_id = body.cost_center_id
    # Move the deposits currently attributed via this entry to the new building.
    for t in (
        s.query(Transaction)
        .filter(Transaction.entity_source == DEPOSIT_MAP_SOURCE, Transaction.entity_ref_id == m.id)
        .all()
    ):
        t.cost_center_id = body.cost_center_id
        t.entity_flag = "green"
        t.entity_explanation = "Attributed from a learned deposit → building rule."
    s.flush()
    return _serialize(m, cc.name, _match_counts(s).get(m.id, 0))


class DeleteDepositMapResult(BaseModel):
    reverted: int  # deposits sent back to Needs-Review


@router.delete("/{entry_id}", response_model=DeleteDepositMapResult)
def delete_deposit_map(entry_id: int, s: Session = Depends(get_session)) -> DeleteDepositMapResult:
    m = s.get(DepositAttributionMap, entry_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Deposit rule not found")
    needs_review = s.query(CostCenter).filter_by(slug="needs-review").first()
    reverted = 0
    if needs_review is not None:
        for t in (
            s.query(Transaction)
            .filter(
                Transaction.entity_source == DEPOSIT_MAP_SOURCE,
                Transaction.entity_ref_id == m.id,
            )
            .all()
        ):
            t.cost_center_id = needs_review.id
            t.entity_flag = "red"
            t.entity_source = CENTRAL_SOURCE  # back to the unmatched central-deposit state
            t.entity_ref_id = None
            t.entity_confidence = None
            t.entity_explanation = (
                "Could not match a building in the deposit description — needs review."
            )
            reverted += 1
    s.delete(m)
    s.flush()
    return DeleteDepositMapResult(reverted=reverted)
