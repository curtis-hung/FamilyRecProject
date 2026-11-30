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
    ReconciliationWriteoff,
    SourceFile,
    Transaction,
    excluded_category_ids,
)


@dataclass
class WriteoffInfo:
    id: int
    amount_cents: int  # positive = amount owed to the family that was forgiven
    reason: Optional[str]
    created_at: datetime


@dataclass
class EntityResult:
    cost_center_id: int
    name: str
    opening_cents: int  # carried in from the previous run
    charges_cents: int
    reimbursements_cents: int
    outstanding_cents: int  # period delta = charges − reimbursements (this window)
    writeoff_cents: int  # forgiven this run
    closing_cents: int  # opening + outstanding − writeoff (rolls forward)
    charge_count: int
    reimbursement_count: int
    status: str  # 'settled' | 'outstanding' | 'overpaid' — from closing_cents
    writeoffs: list[WriteoffInfo] = field(default_factory=list)


@dataclass
class RunSummary:
    id: int
    window_start: date
    window_end: date
    lag_buffer_days: int
    status: str
    created_at: datetime
    total_outstanding_cents: int  # sum of period deltas
    total_closing_cents: int  # sum of running balances (what's owed as of this run)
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
    total_closing_cents: int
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


# ─── Run continuity: skipped and overlapping periods ───────────────────────────


@dataclass
class PeriodCheck:
    skipped: list[tuple[date, date]]  # days next to this window that no run covers
    overlapping: list[tuple[date, date]]  # windows of other runs that overlap this one


def period_check(s: Session, window_start: date, window_end: date) -> PeriodCheck:
    """Would a run over this window line up with the saved runs?

    Carry-forward links each run to the latest run ending before it starts (see
    :func:`recompute_all`), so days between two runs are never counted, and a run
    that overlaps another doesn't receive that run's balance. Either way money
    silently drops out of the chain. Re-running an identical window is an update,
    not an overlap."""
    others = [
        (r.window_start, r.window_end)
        for r in s.query(ReconciliationRun).all()
        if (r.window_start, r.window_end) != (window_start, window_end)
    ]
    one_day = timedelta(days=1)
    skipped: list[tuple[date, date]] = []
    ends_before = [e for _, e in others if e < window_start]
    if ends_before:
        skipped += _uncovered(others, max(ends_before) + one_day, window_start - one_day)
    starts_after = [st for st, _ in others if st > window_end]
    if starts_after:
        skipped += _uncovered(others, window_end + one_day, min(starts_after) - one_day)
    overlapping = sorted((st, e) for st, e in others if st <= window_end and e >= window_start)
    return PeriodCheck(skipped=skipped, overlapping=overlapping)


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


def unreviewed_outgoing(s: Session) -> list[UnmatchedDeposit]:
    """Money going OUT of the central account that hasn't been tagged yet (still
    on a sentinel category or cost center): card payments, transfers, the odd
    personal or building payment. The Reconcile tab's "Money out to review" queue.
    Same row shape as the deposits queue."""
    central = s.query(Account).filter_by(kind="central").first()
    if central is None:
        return []
    from app.ingest.central import deposit_key
    from app.models import Category

    sentinel_cc = [c.id for c in s.query(CostCenter).filter_by(is_sentinel=True)]
    sentinel_cat = [c.id for c in s.query(Category).filter_by(is_sentinel=True)]
    txns = (
        s.query(Transaction)
        .filter(
            Transaction.account_id == central.id,
            Transaction.amount_cents < 0,
            Transaction.cost_center_id.in_(sentinel_cc) | Transaction.category_id.in_(sentinel_cat),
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
    """Create (or refresh) the run for ``[window_start, window_end]`` and rebuild
    the whole run chain so carry-forward stays consistent.

    **Idempotent per window:** re-running an identical window updates that run in
    place instead of stacking a duplicate. Because a run's opening balance depends
    on earlier runs (and a new/edited run changes every *later* run's opening),
    every save recomputes all runs in window order via :func:`recompute_all`."""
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
        s.flush()  # need run.id before recompute inserts result rows
    else:
        run.lag_buffer_days = lag_buffer_days
        run.status = "completed"
        run.completed_at = now or datetime.now()
        s.flush()

    recompute_all(s)
    return run


def _compute_run_results(
    s: Session, run: ReconciliationRun, opening: dict[int, int]
) -> dict[int, int]:
    """Rebuild one run's per-building results given its ``opening`` balances
    (carried in from the predecessor), and return this run's **closing** balances
    (nonzero only) to feed the next run.

    A building appears if it has activity this window, a carried-in balance, or a
    write-off — so a forgotten balance never silently vanishes when a building is
    idle for a period."""
    s.query(ReconciliationEntityResult).filter_by(reconciliation_run_id=run.id).delete(
        synchronize_session=False
    )

    building_ids = [b.id for b in _buildings(s)]

    # One grouped pass decomposes each building's window transactions into charges
    # (money-out magnitude) and reimbursements (money-in), with counts.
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
                Transaction.posted_date >= run.window_start,
                Transaction.posted_date <= run.window_end,
                # Transfers / card payments / interest never count (migration 0019).
                Transaction.category_id.notin_(excluded_category_ids(s)),
            )
            .group_by(Transaction.cost_center_id)
            .all()
        }

    # Write-offs recorded against this run, summed per building (operator actions).
    writeoffs = {
        cc_id: int(total or 0)
        for cc_id, total in s.query(
            ReconciliationWriteoff.cost_center_id,
            func.sum(ReconciliationWriteoff.amount_cents),
        )
        .filter(ReconciliationWriteoff.reconciliation_run_id == run.id)
        .group_by(ReconciliationWriteoff.cost_center_id)
        .all()
    }

    # Consider active buildings plus any with a carried balance or a write-off
    # (a deactivated building can still owe from before).
    cc_ids = set(building_ids) | {cc for cc, v in opening.items() if v} | set(writeoffs)

    closings: dict[int, int] = {}
    for cc_id in cc_ids:
        charges, reimbursements, charge_count, reimbursement_count = agg.get(cc_id, (0, 0, 0, 0))
        op = int(opening.get(cc_id, 0))
        wo = writeoffs.get(cc_id, 0)
        period = charges - reimbursements
        closing = op + period - wo
        if charge_count == 0 and reimbursement_count == 0 and op == 0 and wo == 0:
            continue  # nothing to show for this building this run
        s.add(
            ReconciliationEntityResult(
                reconciliation_run_id=run.id,
                cost_center_id=cc_id,
                opening_cents=op,
                charges_cents=charges,
                reimbursements_cents=reimbursements,
                outstanding_cents=period,
                writeoff_cents=wo,
                closing_cents=closing,
                charge_count=charge_count,
                reimbursement_count=reimbursement_count,
                status=_status(closing),
            )
        )
        if closing != 0:
            closings[cc_id] = closing
    s.flush()
    return closings


def recompute_all(s: Session) -> None:
    """Recompute every run's results in window order, folding each building's
    closing balance forward into the next run's opening.

    A run's predecessor is the already-processed run with the greatest
    ``window_end`` strictly *before* this run's ``window_start`` — so sequential
    (e.g. monthly) periods chain cleanly while overlapping windows don't carry a
    balance twice. Cheap: runs and buildings are few."""
    runs = (
        s.query(ReconciliationRun)
        .order_by(
            ReconciliationRun.window_start,
            ReconciliationRun.window_end,
            ReconciliationRun.id,
        )
        .all()
    )
    processed: list[tuple[date, dict[int, int]]] = []
    for run in runs:
        opening: dict[int, int] = {}
        best_end: Optional[date] = None
        for we, closings in processed:
            if we < run.window_start and (best_end is None or we > best_end):
                best_end, opening = we, closings
        result_closings = _compute_run_results(s, run, opening)
        processed.append((run.window_end, result_closings))
    s.flush()


# ─── Write-offs (§10 slice 2.7) ────────────────────────────────────────────────


def add_writeoff(
    s: Session,
    run_id: int,
    cost_center_id: int,
    amount_cents: int,
    reason: Optional[str] = None,
    *,
    now: Optional[datetime] = None,
) -> Optional[ReconciliationWriteoff]:
    """Forgive part of a building's balance in a run so it stops rolling forward.
    Returns ``None`` if the run doesn't exist; raises ``ValueError`` on a bad
    target/amount. Triggers a full recompute so later runs re-open correctly."""
    run = s.get(ReconciliationRun, run_id)
    if run is None:
        return None
    cc = s.get(CostCenter, cost_center_id)
    if cc is None or cc.is_sentinel or cc.kind != "business":
        raise ValueError("write-offs apply to a building (a non-sentinel business cost center)")
    if amount_cents == 0:
        raise ValueError("write-off amount must be non-zero")
    wo = ReconciliationWriteoff(
        reconciliation_run_id=run_id,
        cost_center_id=cost_center_id,
        amount_cents=amount_cents,
        reason=(reason or None),
        created_at=now or datetime.now(),
    )
    s.add(wo)
    s.flush()
    recompute_all(s)
    return wo


def remove_writeoff(s: Session, writeoff_id: int) -> bool:
    """Undo a write-off; the forgiven balance rolls forward again."""
    wo = s.get(ReconciliationWriteoff, writeoff_id)
    if wo is None:
        return False
    s.delete(wo)
    s.flush()
    recompute_all(s)
    return True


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
    # Write-offs for this run, grouped per building (shown + undoable in the UI).
    wo_by_cc: dict[int, list[WriteoffInfo]] = {}
    for w in (
        s.query(ReconciliationWriteoff)
        .filter_by(reconciliation_run_id=run_id)
        .order_by(ReconciliationWriteoff.created_at, ReconciliationWriteoff.id)
        .all()
    ):
        wo_by_cc.setdefault(w.cost_center_id, []).append(
            WriteoffInfo(
                id=w.id, amount_cents=w.amount_cents, reason=w.reason, created_at=w.created_at
            )
        )
    entities = [
        EntityResult(
            cost_center_id=r.cost_center_id,
            name=names.get(r.cost_center_id, "?"),
            opening_cents=r.opening_cents,
            charges_cents=r.charges_cents,
            reimbursements_cents=r.reimbursements_cents,
            outstanding_cents=r.outstanding_cents,
            writeoff_cents=r.writeoff_cents,
            closing_cents=r.closing_cents,
            charge_count=r.charge_count,
            reimbursement_count=r.reimbursement_count,
            status=r.status,
            writeoffs=wo_by_cc.get(r.cost_center_id, []),
        )
        for r in results
    ]
    entities.sort(key=lambda e: (-e.closing_cents, e.name))  # most-owed first
    return RunDetail(
        id=run.id,
        window_start=run.window_start,
        window_end=run.window_end,
        lag_buffer_days=run.lag_buffer_days,
        status=run.status,
        created_at=run.created_at,
        total_outstanding_cents=sum(e.outstanding_cents for e in entities),
        total_closing_cents=sum(e.closing_cents for e in entities),
        entities=entities,
    )


def list_runs(s: Session) -> list[RunSummary]:
    # One grouped pass gives each run its period total, running (closing) total,
    # and building count.
    agg = {
        rid: (int(out or 0), int(clo or 0), int(n or 0))
        for rid, out, clo, n in s.query(
            ReconciliationEntityResult.reconciliation_run_id,
            func.sum(ReconciliationEntityResult.outstanding_cents),
            func.sum(ReconciliationEntityResult.closing_cents),
            func.count(ReconciliationEntityResult.id),
        )
        .group_by(ReconciliationEntityResult.reconciliation_run_id)
        .all()
    }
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
            total_outstanding_cents=agg.get(r.id, (0, 0, 0))[0],
            total_closing_cents=agg.get(r.id, (0, 0, 0))[1],
            entity_count=agg.get(r.id, (0, 0, 0))[2],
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
            Transaction.category_id.notin_(excluded_category_ids(s)),  # same rows as the totals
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
    s.query(ReconciliationWriteoff).filter_by(reconciliation_run_id=run_id).delete(
        synchronize_session=False
    )
    s.delete(run)
    s.flush()
    recompute_all(s)  # later runs re-open now that this one's gone
    return True
