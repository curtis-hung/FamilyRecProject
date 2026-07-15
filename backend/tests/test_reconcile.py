"""Reconciliation run compute + report (Phase 2, §10 slices 2.3 / 2.5 / 2.8)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import reconcile
from app.models import Account, Base, Category, CostCenter, Transaction

WIN_START = date(2026, 6, 1)
WIN_END = date(2026, 6, 30)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Reimbursement", slug="reimbursement", is_active=True, sort_order=110))
    s.add(CostCenter(name="Maple Court", slug="maple-court", kind="business"))
    s.add(CostCenter(name="Oak Plaza", slug="oak-plaza", kind="business"))
    s.add(CostCenter(name="Needs-Review", slug="needs-review", kind="business", is_sentinel=True))
    s.add(Account(kind="credit_card", display_name="Card", bank="bofa"))
    s.add(Account(kind="central", display_name="Central", bank="generic"))
    s.commit()
    return s


_seq = [0]


def _txn(s, cost_center, amount, d=date(2026, 6, 15), account_kind="credit_card"):
    _seq[0] += 1
    acct = s.query(Account).filter_by(kind=account_kind).first()
    cat = s.query(Category).filter_by(slug="uncategorized").one()
    t = Transaction(
        account_id=acct.id, posted_date=d, transaction_date=d, amount_cents=amount, currency="USD",
        description_raw=f"TXN {_seq[0]}", description_normalized=f"txn {_seq[0]}",
        category_id=cat.id, cost_center_id=cost_center.id, category_flag="green", entity_flag="green",
        categorizer_source="manual_user", entity_source="manual_user",
        source="csv_central" if account_kind == "central" else "csv_credit_card",
        dedupe_key=f"k{_seq[0]}",
    )
    s.add(t)
    s.flush()
    return t


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).one()


def test_compute_outstanding_charges_minus_reimbursements(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -50000)  # a card charge (money out)
    _txn(session, maple, 30000, account_kind="central")  # a reimbursement (money in)

    run = reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    detail = reconcile.load_run_detail(session, run.id)
    e = next(x for x in detail.entities if x.name == "Maple Court")
    assert e.charges_cents == 50000 and e.reimbursements_cents == 30000
    assert e.outstanding_cents == 20000 and e.status == "outstanding"
    assert e.charge_count == 1 and e.reimbursement_count == 1
    assert detail.total_outstanding_cents == 20000


def test_status_settled_and_overpaid(session):
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")
    _txn(session, maple, -10000)
    _txn(session, maple, 10000, account_kind="central")  # exactly settled
    _txn(session, oak, -10000)
    _txn(session, oak, 15000, account_kind="central")  # overpaid

    detail = reconcile.load_run_detail(
        session, reconcile.compute_and_persist_run(session, WIN_START, WIN_END).id
    )
    by = {e.name: e for e in detail.entities}
    assert by["Maple Court"].outstanding_cents == 0 and by["Maple Court"].status == "settled"
    assert by["Oak Plaza"].outstanding_cents == -5000 and by["Oak Plaza"].status == "overpaid"


def test_window_excludes_out_of_range_and_idle_buildings(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -20000, d=date(2026, 6, 10))  # in window
    _txn(session, maple, -99999, d=date(2026, 5, 20))  # before window → excluded
    _txn(session, maple, -88888, d=date(2026, 7, 5))  # after window → excluded

    detail = reconcile.load_run_detail(
        session, reconcile.compute_and_persist_run(session, WIN_START, WIN_END).id
    )
    # Oak Plaza has no activity → not in the report at all.
    assert [e.name for e in detail.entities] == ["Maple Court"]
    assert detail.entities[0].charges_cents == 20000


def test_sentinel_building_not_reconciled(session):
    needs = _cc(session, "needs-review")
    _txn(session, needs, 40000, account_kind="central")  # unmatched deposit parked here
    detail = reconcile.load_run_detail(
        session, reconcile.compute_and_persist_run(session, WIN_START, WIN_END).id
    )
    assert detail.entities == []  # sentinels are excluded from reconciliation


def test_drilldown_lists_charges_and_reimbursements(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -50000)
    _txn(session, maple, 30000, account_kind="central")
    run = reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    rows = reconcile.entity_transactions(session, run.id, maple.id)
    kinds = sorted(r.kind for r in rows)
    assert kinds == ["charge", "reimbursement"]
    assert {r.amount_cents for r in rows} == {-50000, 30000}


def test_list_runs_and_delete(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -10000)
    r1 = reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    runs = reconcile.list_runs(session)
    assert len(runs) == 1 and runs[0].total_outstanding_cents == 10000 and runs[0].entity_count == 1

    assert reconcile.delete_run(session, r1.id) is True
    assert reconcile.list_runs(session) == []
    assert reconcile.load_run_detail(session, r1.id) is None


def test_bad_window_raises(session):
    with pytest.raises(ValueError):
        reconcile.compute_and_persist_run(session, WIN_END, WIN_START)  # end before start


# ─── Chunk C1: idempotent runs + coverage gating (§10 slice 2.4) ────────────────


def _sf(s, account_kind, start, end):
    """Record imported statement coverage for an account (a source_files span)."""
    from app.models import SourceFile

    acct = s.query(Account).filter_by(kind=account_kind).first()
    sf = SourceFile(
        account_id=acct.id, filename="f.csv", sha256=f"h{start}{end}",
        coverage_start=start, coverage_end=end,
    )
    s.add(sf)
    s.flush()
    return sf


def test_run_is_idempotent_per_window(session):
    from app.models import ReconciliationEntityResult

    _txn(session, _cc(session, "maple-court"), -50000)
    r1 = reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    r2 = reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    assert r1.id == r2.id  # re-running the same window updates, never duplicates
    assert len(reconcile.list_runs(session)) == 1
    assert (
        session.query(ReconciliationEntityResult).filter_by(reconciliation_run_id=r1.id).count() == 1
    )


def test_coverage_gaps_flags_uncovered_accounts(session):
    # Nothing imported → both active accounts (Card + Central) are fully uncovered.
    gaps = reconcile.coverage_gaps(session, WIN_START, WIN_END)
    assert {g.account_display_name for g in gaps} == {"Card", "Central"}
    assert gaps[0].missing == [(WIN_START, WIN_END)]


def test_coverage_gaps_clear_when_fully_covered(session):
    _sf(session, "credit_card", date(2026, 5, 1), date(2026, 7, 1))
    _sf(session, "central", date(2026, 6, 1), date(2026, 6, 30))
    assert reconcile.coverage_gaps(session, WIN_START, WIN_END) == []


def test_coverage_gap_reports_the_missing_tail(session):
    _sf(session, "credit_card", date(2026, 6, 1), date(2026, 6, 20))  # card short by 10 days
    _sf(session, "central", date(2026, 6, 1), date(2026, 6, 30))
    gaps = reconcile.coverage_gaps(session, WIN_START, WIN_END)
    assert len(gaps) == 1 and gaps[0].account_display_name == "Card"
    assert gaps[0].missing == [(date(2026, 6, 21), date(2026, 6, 30))]


def test_lag_buffer_extends_required_coverage(session):
    _sf(session, "credit_card", date(2026, 6, 1), date(2026, 6, 30))
    _sf(session, "central", date(2026, 6, 1), date(2026, 6, 30))
    # 5-day lag → coverage must reach Jul 5; both statements stop Jun 30.
    gaps = reconcile.coverage_gaps(session, WIN_START, WIN_END, lag_buffer_days=5)
    assert {g.account_display_name for g in gaps} == {"Card", "Central"}
    assert gaps[0].missing == [(date(2026, 7, 1), date(2026, 7, 5))]


def test_create_run_blocks_on_missing_coverage_then_runs_when_ignored(session):
    from fastapi import HTTPException

    from app.reconcile_api import RunCreate, coverage_check, create_run

    _txn(session, _cc(session, "maple-court"), -50000)

    # coverage-check surfaces the gaps for the UI
    check = coverage_check(RunCreate(window_start=WIN_START, window_end=WIN_END), session)
    assert {g.account_display_name for g in check.gaps} == {"Card", "Central"}

    # the run itself is blocked (409) until covered…
    with pytest.raises(HTTPException) as ei:
        create_run(RunCreate(window_start=WIN_START, window_end=WIN_END), session)
    assert ei.value.status_code == 409 and "missing" in ei.value.detail.lower()

    # …unless the operator says run anyway.
    detail = create_run(
        RunCreate(window_start=WIN_START, window_end=WIN_END, ignore_coverage=True), session
    )
    assert detail.total_outstanding_cents == 50000


def test_unmatched_deposits_lists_only_central_deposits_on_a_sentinel(session):
    needs = _cc(session, "needs-review")
    maple = _cc(session, "maple-court")
    _txn(session, needs, 50000, account_kind="central")  # unmatched deposit → listed
    _txn(session, maple, 30000, account_kind="central")  # already attributed → excluded
    _txn(session, needs, -2000, account_kind="central")  # a debit, not a deposit → excluded
    _txn(session, needs, 40000, account_kind="credit_card")  # a card row, not central → excluded

    out = reconcile.unmatched_deposits(session)
    assert len(out) == 1 and out[0].amount_cents == 50000
