"""Reconciliation run endpoints (Phase 2, §10 slices 2.3 / 2.5 / 2.8).

- ``POST /api/reconciliation/runs`` — compute + persist a run over a window.
- ``GET  /api/reconciliation/runs`` — list past runs (newest first).
- ``GET  /api/reconciliation/runs/{id}`` — a run's per-building report.
- ``GET  /api/reconciliation/runs/{id}/entities/{cost_center_id}/transactions``
  — the settling transactions behind one building's result (drill-down).
- ``DELETE /api/reconciliation/runs/{id}`` — remove a run + its results.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import reconcile
from app.db import get_session

router = APIRouter(prefix="/api/reconciliation", tags=["reconciliation"])


class RunCreate(BaseModel):
    window_start: date
    window_end: date
    lag_buffer_days: int = Field(default=0, ge=0)
    # Skip the CSV-coverage gate (the operator confirmed "run anyway").
    ignore_coverage: bool = False


class CoverageGapOut(BaseModel):
    account_id: int
    account_display_name: str
    missing: list[tuple[date, date]]  # [start, end] ranges the account hasn't imported


class CoverageCheckOut(BaseModel):
    gaps: list[CoverageGapOut]


class EntityResultOut(BaseModel):
    cost_center_id: int
    name: str
    charges_cents: int
    reimbursements_cents: int
    outstanding_cents: int
    charge_count: int
    reimbursement_count: int
    status: str


class RunSummaryOut(BaseModel):
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    entity_count: int


class RunDetailOut(BaseModel):
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    entities: list[EntityResultOut]


class DrillTxnOut(BaseModel):
    id: int
    posted_date: date
    merchant: Optional[str] = None
    description_raw: str
    amount_cents: int
    account_display_name: str
    kind: str
    source: str


def _detail_out(d: reconcile.RunDetail) -> RunDetailOut:
    return RunDetailOut(
        id=d.id,
        window_start=d.window_start,
        window_end=d.window_end,
        lag_buffer_days=d.lag_buffer_days,
        status=d.status,
        created_at=d.created_at,
        total_outstanding_cents=d.total_outstanding_cents,
        entities=[EntityResultOut(**vars(e)) for e in d.entities],
    )


def _coverage_message(gaps: list[reconcile.CoverageGap]) -> str:
    lines = [
        f"• {g.account_display_name}: missing "
        + "; ".join(f"{a.isoformat()} → {b.isoformat()}" for a, b in g.missing)
        for g in gaps
    ]
    return (
        "Some accounts don't have statements covering this window (plus the lag buffer). "
        "Import them, or run anyway:\n" + "\n".join(lines)
    )


class UnmatchedDepositOut(BaseModel):
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str] = None
    amount_cents: int
    payer_key: Optional[str] = None


@router.get("/unmatched-deposits", response_model=list[UnmatchedDepositOut])
def unmatched_deposits(s: Session = Depends(get_session)) -> list[UnmatchedDepositOut]:
    """Central deposits still waiting on a building — the Reconcile-tab queue.
    Assigning one (via the normal transaction override) attributes it and teaches
    the payer → building map, so its siblings back-fill."""
    return [UnmatchedDepositOut(**vars(d)) for d in reconcile.unmatched_deposits(s)]


@router.post("/coverage-check", response_model=CoverageCheckOut)
def coverage_check(body: RunCreate, s: Session = Depends(get_session)) -> CoverageCheckOut:
    """Which active accounts lack imported statements covering the window + lag —
    the frontend calls this before running so it can show the gaps and offer
    "Run anyway". Empty ``gaps`` = fully covered (§10 slice 2.4)."""
    gaps = reconcile.coverage_gaps(s, body.window_start, body.window_end, body.lag_buffer_days)
    return CoverageCheckOut(
        gaps=[
            CoverageGapOut(
                account_id=g.account_id,
                account_display_name=g.account_display_name,
                missing=g.missing,
            )
            for g in gaps
        ]
    )


@router.post("/runs", response_model=RunDetailOut, status_code=201)
def create_run(body: RunCreate, s: Session = Depends(get_session)) -> RunDetailOut:
    if body.window_end < body.window_start:
        raise HTTPException(status_code=422, detail="window_end is before window_start")
    # Coverage gate (§10 slice 2.4): block unless the operator opted to run anyway.
    if not body.ignore_coverage:
        gaps = reconcile.coverage_gaps(
            s, body.window_start, body.window_end, body.lag_buffer_days
        )
        if gaps:
            raise HTTPException(status_code=409, detail=_coverage_message(gaps))
    try:
        run = reconcile.compute_and_persist_run(
            s, body.window_start, body.window_end, lag_buffer_days=body.lag_buffer_days
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    detail = reconcile.load_run_detail(s, run.id)
    assert detail is not None
    return _detail_out(detail)


@router.get("/runs", response_model=list[RunSummaryOut])
def list_runs(s: Session = Depends(get_session)) -> list[RunSummaryOut]:
    return [RunSummaryOut(**vars(r)) for r in reconcile.list_runs(s)]


@router.get("/runs/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, s: Session = Depends(get_session)) -> RunDetailOut:
    detail = reconcile.load_run_detail(s, run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Reconciliation run not found")
    return _detail_out(detail)


@router.get(
    "/runs/{run_id}/entities/{cost_center_id}/transactions",
    response_model=list[DrillTxnOut],
)
def run_entity_transactions(
    run_id: int, cost_center_id: int, s: Session = Depends(get_session)
) -> list[DrillTxnOut]:
    txns = reconcile.entity_transactions(s, run_id, cost_center_id)
    if txns is None:
        raise HTTPException(status_code=404, detail="Reconciliation run not found")
    return [DrillTxnOut(**vars(t)) for t in txns]


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: int, s: Session = Depends(get_session)) -> Response:
    if not reconcile.delete_run(s, run_id):
        raise HTTPException(status_code=404, detail="Reconciliation run not found")
    return Response(status_code=204)
