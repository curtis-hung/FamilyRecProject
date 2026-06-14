"""Flag-dock tests (slice 1A.10): coverage-aware overdue detection, snooze,
entity grouping, and the rule-preview ("test against last 50") endpoint."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import dock
from app.models import (
    Account,
    Base,
    CategorizationObject,
    Category,
    CostCenter,
    DockSnooze,
    SourceFile,
    Transaction,
)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Utilities", slug="utilities", sort_order=10))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Building 1", slug="building-1", kind="business"))
    s.add(Account(kind="credit_card", display_name="BofA", bank="bofa", last4="1234"))
    s.commit()
    return s


def _acct(s):
    return s.query(Account).first().id


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


_counter = [0]


def _recurring(s, **kw) -> CategorizationObject:
    defaults = dict(
        kind="recurring_expectation",
        name="PG&E electric",
        vendor_mode="substring",
        vendor_pattern="pg&e",
        frequency="monthly",
        tolerance_days=7,
        is_active=True,
    )
    defaults.update(kw)
    r = CategorizationObject(**defaults)
    s.add(r)
    s.flush()
    return r


def _txn(s, posted: date, *, ref_id=None, cflag="green", eflag="green", cc_slug="building-1") -> Transaction:
    _counter[0] += 1
    t = Transaction(
        account_id=_acct(s),
        posted_date=posted,
        transaction_date=posted,
        amount_cents=-21000,
        currency="USD",
        description_raw="PG&E",
        description_normalized="pg&e",
        merchant="PG&E",
        category_id=_cat(s, "utilities"),
        cost_center_id=_cc(s, cc_slug),
        category_flag=cflag,
        entity_flag=eflag,
        categorizer_source="recurring_expectation" if ref_id else "sentinel",
        categorizer_ref_id=ref_id,
        entity_source="sentinel",
        source="csv_credit_card",
        dedupe_key=f"k{_counter[0]}",
    )
    s.add(t)
    s.flush()
    return t


def _coverage(s, start: date, end: date, account_id=None):
    s.add(
        SourceFile(
            account_id=account_id or _acct(s),
            filename="s.csv",
            sha256=f"sha{_counter[0]}",
            coverage_start=start,
            coverage_end=end,
            row_count=1,
        )
    )
    s.flush()


# ─── Overdue detection ──────────────────────────────────────────────────────────


def test_overdue_when_window_covered_but_charge_missing(session):
    r = _recurring(session)
    for d in (date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 4, 30))  # data through April

    items = dock.overdue_recurring(session, today=date(2026, 5, 1))
    assert len(items) == 1
    it = items[0]
    assert it.rule_id == r.id
    assert it.last_seen == date(2026, 3, 10)
    assert it.expected_date == date(2026, 4, 10)  # projected one month past last seen
    assert it.is_snoozed is False


def test_not_overdue_when_window_not_yet_imported(session):
    r = _recurring(session)
    for d in (date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 4, 5))  # window [Apr3..Apr17] not fully covered

    assert dock.overdue_recurring(session, today=date(2026, 5, 1)) == []


def test_not_overdue_when_bill_keeps_appearing(session):
    r = _recurring(session)
    for d in (date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10), date(2026, 4, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 4, 30))  # next window (May) not covered yet

    assert dock.overdue_recurring(session, today=date(2026, 5, 1)) == []


def test_never_seen_is_not_overdue(session):
    _recurring(session)  # no matching transactions tagged to it
    _coverage(session, date(2026, 1, 1), date(2026, 12, 31))
    assert dock.overdue_recurring(session, today=date(2026, 6, 1)) == []


def test_custom_frequency_is_skipped(session):
    r = _recurring(session, frequency="custom")
    for d in (date(2026, 1, 10), date(2026, 2, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 6, 30))
    assert dock.overdue_recurring(session, today=date(2026, 7, 1)) == []


def test_snooze_marks_item_and_expires(session):
    r = _recurring(session)
    for d in (date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 4, 30))

    # Snooze into the future → marked snoozed.
    session.add(DockSnooze(entry_key=f"recurring:{r.id}", snoozed_until=date(2026, 6, 1)))
    session.flush()
    items = dock.overdue_recurring(session, today=date(2026, 5, 1))
    assert items[0].is_snoozed is True

    # An expired snooze (in the past) → active again.
    items = dock.overdue_recurring(session, today=date(2026, 6, 2))
    assert items[0].is_snoozed is False


def test_coverage_respects_expected_card(session):
    # The bill is expected on a *second* card that has no coverage → can't judge.
    other = Account(kind="credit_card", display_name="Amex", bank="bofa", last4="9999")
    session.add(other)
    session.flush()
    r = _recurring(session, expected_card_id=other.id)
    for d in (date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10)):
        _txn(session, d, ref_id=r.id)
    _coverage(session, date(2026, 1, 1), date(2026, 4, 30))  # coverage on the default card only

    # No coverage for the expected card → not judged overdue.
    assert dock.overdue_recurring(session, today=date(2026, 5, 1)) == []


# ─── Entity grouping ────────────────────────────────────────────────────────────


def test_entity_groups_counts_red_and_yellow(session):
    _txn(session, date(2026, 1, 1), cflag="red", eflag="green", cc_slug="building-1")
    _txn(session, date(2026, 1, 2), cflag="green", eflag="yellow", cc_slug="building-1")
    _txn(session, date(2026, 1, 3), cflag="green", eflag="green", cc_slug="building-1")  # green skipped
    groups = dock.entity_groups(session)
    assert len(groups) == 1
    g = groups[0]
    assert g.name == "Building 1" and g.red == 1 and g.yellow == 1


# ─── Rule preview ───────────────────────────────────────────────────────────────


def test_rule_preview_counts_matches(session):
    from app.rules_api import RulePreviewBody, preview_rule

    _txn(session, date(2026, 1, 10))  # merchant "PG&E", desc "PG&E"
    _txn(session, date(2026, 1, 11))
    # a non-matching row
    t = _txn(session, date(2026, 1, 12))
    t.description_raw = "WHOLE FOODS"
    t.merchant = "WHOLE FOODS"
    session.flush()

    res = preview_rule(RulePreviewBody(vendor_mode="substring", vendor_pattern="pg&e"), session)
    assert res.checked == 3
    assert res.matched == 2
    assert all("PG&E".lower() in (smp.merchant or "").lower() for smp in res.samples)


def test_rule_preview_invalid_regex_returns_error(session):
    from app.rules_api import RulePreviewBody, preview_rule

    _txn(session, date(2026, 1, 10))
    res = preview_rule(RulePreviewBody(vendor_mode="regex", vendor_pattern="["), session)
    assert res.matched == 0 and res.error is not None
