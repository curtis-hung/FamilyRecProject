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
    # Balance over time: 0 the day before the first counted charge, then each
    # day it changed, ending today at the current tally (the Feb charge predates
    # the reconciliation start, so it's not part of the series).
    assert [(p.date, p.cents) for p in d.cumulative] == [
        (date(2026, 3, 9), 0),
        (date(2026, 3, 10), -20000),
        (date(2026, 3, 20), -15000),
        (TODAY, -15000),
    ]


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


# ─── Chunk C2: per-building red-flag threshold (§10 2.9) ────────────────────────


def test_tally_flagged_rule():
    from app.dashboards import tally_flagged

    assert tally_flagged(-50000, None) is False  # no threshold set → never flagged
    assert tally_flagged(-50000, 40000) is True  # owed $500 > threshold $400
    assert tally_flagged(-30000, 40000) is False  # owed $300 within threshold
    assert tally_flagged(0, 40000) is False  # settled
    assert tally_flagged(10000, 40000) is True  # overpaid → flag


def test_business_tally_threshold_flags_summary_and_detail(session):
    b1 = session.query(CostCenter).filter_by(slug="building-1").one()
    _txn(session, "building-1", -60000, date(2026, 4, 1))  # a $600 charge → owed $600
    session.commit()

    by_id = {e.cost_center_id: e for e in dashboards.entity_summaries(session, TODAY)}
    assert by_id[b1.id].tally_flagged is False  # no threshold yet
    assert by_id[b1.id].tally_threshold_cents is None

    b1.tally_threshold_cents = 50000  # $500 < owed $600 → flagged
    session.commit()
    by_id = {e.cost_center_id: e for e in dashboards.entity_summaries(session, TODAY)}
    assert by_id[b1.id].tally_flagged is True and by_id[b1.id].tally_threshold_cents == 50000
    d = dashboards.entity_detail(session, b1.id, TODAY)
    assert d.tally_flagged is True and d.tally_threshold_cents == 50000

    b1.tally_threshold_cents = 70000  # raise above owed → not flagged
    session.commit()
    assert dashboards.entity_detail(session, b1.id, TODAY).tally_flagged is False


def test_dock_tally_alerts(session):
    from app import dock

    b1 = session.query(CostCenter).filter_by(slug="building-1").one()
    _txn(session, "building-1", -60000, date(2026, 4, 1))
    b1.tally_threshold_cents = 50000
    session.commit()
    alerts = dock.tally_alerts(session, TODAY)
    assert len(alerts) == 1
    assert alerts[0].cost_center_id == b1.id and alerts[0].tally_cents == -60000


def test_cost_center_threshold_patch_set_clear_and_omit(session):
    from app.cost_centers_api import CostCenterPatch, patch_cost_center

    b1 = session.query(CostCenter).filter_by(slug="building-1").one()
    assert patch_cost_center(b1.id, CostCenterPatch(tally_threshold_cents=50000), session).tally_threshold_cents == 50000
    # An unrelated patch leaves the threshold untouched…
    assert patch_cost_center(b1.id, CostCenterPatch(notes="hi"), session).tally_threshold_cents == 50000
    # …but explicitly passing None clears it.
    assert patch_cost_center(b1.id, CostCenterPatch(tally_threshold_cents=None), session).tally_threshold_cents is None


def test_update_reconciliation_start_date_rescopes_building_tally(session):
    # Reproduces the real-data symptom: a building whose charges predate the
    # reconciliation start date reads $0 in the dashboard tally; moving the start
    # date earlier pulls them in.
    from app.settings_api import (
        ReconciliationStartDateUpdate,
        setup_status,
        update_reconciliation_start_date,
    )

    _txn(session, "building-1", -50000, date(2026, 1, 15))  # before the 2026-03-01 start
    before = {e.name: e for e in dashboards.entity_summaries(session, today=TODAY)}
    assert before["Building 1"].headline_cents == 0  # excluded → $0 (the bug the user hit)

    out = update_reconciliation_start_date(
        ReconciliationStartDateUpdate(reconciliation_start_date=date(2026, 1, 1)), session
    )
    assert out.reconciliation_start_date == date(2026, 1, 1)
    assert out.completed is False  # changing the date must not flip the setup flag

    after = {e.name: e for e in dashboards.entity_summaries(session, today=TODAY)}
    assert after["Building 1"].headline_cents == -50000  # now counted
    assert setup_status(session).reconciliation_start_date == date(2026, 1, 1)


def test_entity_detail_custom_range_scopes_personal_spend_and_recent(session):
    _txn(session, "curtis", -10000, date(2026, 2, 10), cat_slug="groceries")
    _txn(session, "curtis", -20000, date(2026, 5, 10), cat_slug="travel")

    d = dashboards.entity_detail(
        session, _cc(session, "curtis"), today=TODAY,
        range_start=date(2026, 2, 1), range_end=date(2026, 2, 28),
    )
    assert d.custom_window is not None
    assert d.custom_window.total_cents == 10000  # only the Feb charge
    assert [c.name for c in d.custom_window.by_category] == ["Groceries"]
    assert [r.posted_date for r in d.recent] == [date(2026, 2, 10)]  # recent scoped too


def test_entity_detail_custom_range_business_scopes_recent_not_tally(session):
    _txn(session, "building-1", -30000, date(2026, 2, 10))  # before recon start (2026-03-01)
    _txn(session, "building-1", -40000, date(2026, 5, 10))

    d = dashboards.entity_detail(
        session, _cc(session, "building-1"), today=TODAY,
        range_start=date(2026, 5, 1), range_end=date(2026, 5, 31),
    )
    assert d.custom_window is None  # business has no spend-by-category
    assert [r.posted_date for r in d.recent] == [date(2026, 5, 10)]  # recent scoped to May
    assert d.tally_cents == -40000  # tally still since recon start, unaffected by the range


def test_get_dashboard_endpoint_accepts_range(session):
    from app.dashboards_api import get_dashboard

    _txn(session, "curtis", -10000, date(2026, 2, 10), cat_slug="groceries")
    _txn(session, "curtis", -20000, date(2026, 5, 10), cat_slug="travel")
    out = get_dashboard(
        _cc(session, "curtis"), range_start=date(2026, 2, 1), range_end=date(2026, 2, 28), s=session
    )
    assert out.custom_window is not None and out.custom_window.total_cents == 10000
    assert len(out.recent) == 1
