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


# ─── Chunk C3: carry-forward of outstanding balances + write-offs (§10 2.7) ─────

JUN_START, JUN_END = date(2026, 6, 1), date(2026, 6, 30)
JUL_START, JUL_END = date(2026, 7, 1), date(2026, 7, 31)


def _maple_result(s, run_id):
    d = reconcile.load_run_detail(s, run_id)
    return next((e for e in d.entities if e.name == "Maple Court"), None), d


def test_outstanding_carries_forward_to_next_run(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))  # June: owed 300
    reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    _txn(session, maple, 10000, d=date(2026, 7, 15), account_kind="central")  # July reimb 100
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)

    e, d = _maple_result(session, july.id)
    assert e.opening_cents == 30000  # carried from June's closing
    assert e.outstanding_cents == -10000  # period delta: 0 charges − 100 reimb
    assert e.closing_cents == 20000  # 300 opening − 100 reimbursed
    assert e.status == "outstanding"
    assert d.total_closing_cents == 20000
    # The runs list shows the running balance, not just the period delta.
    row = next(r for r in reconcile.list_runs(session) if r.id == july.id)
    assert row.total_closing_cents == 20000


def test_idle_building_with_carried_balance_still_appears(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    # July has no Maple activity at all — but the 300 owed must not vanish.
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)

    e, _ = _maple_result(session, july.id)
    assert e is not None
    assert e.opening_cents == 30000 and e.charges_cents == 0 and e.reimbursements_cents == 0
    assert e.charge_count == 0 and e.reimbursement_count == 0
    assert e.closing_cents == 30000


def test_editing_earlier_run_cascades_to_later_opening(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)
    e, _ = _maple_result(session, july.id)
    assert e.opening_cents == 30000

    # Add another June charge and re-run June → July's opening must follow.
    _txn(session, maple, -20000, d=date(2026, 6, 20))
    reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    e2, _ = _maple_result(session, july.id)
    assert e2.opening_cents == 50000 and e2.closing_cents == 50000


def test_writeoff_settles_and_stops_carry_forward(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    june = reconcile.compute_and_persist_run(session, JUN_START, JUN_END)

    reconcile.add_writeoff(session, june.id, maple.id, 30000, "uncollectible")
    ej, _ = _maple_result(session, june.id)
    assert ej.writeoff_cents == 30000 and ej.closing_cents == 0 and ej.status == "settled"
    assert len(ej.writeoffs) == 1 and ej.writeoffs[0].amount_cents == 30000
    assert ej.writeoffs[0].reason == "uncollectible"

    # July: nothing carries in, no activity → Maple absent.
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)
    ejul, _ = _maple_result(session, july.id)
    assert ejul is None


def test_partial_writeoff_carries_the_remainder(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    june = reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    reconcile.add_writeoff(session, june.id, maple.id, 10000)  # forgive 100 of 300

    ej, _ = _maple_result(session, june.id)
    assert ej.writeoff_cents == 10000 and ej.closing_cents == 20000

    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)
    ejul, _ = _maple_result(session, july.id)
    assert ejul.opening_cents == 20000 and ejul.closing_cents == 20000


def test_undo_writeoff_rolls_balance_forward_again(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    june = reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    wo = reconcile.add_writeoff(session, june.id, maple.id, 30000)
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)
    assert _maple_result(session, july.id)[0] is None  # written off → no carry

    assert reconcile.remove_writeoff(session, wo.id) is True
    ejul, _ = _maple_result(session, july.id)
    assert ejul.opening_cents == 30000 and ejul.closing_cents == 30000


def test_deleting_earlier_run_reopens_downstream(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    june = reconcile.compute_and_persist_run(session, JUN_START, JUN_END)
    july = reconcile.compute_and_persist_run(session, JUL_START, JUL_END)
    assert _maple_result(session, july.id)[0].opening_cents == 30000

    reconcile.delete_run(session, june.id)
    # July loses its predecessor; with no July activity, Maple drops off entirely.
    assert _maple_result(session, july.id)[0] is None


def test_overlapping_windows_do_not_carry_a_balance_twice(session):
    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    reconcile.compute_and_persist_run(session, date(2026, 6, 1), date(2026, 8, 31))  # broad A
    # B overlaps A (A ends Aug 31 ≥ Jul 1), so A is not B's predecessor.
    b = reconcile.compute_and_persist_run(session, JUL_START, date(2026, 9, 30))
    # June's charge is outside B's window and A can't carry → B has no Maple row.
    assert _maple_result(session, b.id)[0] is None


def test_add_writeoff_rejects_sentinel_zero_and_unknown_run(session):
    maple = _cc(session, "maple-court")
    needs = _cc(session, "needs-review")  # sentinel building
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    june = reconcile.compute_and_persist_run(session, JUN_START, JUN_END)

    with pytest.raises(ValueError):
        reconcile.add_writeoff(session, june.id, needs.id, 10000)  # sentinel target
    with pytest.raises(ValueError):
        reconcile.add_writeoff(session, june.id, maple.id, 0)  # zero amount
    assert reconcile.add_writeoff(session, 999999, maple.id, 10000) is None  # no such run


def test_writeoff_endpoints_update_and_delete(session):
    from fastapi import HTTPException

    from app.reconcile_api import (
        RunCreate,
        WriteoffCreate,
        create_run,
        create_writeoff,
        delete_writeoff,
    )

    maple = _cc(session, "maple-court")
    _txn(session, maple, -30000, d=date(2026, 6, 15))
    run = create_run(
        RunCreate(window_start=JUN_START, window_end=JUN_END, ignore_coverage=True), session
    )
    assert run.total_closing_cents == 30000

    updated = create_writeoff(
        run.id, WriteoffCreate(cost_center_id=maple.id, amount_cents=30000, reason="bad debt"), session
    )
    e = next(x for x in updated.entities if x.name == "Maple Court")
    assert e.closing_cents == 0 and e.writeoff_cents == 30000 and len(e.writeoffs) == 1

    delete_writeoff(e.writeoffs[0].id, session)  # 204; balance returns
    back = next(x for x in reconcile.load_run_detail(session, run.id).entities if x.name == "Maple Court")
    assert back.closing_cents == 30000

    with pytest.raises(HTTPException) as ei:
        delete_writeoff(999999, session)
    assert ei.value.status_code == 404


# ─── Run continuity: skipped and overlapping periods ───────────────────────────


AUG_START, AUG_END = date(2026, 8, 1), date(2026, 8, 31)


def test_period_check_flags_a_skipped_month(session):
    reconcile.compute_and_persist_run(session, WIN_START, WIN_END)  # June
    # Running August next would leave July uncounted.
    check = reconcile.period_check(session, AUG_START, AUG_END)
    assert check.skipped == [(date(2026, 7, 1), date(2026, 7, 31))]
    assert check.overlapping == []
    # The very next month lines up.
    assert reconcile.period_check(session, date(2026, 7, 1), date(2026, 7, 31)).skipped == []


def test_period_check_flags_a_gap_before_a_later_run(session):
    reconcile.compute_and_persist_run(session, AUG_START, AUG_END)
    # A June run would become August's predecessor, dropping July.
    assert reconcile.period_check(session, WIN_START, WIN_END).skipped == [
        (date(2026, 7, 1), date(2026, 7, 31))
    ]


def test_period_check_ignores_days_another_run_covers(session):
    reconcile.compute_and_persist_run(session, WIN_START, WIN_END)  # June
    reconcile.compute_and_persist_run(session, date(2026, 7, 1), date(2026, 7, 15))
    check = reconcile.period_check(session, AUG_START, AUG_END)
    assert check.skipped == [(date(2026, 7, 16), date(2026, 7, 31))]


def test_period_check_flags_overlap_but_not_a_rerun(session):
    reconcile.compute_and_persist_run(session, WIN_START, WIN_END)
    assert reconcile.period_check(session, WIN_START, WIN_END) == reconcile.PeriodCheck([], [])
    check = reconcile.period_check(session, date(2026, 6, 15), date(2026, 7, 15))
    assert check.overlapping == [(WIN_START, WIN_END)]


def test_create_run_blocks_on_a_skipped_period_then_runs_when_ignored(session):
    from fastapi import HTTPException

    from app.reconcile_api import RunCreate, coverage_check, create_run

    _txn(session, _cc(session, "maple-court"), -50000, d=date(2026, 8, 15))
    create_run(RunCreate(window_start=WIN_START, window_end=WIN_END, ignore_coverage=True), session)

    aug = RunCreate(window_start=AUG_START, window_end=AUG_END, ignore_coverage=True)
    check = coverage_check(aug, session)
    assert check.skipped_periods == [(date(2026, 7, 1), date(2026, 7, 31))]

    with pytest.raises(HTTPException) as ei:
        create_run(aug, session)
    assert ei.value.status_code == 409 and "2026-07-01" in ei.value.detail

    aug.ignore_period_check = True
    assert create_run(aug, session).total_outstanding_cents == 50000
