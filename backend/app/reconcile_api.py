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

from app import deposit_split, reconcile
from app.db import get_session

router = APIRouter(prefix="/api/reconciliation", tags=["reconciliation"])


class RunCreate(BaseModel):
    window_start: date
    window_end: date
    lag_buffer_days: int = Field(default=0, ge=0)
    # Skip the CSV-coverage gate (the operator confirmed "run anyway").
    ignore_coverage: bool = False
    # Skip the skipped/overlapping-period check (the operator confirmed "run anyway").
    ignore_period_check: bool = False


class CoverageGapOut(BaseModel):
    account_id: int
    account_display_name: str
    missing: list[tuple[date, date]]  # [start, end] ranges the account hasn't imported


class CoverageCheckOut(BaseModel):
    gaps: list[CoverageGapOut]
    skipped_periods: list[tuple[date, date]] = []  # days between this window and saved runs
    overlapping_runs: list[tuple[date, date]] = []  # saved runs' windows that overlap it


class WriteoffOut(BaseModel):
    id: int
    amount_cents: int
    reason: Optional[str] = None
    created_at: datetime


class EntityResultOut(BaseModel):
    cost_center_id: int
    name: str
    opening_cents: int
    charges_cents: int
    reimbursements_cents: int
    outstanding_cents: int  # period delta = charges − reimbursements
    writeoff_cents: int
    closing_cents: int  # opening + outstanding − writeoff (the running balance)
    charge_count: int
    reimbursement_count: int
    status: str
    writeoffs: list[WriteoffOut] = []


class RunSummaryOut(BaseModel):
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    total_closing_cents: int
    entity_count: int


class RunDetailOut(BaseModel):
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    total_closing_cents: int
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


def _entity_out(e: reconcile.EntityResult) -> EntityResultOut:
    return EntityResultOut(
        cost_center_id=e.cost_center_id,
        name=e.name,
        opening_cents=e.opening_cents,
        charges_cents=e.charges_cents,
        reimbursements_cents=e.reimbursements_cents,
        outstanding_cents=e.outstanding_cents,
        writeoff_cents=e.writeoff_cents,
        closing_cents=e.closing_cents,
        charge_count=e.charge_count,
        reimbursement_count=e.reimbursement_count,
        status=e.status,
        writeoffs=[WriteoffOut(**vars(w)) for w in e.writeoffs],
    )


def _detail_out(d: reconcile.RunDetail) -> RunDetailOut:
    return RunDetailOut(
        id=d.id,
        window_start=d.window_start,
        window_end=d.window_end,
        lag_buffer_days=d.lag_buffer_days,
        status=d.status,
        created_at=d.created_at,
        total_outstanding_cents=d.total_outstanding_cents,
        total_closing_cents=d.total_closing_cents,
        entities=[_entity_out(e) for e in d.entities],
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


def _period_message(check: reconcile.PeriodCheck) -> str:
    lines = [f"• No run covers {a.isoformat()} → {b.isoformat()}" for a, b in check.skipped]
    lines += [
        f"• Overlaps the run {a.isoformat()} → {b.isoformat()}" for a, b in check.overlapping
    ]
    return (
        "This window doesn't line up with the saved runs, so a balance could be lost. "
        "Run the missing period first, or run anyway:\n" + "\n".join(lines)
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


@router.get("/unreviewed-outgoing", response_model=list[UnmatchedDepositOut])
def unreviewed_outgoing(s: Session = Depends(get_session)) -> list[UnmatchedDepositOut]:
    """Untagged money going out of the central account (card payments, transfers,
    …) — the Reconcile tab's "Money out to review" queue. Tagged via the normal
    transaction override, optionally followed by a rule scoped to this account."""
    return [UnmatchedDepositOut(**vars(d)) for d in reconcile.unreviewed_outgoing(s)]


@router.post("/coverage-check", response_model=CoverageCheckOut)
def coverage_check(body: RunCreate, s: Session = Depends(get_session)) -> CoverageCheckOut:
    """Which active accounts lack imported statements covering the window + lag —
    the frontend calls this before running so it can show the gaps and offer
    "Run anyway". Empty ``gaps`` = fully covered (§10 slice 2.4). Also reports
    days skipped between this window and the saved runs, and runs it overlaps."""
    gaps = reconcile.coverage_gaps(s, body.window_start, body.window_end, body.lag_buffer_days)
    period = reconcile.period_check(s, body.window_start, body.window_end)
    return CoverageCheckOut(
        skipped_periods=period.skipped,
        overlapping_runs=period.overlapping,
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
    if not body.ignore_period_check:
        period = reconcile.period_check(s, body.window_start, body.window_end)
        if period.skipped or period.overlapping:
            raise HTTPException(status_code=409, detail=_period_message(period))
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


# ─── Write-offs (§10 slice 2.7) ────────────────────────────────────────────────


class WriteoffCreate(BaseModel):
    cost_center_id: int
    amount_cents: int = Field(gt=0)  # positive = forgive that much owed to the family
    reason: Optional[str] = None


@router.post("/runs/{run_id}/writeoffs", response_model=RunDetailOut, status_code=201)
def create_writeoff(
    run_id: int, body: WriteoffCreate, s: Session = Depends(get_session)
) -> RunDetailOut:
    """Forgive part of a building's outstanding balance in this run so it stops
    rolling forward. Recomputes the chain, then returns the updated report."""
    try:
        wo = reconcile.add_writeoff(
            s, run_id, body.cost_center_id, body.amount_cents, body.reason
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if wo is None:
        raise HTTPException(status_code=404, detail="Reconciliation run not found")
    detail = reconcile.load_run_detail(s, run_id)
    assert detail is not None
    return _detail_out(detail)


@router.delete("/writeoffs/{writeoff_id}", status_code=204)
def delete_writeoff(writeoff_id: int, s: Session = Depends(get_session)) -> Response:
    """Undo a write-off; the forgiven balance rolls forward again."""
    if not reconcile.remove_writeoff(s, writeoff_id):
        raise HTTPException(status_code=404, detail="Write-off not found")
    return Response(status_code=204)


# ─── Lump-sum deposit split across buildings (§10 slice 2.6 / C4) ───────────────


class SuggestedAllocationOut(BaseModel):
    cost_center_id: int
    name: str
    outstanding_cents: int
    suggested_cents: int


class DepositInfoOut(BaseModel):
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str] = None
    amount_cents: int


class SplitSuggestionOut(BaseModel):
    deposit: DepositInfoOut
    allocations: list[SuggestedAllocationOut]
    unallocated_cents: int


class SplitAllocationIn(BaseModel):
    cost_center_id: int
    amount_cents: int = Field(gt=0)


class SplitCreate(BaseModel):
    allocations: list[SplitAllocationIn] = Field(min_length=1)


class SplitAllocOut(BaseModel):
    name: str
    amount_cents: int


class SplitInfoOut(BaseModel):
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str] = None
    amount_cents: int
    created_at: datetime
    allocations: list[SplitAllocOut]


def _split_info_out(x: deposit_split.SplitInfo) -> SplitInfoOut:
    return SplitInfoOut(
        id=x.id,
        posted_date=x.posted_date,
        description_raw=x.description_raw,
        merchant=x.merchant,
        amount_cents=x.amount_cents,
        created_at=x.created_at,
        allocations=[SplitAllocOut(name=n, amount_cents=a) for n, a in x.allocations],
    )


@router.get("/deposits/{txn_id}/split-suggestion", response_model=SplitSuggestionOut)
def deposit_split_suggestion(txn_id: int, s: Session = Depends(get_session)) -> SplitSuggestionOut:
    """Suggested oldest-first allocation of a deposit across buildings with an
    outstanding balance — seeds the split editor."""
    try:
        sug = deposit_split.suggest_allocation(s, txn_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return SplitSuggestionOut(
        deposit=DepositInfoOut(**vars(sug.deposit)),
        allocations=[SuggestedAllocationOut(**vars(a)) for a in sug.allocations],
        unallocated_cents=sug.unallocated_cents,
    )


@router.post("/deposits/{txn_id}/split", response_model=SplitInfoOut, status_code=201)
def create_deposit_split(
    txn_id: int, body: SplitCreate, s: Session = Depends(get_session)
) -> SplitInfoOut:
    """Split one deposit into per-building reimbursements (must sum to the deposit
    amount). Each building's portion nets its carry-forward running balance."""
    try:
        snap = deposit_split.split_deposit(
            s,
            txn_id,
            [deposit_split.Allocation(a.cost_center_id, a.amount_cents) for a in body.allocations],
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    info = next((x for x in deposit_split.list_splits(s) if x.id == snap.id), None)
    assert info is not None
    return _split_info_out(info)


@router.get("/splits", response_model=list[SplitInfoOut])
def list_deposit_splits(s: Session = Depends(get_session)) -> list[SplitInfoOut]:
    return [_split_info_out(x) for x in deposit_split.list_splits(s)]


@router.delete("/splits/{split_id}", status_code=204)
def delete_deposit_split(split_id: int, s: Session = Depends(get_session)) -> Response:
    """Undo a split — deletes the child rows and restores the original deposit to
    the attribution queue."""
    if not deposit_split.unsplit_deposit(s, split_id):
        raise HTTPException(status_code=404, detail="Split not found")
    return Response(status_code=204)
