"""Lump-sum deposit split across buildings (Phase 2, §10 slice 2.6 / C4)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import deposit_split, reconcile
from app.models import Account, Base, Category, CostCenter, DepositSplit, Setting, Transaction
from app.settings_api import RECONCILIATION_START_DATE_KEY

WIN_START, WIN_END = date(2026, 6, 1), date(2026, 6, 30)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Reimbursement", slug="reimbursement", is_active=True, sort_order=110))
    s.add(CostCenter(name="Needs-Review", slug="needs-review", kind="business", is_sentinel=True))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Maple Court", slug="maple-court", kind="business"))
    s.add(CostCenter(name="Oak Plaza", slug="oak-plaza", kind="business"))
    s.add(CostCenter(name="Pine Ridge", slug="pine-ridge", kind="business"))
    s.add(Account(kind="credit_card", display_name="Card", bank="bofa"))
    s.add(Account(kind="central", display_name="Central", bank="generic"))
    s.add(Setting(key=RECONCILIATION_START_DATE_KEY, value="2026-01-01"))
    s.commit()
    return s


_seq = [0]


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).one()


def _deposit(s, amount, desc="ACH DEPOSIT LUMP SUM", posted=date(2026, 6, 15)) -> Transaction:
    """An unmatched central reimbursement deposit (on Needs-Review, in the queue)."""
    _seq[0] += 1
    reimb = s.query(Category).filter_by(slug="reimbursement").one()
    t = Transaction(
        account_id=s.query(Account).filter_by(kind="central").one().id,
        posted_date=posted, transaction_date=posted, amount_cents=amount, currency="USD",
        description_raw=desc, description_normalized=desc.lower(), merchant=desc,
        category_id=reimb.id, cost_center_id=_cc(s, "needs-review").id,
        category_flag="green", entity_flag="red",
        categorizer_source="central_deposit", entity_source="central_deposit",
        source="csv_central", dedupe_key=f"dep{_seq[0]}",
    )
    s.add(t)
    s.flush()
    return t


def _charge(s, building_slug, amount, posted=date(2026, 6, 10)) -> Transaction:
    _seq[0] += 1
    t = Transaction(
        account_id=s.query(Account).filter_by(kind="credit_card").one().id,
        posted_date=posted, transaction_date=posted, amount_cents=amount, currency="USD",
        description_raw="CHG", description_normalized="chg", merchant="CHG",
        category_id=s.query(Category).filter_by(slug="uncategorized").one().id,
        cost_center_id=_cc(s, building_slug).id, category_flag="green", entity_flag="green",
        categorizer_source="manual_user", entity_source="manual_user",
        source="csv_credit_card", dedupe_key=f"chg{_seq[0]}",
    )
    s.add(t)
    s.flush()
    return t


def _alloc(cc, amt):
    return deposit_split.Allocation(cc.id, amt)


# ─── Split ──────────────────────────────────────────────────────────────────────


def test_split_creates_per_building_children_and_deletes_original(session):
    dep = _deposit(session, 90000)
    orig_key = dep.dedupe_key
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")

    snap = deposit_split.split_deposit(session, dep.id, [_alloc(maple, 30000), _alloc(oak, 60000)])

    # Original replaced entirely. (SQLite may reuse the deleted deposit's rowid
    # for a child, so verify by content: nothing left on Needs-Review, just the
    # two building children.)
    assert session.query(Transaction).count() == 2
    assert session.query(Transaction).filter_by(cost_center_id=_cc(session, "needs-review").id).count() == 0
    children = session.query(Transaction).filter_by(deposit_split_id=snap.id).all()
    assert {c.cost_center_id: c.amount_cents for c in children} == {maple.id: 30000, oak.id: 60000}
    reimb = session.query(Category).filter_by(slug="reimbursement").one()
    for c in children:
        assert c.category_id == reimb.id and c.entity_flag == "green"
        assert c.source == "csv_central" and c.entity_source == deposit_split.SPLIT_SOURCE
    # First child keeps the original dedupe key so a re-import still dedupes.
    assert any(c.dedupe_key == orig_key for c in children)


def test_split_must_sum_to_deposit_amount(session):
    dep = _deposit(session, 90000)
    maple = _cc(session, "maple-court")
    with pytest.raises(ValueError, match="sum to the deposit"):
        deposit_split.split_deposit(session, dep.id, [_alloc(maple, 80000)])


def test_split_rejects_sentinel_duplicate_and_nonpositive(session):
    dep = _deposit(session, 60000)
    maple, needs = _cc(session, "maple-court"), _cc(session, "needs-review")
    with pytest.raises(ValueError):  # sentinel target
        deposit_split.split_deposit(session, dep.id, [_alloc(needs, 60000)])
    with pytest.raises(ValueError):  # same building twice
        deposit_split.split_deposit(session, dep.id, [_alloc(maple, 30000), _alloc(maple, 30000)])
    with pytest.raises(ValueError):  # non-positive amount
        deposit_split.split_deposit(session, dep.id, [_alloc(maple, -10000)])


def test_cannot_split_a_non_central_or_split_row(session):
    charge = _charge(session, "maple-court", -50000)
    with pytest.raises(ValueError, match="central-account"):
        deposit_split.split_deposit(session, charge.id, [_alloc(_cc(session, "maple-court"), 50000)])

    dep = _deposit(session, 60000)
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")
    snap = deposit_split.split_deposit(session, dep.id, [_alloc(maple, 20000), _alloc(oak, 40000)])
    child = session.query(Transaction).filter_by(deposit_split_id=snap.id).first()
    with pytest.raises(ValueError, match="already part of a split"):
        deposit_split.split_deposit(session, child.id, [_alloc(maple, child.amount_cents)])


def test_split_portions_reconcile_and_settle_each_building(session):
    _charge(session, "maple-court", -30000)
    _charge(session, "oak-plaza", -60000)
    dep = _deposit(session, 90000)
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")

    deposit_split.split_deposit(session, dep.id, [_alloc(maple, 30000), _alloc(oak, 60000)])

    detail = reconcile.load_run_detail(
        session, reconcile.compute_and_persist_run(session, WIN_START, WIN_END).id
    )
    by = {e.name: e for e in detail.entities}
    assert by["Maple Court"].reimbursements_cents == 30000 and by["Maple Court"].closing_cents == 0
    assert by["Oak Plaza"].reimbursements_cents == 60000 and by["Oak Plaza"].closing_cents == 0


# ─── Undo ───────────────────────────────────────────────────────────────────────


def test_unsplit_restores_the_deposit_to_the_queue(session):
    dep = _deposit(session, 60000)
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")
    snap = deposit_split.split_deposit(session, dep.id, [_alloc(maple, 20000), _alloc(oak, 40000)])

    assert deposit_split.unsplit_deposit(session, snap.id) is True
    assert session.query(Transaction).filter(Transaction.deposit_split_id.isnot(None)).count() == 0
    assert session.get(DepositSplit, snap.id) is None
    queue = reconcile.unmatched_deposits(session)  # back on Needs-Review, in the queue
    assert len(queue) == 1 and queue[0].amount_cents == 60000


# ─── Oldest-first suggestion ─────────────────────────────────────────────────────


def test_suggest_allocates_oldest_outstanding_first(session):
    _charge(session, "maple-court", -40000, posted=date(2026, 2, 1))  # older
    _charge(session, "oak-plaza", -40000, posted=date(2026, 5, 1))  # newer
    dep = _deposit(session, 50000)

    sug = deposit_split.suggest_allocation(session, dep.id)
    assert [(a.name, a.suggested_cents) for a in sug.allocations] == [
        ("Maple Court", 40000),  # oldest fully covered first
        ("Oak Plaza", 10000),  # remainder to the next
    ]
    assert sug.unallocated_cents == 0


def test_suggest_reports_unallocated_when_deposit_exceeds_outstanding(session):
    _charge(session, "maple-court", -30000, posted=date(2026, 2, 1))
    dep = _deposit(session, 50000)

    sug = deposit_split.suggest_allocation(session, dep.id)
    assert [(a.name, a.suggested_cents) for a in sug.allocations] == [("Maple Court", 30000)]
    assert sug.unallocated_cents == 20000  # 200 left for the operator to place


# ─── Listing + endpoint round-trip ──────────────────────────────────────────────


def test_split_endpoints_create_list_and_undo(session):
    from app.reconcile_api import (
        SplitAllocationIn,
        SplitCreate,
        create_deposit_split,
        delete_deposit_split,
        list_deposit_splits,
    )

    dep = _deposit(session, 50000)
    maple, oak = _cc(session, "maple-court"), _cc(session, "oak-plaza")
    out = create_deposit_split(
        dep.id,
        SplitCreate(
            allocations=[
                SplitAllocationIn(cost_center_id=maple.id, amount_cents=20000),
                SplitAllocationIn(cost_center_id=oak.id, amount_cents=30000),
            ]
        ),
        session,
    )
    assert out.amount_cents == 50000 and len(out.allocations) == 2

    listed = list_deposit_splits(session)
    assert len(listed) == 1 and listed[0].id == out.id

    delete_deposit_split(out.id, session)
    assert list_deposit_splits(session) == []
    assert len(reconcile.unmatched_deposits(session)) == 1  # deposit restored
