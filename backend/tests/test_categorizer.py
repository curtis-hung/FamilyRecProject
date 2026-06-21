"""Cascade categorizer tests (slice 1A.5): matching, precedence, ingest
auto-tagging, and re-categorization preserving manual edits."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import categorizer
from app.ingest.service import run_ingest
from app.models import (
    Account,
    Base,
    CategorizationObject,
    Category,
    CostCenter,
    LearnedVendorMap,
    Transaction,
)
from app.transactions_api import OverrideBody, override_transaction, recategorize

SAMPLE = """Posted Date,Reference Number,Payee,Address,Amount
04/12/2026,R1,WHOLE FOODS MKT,SAN FRANCISCO CA US,-82.34
04/13/2026,R2,PG&E,OAKLAND CA US,-210.00
04/14/2026,R3,STARBUCKS,SEATTLE WA US,-6.50
"""
MAPPING = {
    "transaction_date": "Posted Date",
    "posted_date": "Posted Date",
    "amount": "Amount",
    "description": ["Payee", "Address"],
    "reference": "Reference Number",
}


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", sort_order=10))
    s.add(Category(name="Utilities", slug="utilities", sort_order=20))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Joint", slug="joint", kind="personal"))
    s.add(CostCenter(name="Building 1", slug="building-1", kind="business"))
    s.add(Account(kind="credit_card", display_name="BofA", bank="bofa", last4="1234"))
    s.add(Account(kind="credit_card", display_name="Amex", bank="bofa", last4="9999"))
    s.commit()
    return s


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


def _acct(s, last4):
    return s.query(Account).filter_by(last4=last4).first().id


def add_rule(s, **kw) -> CategorizationObject:
    defaults = dict(
        kind="one_off_rule",
        name="rule",
        vendor_mode="substring",
        priority=0,
        is_active=True,
    )
    defaults.update(kw)
    r = CategorizationObject(**defaults)
    s.add(r)
    s.flush()
    return r


def facts(s, **kw):
    base = dict(
        merchant=None,
        description_raw="WHOLE FOODS MKT SAN FRANCISCO CA US",
        description_normalized="whole foods mkt san francisco ca us",
        amount_cents=-8234,
        account_id=_acct(s, "1234"),
    )
    base.update(kw)
    return categorizer.TxnFacts(**base)


def run(s, f):
    return categorizer.categorize(
        f, categorizer.load_rules(s), categorizer.load_learned_map(s), categorizer.load_sentinels(s)
    )


# ─── Matching ──────────────────────────────────────────────────────────────────


def test_substring_match_sets_green(session):
    add_rule(session, vendor_pattern="whole foods", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    res = run(session, facts(session))
    assert res.categorizer_source == "one_off_rule"
    assert res.category_id == _cat(session, "groceries")
    assert res.cost_center_id == _cc(session, "joint")
    assert res.category_flag == "green" and res.entity_flag == "green"


def test_no_match_falls_to_sentinels(session):
    add_rule(session, vendor_pattern="costco", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    res = run(session, facts(session))
    assert res.categorizer_source == "sentinel"
    assert res.category_flag == "red"  # Uncategorized
    assert res.entity_flag == "yellow"  # Unassigned-Personal


def test_regex_and_exact(session):
    add_rule(session, vendor_mode="regex", vendor_pattern=r"WHOLE\s+FOODS", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    assert run(session, facts(session)).categorizer_source == "one_off_rule"

    s2 = session
    add_rule(s2, vendor_mode="exact", vendor_pattern="STARBUCKS", category_id=_cat(s2, "groceries"), cost_center_id=_cc(s2, "joint"))
    f = facts(s2, merchant="STARBUCKS", description_raw="STARBUCKS SEATTLE WA US")
    assert run(s2, f).categorizer_source == "one_off_rule"


def test_amount_range_matches_on_magnitude(session):
    add_rule(session, vendor_pattern="whole foods", amount_min_cents=8000, amount_max_cents=9000, category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    assert run(session, facts(session, amount_cents=-8234)).categorizer_source == "one_off_rule"
    assert run(session, facts(session, amount_cents=-200)).categorizer_source == "sentinel"


def test_account_constraint(session):
    add_rule(session, vendor_pattern="whole foods", account_ids=json.dumps([_acct(session, "9999")]), category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    assert run(session, facts(session, account_id=_acct(session, "1234"))).categorizer_source == "sentinel"
    assert run(session, facts(session, account_id=_acct(session, "9999"))).categorizer_source == "one_off_rule"


# ─── Single-axis rules ─────────────────────────────────────────────────────────


def test_category_only_rule_leaves_entity_to_sentinel(session):
    add_rule(session, vendor_pattern="whole foods", category_id=_cat(session, "groceries"))  # no cost center
    res = run(session, facts(session))
    assert res.categorizer_source == "one_off_rule"
    assert res.category_id == _cat(session, "groceries") and res.category_flag == "green"
    # entity axis untouched → sentinel (Unassigned-Personal, yellow)
    assert res.entity_source == "sentinel" and res.entity_flag == "yellow"


def test_cost_center_only_rule_leaves_category_to_sentinel(session):
    add_rule(session, vendor_pattern="whole foods", cost_center_id=_cc(session, "joint"))  # no category
    res = run(session, facts(session))
    assert res.entity_source == "one_off_rule"
    assert res.cost_center_id == _cc(session, "joint") and res.entity_flag == "green"
    assert res.categorizer_source == "sentinel" and res.category_flag == "red"  # Uncategorized


def test_two_single_axis_rules_combine_on_one_row(session):
    add_rule(session, name="cat", vendor_pattern="whole foods", category_id=_cat(session, "groceries"))
    add_rule(session, name="cc", vendor_pattern="whole foods", cost_center_id=_cc(session, "joint"))
    res = run(session, facts(session))
    assert res.category_id == _cat(session, "groceries") and res.category_flag == "green"
    assert res.cost_center_id == _cc(session, "joint") and res.entity_flag == "green"


# ─── Card default (entity layer 4) ─────────────────────────────────────────────


def test_card_default_fills_entity_when_no_rule(session):
    f = categorizer.TxnFacts(
        merchant="STARBUCKS",
        description_raw="STARBUCKS SEATTLE WA US",
        description_normalized="starbucks seattle wa us",
        amount_cents=-650,
        account_id=_acct(session, "1234"),
        default_cost_center_id=_cc(session, "joint"),
    )
    res = run(session, f)
    assert res.entity_source == "card_default"
    assert res.cost_center_id == _cc(session, "joint")
    assert res.entity_flag == "yellow"  # soft prior, always reviewable


def test_rule_beats_card_default(session):
    add_rule(session, vendor_pattern="whole foods", cost_center_id=_cc(session, "building-1"))
    f = facts(session, default_cost_center_id=_cc(session, "joint"))
    res = run(session, f)
    assert res.entity_source == "one_off_rule"
    assert res.cost_center_id == _cc(session, "building-1")  # rule wins over default


# ─── Precedence (§3.5) ─────────────────────────────────────────────────────────


def test_recurring_beats_one_off(session):
    add_rule(session, kind="one_off_rule", name="oneoff", vendor_pattern="whole foods", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    add_rule(session, kind="recurring_expectation", name="recur", vendor_pattern="whole foods", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "building-1"))
    res = run(session, facts(session))
    assert res.categorizer_source == "recurring_expectation"
    assert res.category_id == _cat(session, "utilities")


def test_narrowest_amount_range_wins(session):
    add_rule(session, name="wide", vendor_pattern="whole foods", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    add_rule(session, name="narrow", vendor_pattern="whole foods", amount_min_cents=8000, amount_max_cents=8500, category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "building-1"))
    res = run(session, facts(session))
    assert res.category_id == _cat(session, "utilities")  # the narrow rule


def test_true_tie_is_a_conflict_yellow_with_event(session):
    add_rule(session, name="a", vendor_pattern="whole foods", category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "joint"))
    add_rule(session, name="b", vendor_pattern="foods", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "building-1"))
    res = run(session, facts(session))
    assert res.category_flag == "yellow"
    assert any(kind == "rule_conflict" for kind, _ in res.events)


def test_expected_card_mismatch_is_yellow_on_entity(session):
    add_rule(
        session,
        kind="recurring_expectation",
        name="pge",
        vendor_pattern="pg&e",
        expected_card_id=_acct(session, "9999"),
        category_id=_cat(session, "utilities"),
        cost_center_id=_cc(session, "building-1"),
    )
    f = facts(session, description_raw="PG&E OAKLAND CA US", account_id=_acct(session, "1234"))
    res = run(session, f)
    assert res.category_flag == "green"
    assert res.entity_flag == "yellow"  # matched on an unexpected card


# ─── Learned vendor map (cascade layer 3) ──────────────────────────────────────


def _learn(s, merchant_norm, slug, n=1):
    s.add(LearnedVendorMap(merchant_normalized=merchant_norm, category_id=_cat(s, slug), occurrence_count=n))
    s.flush()


def test_learned_map_applies_after_rules_yellow_at_first(session):
    _learn(session, "whole foods mkt", "groceries", n=1)
    res = run(session, facts(session, merchant="WHOLE FOODS MKT"))
    assert res.categorizer_source == "learned_vendor_map"
    assert res.category_id == _cat(session, "groceries")
    assert res.category_flag == "yellow"  # one confirmation → tentative


def test_learned_map_green_after_repetition(session):
    _learn(session, "whole foods mkt", "groceries", n=3)
    res = run(session, facts(session, merchant="WHOLE FOODS MKT"))
    assert res.category_flag == "green"


def test_rule_beats_learned_map(session):
    _learn(session, "whole foods mkt", "groceries", n=5)
    add_rule(session, vendor_pattern="whole foods", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "joint"))
    res = run(session, facts(session, merchant="WHOLE FOODS MKT"))
    assert res.categorizer_source == "one_off_rule"
    assert res.category_id == _cat(session, "utilities")


def test_bulk_category_on_same_merchant_learns_once(session):
    from app.transactions_api import BulkOverrideBody, bulk_override

    acct = session.query(Account).filter_by(last4="1234").first()
    csv = (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "04/10/2026,R1,WHOLE FOODS MKT,SF CA US,-10.00\n"
        "04/11/2026,R2,WHOLE FOODS MKT,SF CA US,-20.00\n"
        "04/12/2026,R3,WHOLE FOODS MKT,SF CA US,-30.00\n"
    )
    run_ingest(session, acct, "s.csv", csv, MAPPING)
    ids = [t.id for t in session.query(Transaction).all()]
    # Bulk-applying the same category to three same-merchant rows must not blow
    # up on the learned-map UNIQUE constraint; it learns once, count = 3.
    bulk_override(BulkOverrideBody(ids=ids, category_id=_cat(session, "groceries")), session)
    rows = session.query(LearnedVendorMap).filter_by(merchant_normalized="whole foods mkt").all()
    assert len(rows) == 1
    assert rows[0].occurrence_count == 3


def test_confirming_one_propagates_to_other_same_merchant_rows(session):
    from app.transactions_api import OverrideBody, override_transaction

    acct = session.query(Account).filter_by(last4="1234").first()
    csv = (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "04/10/2026,R1,WHOLE FOODS MKT,SF CA US,-10.00\n"
        "04/11/2026,R2,WHOLE FOODS MKT,SF CA US,-20.00\n"
        "04/12/2026,R3,WHOLE FOODS MKT,SF CA US,-30.00\n"
    )
    run_ingest(session, acct, "s.csv", csv, MAPPING)
    txns = session.query(Transaction).order_by(Transaction.posted_date).all()

    # Confirm ONE row → Groceries. No re-import, no manual rerun.
    override_transaction(txns[0].id, OverrideBody(category_id=_cat(session, "groceries")), session)

    # The other same-merchant rows update immediately via the learned map.
    for o in txns[1:]:
        refreshed = session.get(Transaction, o.id)
        assert refreshed.category_id == _cat(session, "groceries")
        assert refreshed.categorizer_source == "learned_vendor_map"
        assert refreshed.category_flag == "yellow"  # learned, tentative
    # The confirmed row stays the authoritative manual one.
    first = session.get(Transaction, txns[0].id)
    assert first.categorizer_source == "manual_user" and first.category_flag == "green"


def test_reorder_rules_sets_display_order(session):
    from app.rules_api import ReorderBody, list_rules, reorder_rules

    a = add_rule(session, name="A", vendor_pattern="a", category_id=_cat(session, "groceries"))
    b = add_rule(session, name="B", vendor_pattern="b", category_id=_cat(session, "groceries"))
    c = add_rule(session, name="C", vendor_pattern="c", category_id=_cat(session, "groceries"))
    # Default display order is by id (a, b, c). Reorder to c, a, b.
    out = reorder_rules(ReorderBody(ids=[c.id, a.id, b.id]), session)
    assert [r.id for r in out] == [c.id, a.id, b.id]
    assert [r.id for r in list_rules(None, session)] == [c.id, a.id, b.id]
    # Reordering is display-only — it must not touch matching precedence (priority).
    assert all(s.priority == 0 for s in (session.get(type(a), a.id),))


def test_bulk_confirm_category_only_is_independent_of_cost_center(session):
    # The Uber case: same category, but the cost center may differ per ride.
    # "Confirm category" across the batch must lock the category (and learn it)
    # while leaving each row's cost center exactly as it was.
    from app.transactions_api import BulkConfirmBody, confirm_bulk

    acct = session.query(Account).filter_by(last4="1234").first()
    acct.default_cost_center_id = _cc(session, "joint")  # entity will be a card-default guess
    _learn(session, "uber trip", "groceries", n=1)  # category inferred (yellow)
    session.flush()
    csv = (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "04/10/2026,R1,UBER TRIP,SF CA US,-10.00\n"
        "04/11/2026,R2,UBER TRIP,SF CA US,-20.00\n"
    )
    run_ingest(session, acct, "s.csv", csv, MAPPING)
    rows = session.query(Transaction).all()
    for r in rows:
        assert r.categorizer_source == "learned_vendor_map" and r.category_flag == "yellow"
        assert r.entity_source == "card_default" and r.entity_flag == "yellow"

    res = confirm_bulk(BulkConfirmBody(ids=[r.id for r in rows], category=True, cost_center=False), session)
    assert res.updated == 2
    for r in session.query(Transaction).all():
        assert r.categorizer_source == "manual_user" and r.category_flag == "green"  # category locked
        assert r.entity_source == "card_default" and r.entity_flag == "yellow"  # cost center untouched

    # Category was learned (count climbed); the cost center was never learned.
    lm = session.query(LearnedVendorMap).filter_by(merchant_normalized="uber trip").first()
    assert lm.occurrence_count >= 2


def test_confirm_resolves_an_inferred_yellow_row(session):
    from app.transactions_api import ConfirmBody, confirm_transaction, override_transaction
    from app.transactions_api import OverrideBody

    # Learn Whole Foods → Groceries (1 confirmation) so a fresh row infers it (yellow).
    _learn(session, "whole foods mkt", "groceries", n=1)
    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "s.csv", "Posted Date,Reference Number,Payee,Address,Amount\n04/12/2026,R1,WHOLE FOODS MKT,SF CA US,-82.34\n", MAPPING)
    t = session.query(Transaction).first()
    assert t.category_flag == "yellow" and t.categorizer_source == "learned_vendor_map"

    # Set the cost center (entity green) — row is still yellow because category is inferred.
    out = override_transaction(t.id, OverrideBody(cost_center_id=_cc(session, "joint")), session).transaction
    assert out.flag_color_effective == "yellow"

    # Confirm → the inferred category is accepted (green), row resolves.
    confirm_transaction(t.id, ConfirmBody(), session)
    refreshed = session.get(Transaction, t.id)
    assert refreshed.category_flag == "green" and refreshed.categorizer_source == "manual_user"
    assert refreshed.entity_flag == "green"


def test_confirming_category_teaches_and_next_import_uses_it(session):
    from app.transactions_api import OverrideBody, override_transaction

    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "a.csv", "Posted Date,Reference Number,Payee,Address,Amount\n04/12/2026,R1,WHOLE FOODS MKT,SF CA US,-82.34\n", MAPPING)
    t = session.query(Transaction).first()
    override_transaction(t.id, OverrideBody(category_id=_cat(session, "groceries")), session)

    lm = session.query(LearnedVendorMap).filter_by(merchant_normalized="whole foods mkt").first()
    assert lm is not None and lm.category_id == _cat(session, "groceries")

    # A later import of the same merchant auto-tags from the learned map.
    run_ingest(session, acct, "b.csv", "Posted Date,Reference Number,Payee,Address,Amount\n05/01/2026,R2,WHOLE FOODS MKT,SF CA US,-50.00\n", MAPPING)
    t2 = session.query(Transaction).order_by(Transaction.posted_date.desc()).first()
    assert t2.categorizer_source == "learned_vendor_map"
    assert t2.category_id == _cat(session, "groceries")
    assert t2.category_flag == "yellow"


def test_learned_map_api_list_patch_delete_reapplies(session):
    from app.learned_map_api import LearnedMapPatch, delete_learned, list_learned, patch_learned

    acct = session.query(Account).filter_by(last4="1234").first()
    _learn(session, "whole foods mkt", "groceries", n=1)
    run_ingest(session, acct, "s.csv", "Posted Date,Reference Number,Payee,Address,Amount\n04/12/2026,R1,WHOLE FOODS MKT,SF CA US,-82.34\n", MAPPING)
    t = session.query(Transaction).first()
    assert t.categorizer_source == "learned_vendor_map"

    entry = [e for e in list_learned(session) if e.merchant_normalized == "whole foods mkt"][0]
    assert entry.category_name == "Groceries" and entry.match_count == 1 and entry.flag == "yellow"

    # Re-point the learned category → the tagged transaction updates immediately.
    patch_learned(entry.id, LearnedMapPatch(category_id=_cat(session, "utilities")), session)
    assert session.get(Transaction, t.id).category_id == _cat(session, "utilities")

    # Forget it → the transaction falls back (no rule → sentinel).
    delete_learned(entry.id, session)
    assert session.get(Transaction, t.id).categorizer_source == "sentinel"
    assert session.query(LearnedVendorMap).count() == 0


# ─── Ingest + recategorize ─────────────────────────────────────────────────────


def test_ingest_auto_tags_via_rules(session):
    add_rule(session, vendor_pattern="pg&e", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "building-1"))
    session.commit()
    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "s.csv", SAMPLE, MAPPING)
    pge = session.query(Transaction).filter(Transaction.description_raw.like("%PG&E%")).first()
    assert pge.categorizer_source == "one_off_rule"
    assert pge.category_id == _cat(session, "utilities")
    assert pge.category_flag == "green"
    # the other two rows matched nothing → sentinel
    wf = session.query(Transaction).filter(Transaction.description_raw.like("%WHOLE FOODS%")).first()
    assert wf.categorizer_source == "sentinel"


def test_recategorize_preserves_manual_and_tags_the_rest(session):
    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "s.csv", SAMPLE, MAPPING)
    session.commit()

    # Manually categorize Whole Foods, then add a rule and re-run.
    wf = session.query(Transaction).filter(Transaction.description_raw.like("%WHOLE FOODS%")).first()
    override_transaction(wf.id, OverrideBody(category_id=_cat(session, "groceries")), session)

    add_rule(session, name="wf-rule", vendor_pattern="whole foods", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "joint"))
    add_rule(session, name="pge-rule", vendor_pattern="pg&e", category_id=_cat(session, "utilities"), cost_center_id=_cc(session, "building-1"))

    res = recategorize(session)
    assert res.total == 3

    wf2 = session.get(Transaction, wf.id)
    # category was manual → preserved (Groceries), NOT overwritten by the wf-rule
    assert wf2.categorizer_source == "manual_user"
    assert wf2.category_id == _cat(session, "groceries")

    pge = session.query(Transaction).filter(Transaction.description_raw.like("%PG&E%")).first()
    assert pge.categorizer_source == "one_off_rule"
    assert pge.category_flag == "green"
