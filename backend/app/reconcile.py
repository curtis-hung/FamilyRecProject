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
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.models import (
    Account,
    CostCenter,
    ReconciliationEntityResult,
    ReconciliationRun,
    SourceFile,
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


# ─── CSV-coverage gating (§10 slice 2.4) ───────────────────────────────────────


@dataclass
class CoverageGap:
    account_id: int
    account_display_name: str
    missing: list[tuple[date, date]]  # uncovered sub-ranges of the window (+ lag)


def _merge_spans(spans: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Union overlapping/adjacent spans (consecutive days count as contiguous)."""
    merged: list[tuple[date, date]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _uncovered(spans: list[tuple[date, date]], start: date, end: date) -> list[tuple[date, date]]:
    """Sub-ranges of ``[start, end]`` not covered by ``spans``."""
    missing: list[tuple[date, date]] = []
    cursor = start
    for s0, e0 in _merge_spans(spans):
        if e0 < cursor:
            continue
        if s0 > end:
            break
        if s0 > cursor:
            missing.append((cursor, min(s0 - timedelta(days=1), end)))
        cursor = max(cursor, e0 + timedelta(days=1))
        if cursor > end:
            break
    if cursor <= end:
        missing.append((cursor, end))
    return missing


def coverage_gaps(
    s: Session, window_start: date, window_end: date, lag_buffer_days: int = 0
) -> list[CoverageGap]:
    """Every active account (credit cards + the central account) must have
    imported statements (``source_files``) covering the window plus the lag
    buffer, else the reconciliation can't be trusted — an un-imported month could
    hide building charges or a reimbursement. Returns one ``CoverageGap`` per
    account that's short, with the specific missing date ranges; empty = fully
    covered. Inactive accounts (e.g. the synthetic historical bucket) are ignored."""
    end = window_end + timedelta(days=lag_buffer_days)
    spans_by_account: dict[int, list[tuple[date, date]]] = {}
    for sf in (
        s.query(SourceFile)
        .filter(SourceFile.coverage_start.isnot(None), SourceFile.coverage_end.isnot(None))
        .all()
    ):
        if sf.account_id is not None:
            spans_by_account.setdefault(sf.account_id, []).append(
                (sf.coverage_start, sf.coverage_end)
            )

    gaps: list[CoverageGap] = []
    for a in (
        s.query(Account)
        .filter(Account.is_active.is_(True))
        .order_by(Account.sort_order, Account.display_name)
        .all()
    ):
        missing = _uncovered(spans_by_account.get(a.id, []), window_start, end)
        if missing:
            gaps.append(CoverageGap(a.id, a.display_name, missing))
    return gaps


# ─── Deposits awaiting a building (Reconcile-tab attribution queue) ─────────────


@dataclass
class UnmatchedDeposit:
    id: int
    posted_date: date
    description_raw: str
    merchant: Optional[str]
    amount_cents: int
    payer_key: Optional[str]  # what the learned map would remember; None if not learnable


def unmatched_deposits(s: Session) -> list[UnmatchedDeposit]:
    """Central reimbursement deposits not yet attributed to a building (still on a
    sentinel cost center) — the queue the operator clears from the Reconcile tab.
    Non-deposit central rows and already-attributed deposits are excluded."""
    central = s.query(Account).filter_by(kind="central").first()
    if central is None:
        return []
    sentinel_ids = [c.id for c in s.query(CostCenter).filter_by(is_sentinel=True).all()]
    if not sentinel_ids:
        return []
    from app.ingest.central import deposit_key

    txns = (
        s.query(Transaction)
        .filter(
            Transaction.account_id == central.id,
            Transaction.amount_cents > 0,
            Transaction.cost_center_id.in_(sentinel_ids),
        )
        .order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        .all()
    )
    return [
        UnmatchedDeposit(
            id=t.id,
            posted_date=t.posted_date,
            description_raw=t.description_raw,
            merchant=t.merchant,
            amount_cents=t.amount_cents,
            payer_key=deposit_key(t.description_raw),
        )
        for t in txns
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
    Buildings with no activity in the window are skipped.

    **Idempotent per window:** re-running an identical ``[window_start,
    window_end]`` updates that run in place (its results are recomputed) instead
    of stacking a duplicate — the operator hits "Run reconciliation" repeatedly."""
    if window_end < window_start:
        raise ValueError("window_end is before window_start")

    run = (
        s.query(ReconciliationRun)
        .filter(
            ReconciliationRun.window_start == window_start,
            ReconciliationRun.window_end == window_end,
        )
        .first()
    )
    if run is None:
        run = ReconciliationRun(
            window_start=window_start,
            window_end=window_end,
            lag_buffer_days=lag_buffer_days,
            status="completed",
            completed_at=now or datetime.now(),
        )
        s.add(run)
        s.flush()  # need run.id for the result rows
    else:
        # Refresh an existing run for this window: drop its old results, recompute.
        s.query(ReconciliationEntityResult).filter_by(
            reconciliation_run_id=run.id
        ).delete(synchronize_session=False)
        run.lag_buffer_days = lag_buffer_days
        run.status = "completed"
        run.completed_at = now or datetime.now()
        s.flush()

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
