"""Reconciliation compute (Phase 2, §10 slices 2.3 / 2.5 / 2.8).

A *run* reconciles a date window: for each building (business cost center) it
sums the **charges** (money-out attributed to that building) and the
**reimbursements** (money-in — central-account deposits attributed to it) whose
``posted_date`` falls in ``[window_start, window_end]``, and computes

    outstanding = charges − reimbursements   (positive = still owed to the family)

The run + per-entity results are persisted so a report can be revisited and so
later chunks (carry-forward, lump-sum allocation) can build on them. The
report's per-building rows drill down to the actual settling transactions.

This deliberately reuses the same signed-amount decomposition as the dashboard
running tally (§8.2) — charges are negative, reimbursements positive — so a
run over "all time since reconciliation start" agrees with the dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.models import (
    Account,
    CostCenter,
    ReconciliationEntityResult,
    ReconciliationRun,
    Transaction,
)


@dataclass
class EntityResult:
    cost_center_id: int
    name: str
    charges_cents: int
    reimbursements_cents: int
    outstanding_cents: int  # charges − reimbursements (positive = owed to family)
    charge_count: int
    reimbursement_count: int
    status: str  # 'settled' | 'outstanding' | 'overpaid'


@dataclass
class RunSummary:
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    entity_count: int


@dataclass
class RunDetail:
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int
    entities: list[EntityResult] = field(default_factory=list)


@dataclass
class DrillTxn:
    id: int
    posted_date: date
    merchant: Optional[str]
    description_raw: str
    amount_cents: int
    account_display_name: str
    kind: str  # 'charge' | 'reimbursement'
    source: str


def _status(outstanding_cents: int) -> str:
    if outstanding_cents == 0:
        return "settled"
    return "outstanding" if outstanding_cents > 0 else "overpaid"


def _buildings(s: Session) -> list[CostCenter]:
    return [
        c
        for c in s.query(CostCenter).filter_by(kind="business", is_active=True).all()
        if not c.is_sentinel
    ]


def compute_and_persist_run(
    s: Session,
    window_start: date,
    window_end: date,
    *,
    lag_buffer_days: int = 0,
    now: Optional[datetime] = None,
) -> ReconciliationRun:
    """Compute the run over the window and persist it + its per-entity results.
    Buildings with no activity in the window are skipped."""
    if window_end < window_start:
        raise ValueError("window_end is before window_start")

    run = ReconciliationRun(
        window_start=window_start,
        window_end=window_end,
        lag_buffer_days=lag_buffer_days,
        status="completed",
        completed_at=now or datetime.now(),
    )
    s.add(run)
    s.flush()  # need run.id for the result rows

    buildings = _buildings(s)
    building_ids = [b.id for b in buildings]

    # One grouped pass decomposes each building's window transactions into charges
    # (money-out magnitude) and reimbursements (money-in), with counts, instead of
    # a query per building. Zero-amount rows count toward neither (they can't).
    agg: dict[int, tuple[int, int, int, int]] = {}
    if building_ids:
        agg = {
            cc_id: (int(charges or 0), int(reimb or 0), int(ch_count or 0), int(re_count or 0))
            for cc_id, charges, reimb, ch_count, re_count in s.query(
                Transaction.cost_center_id,
                func.sum(case((Transaction.amount_cents < 0, -Transaction.amount_cents), else_=0)),
                func.sum(case((Transaction.amount_cents > 0, Transaction.amount_cents), else_=0)),
                func.sum(case((Transaction.amount_cents < 0, 1), else_=0)),
                func.sum(case((Transaction.amount_cents > 0, 1), else_=0)),
            )
            .filter(
                Transaction.cost_center_id.in_(building_ids),
                Transaction.posted_date >= window_start,
                Transaction.posted_date <= window_end,
            )
            .group_by(Transaction.cost_center_id)
            .all()
        }

    for b in buildings:
        charges, reimbursements, charge_count, reimbursement_count = agg.get(b.id, (0, 0, 0, 0))
        if charge_count == 0 and reimbursement_count == 0:
            continue  # idle building this window
        outstanding = charges - reimbursements
        s.add(
            ReconciliationEntityResult(
                reconciliation_run_id=run.id,
                cost_center_id=b.id,
                charges_cents=charges,
                reimbursements_cents=reimbursements,
                outstanding_cents=outstanding,
                charge_count=charge_count,
                reimbursement_count=reimbursement_count,
                status=_status(outstanding),
            )
        )
    s.flush()
    return run


def load_run_detail(s: Session, run_id: int) -> Optional[RunDetail]:
    run = s.get(ReconciliationRun, run_id)
    if run is None:
        return None
    names = {c.id: c.name for c in s.query(CostCenter).all()}
    results = (
        s.query(ReconciliationEntityResult)
        .filter_by(reconciliation_run_id=run_id)
        .all()
    )
    entities = [
        EntityResult(
            cost_center_id=r.cost_center_id,
            name=names.get(r.cost_center_id, "?"),
            charges_cents=r.charges_cents,
            reimbursements_cents=r.reimbursements_cents,
            outstanding_cents=r.outstanding_cents,
            charge_count=r.charge_count,
            reimbursement_count=r.reimbursement_count,
            status=r.status,
        )
        for r in results
    ]
    entities.sort(key=lambda e: (-e.outstanding_cents, e.name))  # most-owed first
    return RunDetail(
        id=run.id,
        window_start=run.window_start,
        window_end=run.window_end,
        lag_buffer_days=run.lag_buffer_days,
        status=run.status,
        created_at=run.created_at,
        total_outstanding_cents=sum(e.outstanding_cents for e in entities),
        entities=entities,
    )


def list_runs(s: Session) -> list[RunSummary]:
    totals = dict(
        s.query(
            ReconciliationEntityResult.reconciliation_run_id,
            func.sum(ReconciliationEntityResult.outstanding_cents),
        )
        .group_by(ReconciliationEntityResult.reconciliation_run_id)
        .all()
    )
    counts = dict(
        s.query(
            ReconciliationEntityResult.reconciliation_run_id,
            func.count(ReconciliationEntityResult.id),
        )
        .group_by(ReconciliationEntityResult.reconciliation_run_id)
        .all()
    )
    runs = (
        s.query(ReconciliationRun)
        .order_by(ReconciliationRun.created_at.desc(), ReconciliationRun.id.desc())
        .all()
    )
    return [
        RunSummary(
            id=r.id,
            window_start=r.window_start,
            window_end=r.window_end,
            lag_buffer_days=r.lag_buffer_days,
            status=r.status,
            created_at=r.created_at,
            total_outstanding_cents=int(totals.get(r.id, 0) or 0),
            entity_count=int(counts.get(r.id, 0) or 0),
        )
        for r in runs
    ]


def entity_transactions(
    s: Session, run_id: int, cost_center_id: int
) -> Optional[list[DrillTxn]]:
    """The transactions that make up one building's result — the drill-down."""
    run = s.get(ReconciliationRun, run_id)
    if run is None:
        return None
    accounts = {a.id: a for a in s.query(Account).all()}
    txns = (
        s.query(Transaction)
        .filter(
            Transaction.cost_center_id == cost_center_id,
            Transaction.posted_date >= run.window_start,
            Transaction.posted_date <= run.window_end,
        )
        .order_by(Transaction.posted_date, Transaction.id)
        .all()
    )
    return [
        DrillTxn(
            id=t.id,
            posted_date=t.posted_date,
            merchant=t.merchant,
            description_raw=t.description_raw,
            amount_cents=t.amount_cents,
            account_display_name=(
                accounts[t.account_id].display_name if t.account_id in accounts else "?"
            ),
            kind="reimbursement" if t.amount_cents > 0 else "charge",
            source=t.source,
        )
        for t in txns
    ]


def delete_run(s: Session, run_id: int) -> bool:
    run = s.get(ReconciliationRun, run_id)
    if run is None:
        return False
    s.query(ReconciliationEntityResult).filter_by(reconciliation_run_id=run_id).delete(
        synchronize_session=False
    )
    s.delete(run)
    s.flush()
    return True
