"""Per-entity dashboard aggregation tests (slice 1A.11).

Covers the DoD: business running tally = signed sum since reconciliation_start_date;
personal spend-by-category over rolling windows; plus the sparkline and recent list.
`today` is injected for determinism.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import dashboards
from app.models import Account, Base, Category, CostCenter, Setting, Transaction
from app.settings_api import RECONCILIATION_START_DATE_KEY

TODAY = date(2026, 6, 21)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", sort_order=10))
    s.add(Category(name="Travel", slug="travel", sort_order=20))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    s.add(CostCenter(name="Building 1", slug="building-1", kind="business"))
    s.add(Account(kind="credit_card", display_name="BofA", bank="bofa", last4="1234"))
    s.add(Setting(key=RECONCILIATION_START_DATE_KEY, value="2026-03-01"))
    s.commit()
    return s


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


_n = [0]


def _txn(s, cc_slug, amount, posted, cat_slug="groceries"):
    _n[0] += 1
    t = Transaction(
        account_id=s.query(Account).first().id,
        posted_date=posted,
        transaction_date=posted,
        amount_cents=amount,
        currency="USD",
        description_raw="X",
        description_normalized="x",
        merchant="X",
        category_id=_cat(s, cat_slug),
        cost_center_id=_cc(s, cc_slug),
        category_flag="green",
        entity_flag="green",
        categorizer_source="manual_user",
        entity_source="manual_user",
        source="csv_credit_card",
        dedupe_key=f"k{_n[0]}",
    )
    s.add(t)
    s.flush()
    return t


def test_business_tally_excludes_pre_reconciliation(session):
    _txn(session, "building-1", -10000, date(2026, 2, 15))  # before recon → excluded
    _txn(session, "building-1", -20000, date(2026, 3, 10))  # after → counts
    _txn(session, "building-1", 5000, date(2026, 3, 20))  # reimbursement → counts (+)
    d = dashboards.entity_detail(session, _cc(session, "building-1"), today=TODAY)
    assert d.kind == "business"
    assert d.tally_cents == -15000  # -20000 + 5000 (the Feb charge is excluded)
    assert d.cumulative  # sparkline present
    assert d.cumulative[-1].cents == -15000  # ends at the current tally


def test_personal_spend_by_category_and_windows(session):
    _txn(session, "curtis", -1000, date(2026, 6, 10), "groceries")  # in 30d
    _txn(session, "curtis", -500, date(2026, 6, 1), "travel")  # in 30d
    _txn(session, "curtis", -2000, date(2026, 1, 1), "groceries")  # only in 1y / All
    _txn(session, "curtis", 300, date(2026, 6, 12), "groceries")  # a credit → not "spend"
    d = dashboards.entity_detail(session, _cc(session, "curtis"), today=TODAY)
    assert d.kind == "personal"
    win = {w.days: w for w in d.windows}
    # 30-day window: groceries 1000 (credit ignored), travel 500
    assert win[30].total_cents == 1500
    by30 = {c.name: c.spend_cents for c in win[30].by_category}
    assert by30 == {"Groceries": 1000, "Travel": 500}
    # All-time: groceries 3000, travel 500
    by_all = {c.name: c.spend_cents for c in win[0].by_category}
    assert by_all == {"Groceries": 3000, "Travel": 500}
    assert win[0].total_cents == 3500


def test_summary_headlines_by_kind(session):
    _txn(session, "building-1", -20000, date(2026, 3, 10))
    _txn(session, "curtis", -1000, date(2026, 6, 10))
    summaries = {x.name: x for x in dashboards.entity_summaries(session, today=TODAY)}
    assert "Unassigned-Personal" not in summaries  # sentinels excluded
    assert summaries["Building 1"].headline_cents == -20000  # signed tally since recon
    assert summaries["Curtis"].headline_cents == 1000  # total spend (out), positive magnitude


def test_recent_transactions_all_time_newest_first(session):
    # Recent activity now returns every transaction (newest first, capped at 200);
    # the dashboard's window selector filters it client-side, so both rows appear.
    _txn(session, "curtis", -1000, date(2026, 6, 10))
    _txn(session, "curtis", -2000, date(2026, 1, 1))
    d = dashboards.entity_detail(session, _cc(session, "curtis"), today=TODAY)
    assert [r.posted_date for r in d.recent] == [date(2026, 6, 10), date(2026, 1, 1)]


def test_detail_none_for_sentinel(session):
    assert dashboards.entity_detail(session, _cc(session, "unassigned-personal"), today=TODAY) is None
