"""Claude fallback tests (app/claude_classify.py, slice 1A.9).

A fake transport stands in for the network, so the suite never calls the API.
These cover the testable logic: canonical mapping, new-category proposals,
entity (personal/business) mapping, confidence→flag, abstain-on-error, and the
manual-edit guard. The real AnthropicTransport (the SDK call) is exercised only
in live use, behind the operator's key.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.claude_classify import (
    CategoryDecision,
    ClaudeClassifier,
    EntityDecision,
    build_classifier,
    build_context,
)
from app.models import (
    SECRET_ANTHROPIC_API_KEY,
    Account,
    Base,
    Category,
    CostCenter,
    Secret,
    Transaction,
    TransactionEvent,
)


class FakeTransport:
    """Returns canned decisions; records the payloads it was asked to send."""

    def __init__(self, category: Optional[CategoryDecision], entity: Optional[EntityDecision]):
        self._category = category
        self._entity = entity
        self.sent: list[dict] = []

    def call(self, system, payload, output_model):
        self.sent.append(payload)
        if output_model is CategoryDecision:
            return self._category
        if output_model is EntityDecision:
            return self._entity
        return None


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", sort_order=10))
    s.add(Category(name="Travel", slug="travel", sort_order=20))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Unassigned-Business", slug="unassigned-business", kind="business", is_sentinel=True))
    s.add(CostCenter(name="Needs-Review", slug="needs-review", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    s.add(CostCenter(name="Building 1", slug="building-1", kind="business"))
    s.add(Account(kind="credit_card", display_name="BofA — Curtis", bank="bofa", last4="1234"))
    s.commit()
    return s


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


def _sentinel_txn(s, **kw) -> Transaction:
    base = dict(
        account_id=s.query(Account).first().id,
        posted_date=date(2026, 4, 12),
        transaction_date=date(2026, 4, 12),
        amount_cents=-4200,
        currency="USD",
        description_raw="UNKNOWN VENDOR XYZ",
        description_normalized="unknown vendor xyz",
        merchant="UNKNOWN VENDOR XYZ",
        category_id=_cat(s, "uncategorized"),
        cost_center_id=_cc(s, "unassigned-personal"),
        category_flag="red",
        entity_flag="yellow",
        categorizer_source="sentinel",
        entity_source="sentinel",
        source="csv_credit_card",
        dedupe_key="k1",
    )
    base.update(kw)
    t = Transaction(**base)
    s.add(t)
    s.flush()
    return t


def _classifier(s, category=None, entity=None) -> ClaudeClassifier:
    return ClaudeClassifier(FakeTransport(category, entity), build_context(s))


def test_canonical_category_and_personal_entity(session):
    t = _sentinel_txn(session)
    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.95, reasoning="grocery store"),
        entity=EntityDecision(cost_center="personal", confidence=0.8, reasoning="household"),
    )
    assert clf.classify_txn(session, t).changed is True
    assert t.category_id == _cat(session, "groceries")
    assert t.categorizer_source == "claude_api"
    assert t.category_flag == "green"  # 0.95 ≥ 0.9
    # personal → Unassigned-Personal sentinel (the family member stays local), yellow
    assert t.cost_center_id == _cc(session, "unassigned-personal")
    assert t.entity_source == "claude_api" and t.entity_flag == "yellow"


def test_ask_ai_never_reguesses_reimbursement_account_attribution(session):
    # A reimbursement-account deposit matched to Building 1 (by the central
    # classifier) must survive "Ask AI" (force=True): on that account the AI only
    # fills a blank axis, so Reconcile-tab work isn't undone (2026-11-18).
    t = _sentinel_txn(
        session,
        amount_cents=50000,
        category_id=_cat(session, "travel"),  # any non-sentinel category
        cost_center_id=_cc(session, "building-1"),
        category_flag="green",
        entity_flag="green",
        categorizer_source="central_deposit",
        entity_source="central_deposit",
        source="csv_central",
    )
    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.95, reasoning="x"),
        entity=EntityDecision(cost_center="personal", confidence=0.9, reasoning="x"),
    )
    assert clf.classify_txn(session, t, force=True).changed is False
    assert (t.category_id, t.cost_center_id) == (_cat(session, "travel"), _cc(session, "building-1"))

    # …but a blank axis on that account is still filled.
    u = _sentinel_txn(session, source="csv_central", dedupe_key="k2", amount_cents=-90000)
    assert clf.classify_txn(session, u, force=True).changed is True
    assert u.category_id == _cat(session, "groceries")


def test_low_confidence_is_red(session):
    t = _sentinel_txn(session)
    clf = _classifier(
        session,
        category=CategoryDecision(category="Travel", is_new_category=False, confidence=0.4, reasoning="maybe travel"),
        entity=None,
    )
    clf.classify_txn(session, t)
    assert t.category_id == _cat(session, "travel")
    assert t.category_flag == "red"  # < 0.6


def test_new_category_creates_inactive_proposal(session):
    t = _sentinel_txn(session)
    clf = _classifier(
        session,
        category=CategoryDecision(category="Pet Supplies", is_new_category=True, confidence=0.85, reasoning="pet store"),
        entity=None,
    )
    clf.classify_txn(session, t)
    proposal = session.query(Category).filter_by(name="Pet Supplies").first()
    assert proposal is not None
    assert proposal.is_active is False and proposal.proposed_by == "claude_api"
    assert t.category_id == proposal.id
    assert t.category_flag == "yellow"  # a proposal is never auto-green
    assert "approve" in (t.categorizer_explanation or "").lower()


def test_entity_business_mapping(session):
    t = _sentinel_txn(session)
    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.9, reasoning="x"),
        entity=EntityDecision(cost_center="Building-1", confidence=0.92, reasoning="building supplies"),
    )
    clf.classify_txn(session, t)
    assert t.cost_center_id == _cc(session, "building-1")
    assert t.entity_source == "claude_api" and t.entity_flag == "green"


def test_abstain_when_transport_returns_none(session):
    t = _sentinel_txn(session)
    clf = _classifier(session, category=None, entity=None)
    outcome = clf.classify_txn(session, t)
    assert outcome.changed is False and outcome.errored is True  # call attempted, returned nothing
    # unchanged — still the sentinels
    assert t.categorizer_source == "sentinel" and t.entity_source == "sentinel"


def test_never_overrides_manual_axis(session):
    t = _sentinel_txn(session, categorizer_source="manual_user", category_id=_cat(session, "groceries"), category_flag="green")
    clf = _classifier(
        session,
        category=CategoryDecision(category="Travel", is_new_category=False, confidence=0.99, reasoning="x"),
        entity=EntityDecision(cost_center="personal", confidence=0.9, reasoning="y"),
    )
    clf.classify_txn(session, t, force=True)
    # manual category preserved; entity (non-manual) still filled
    assert t.category_id == _cat(session, "groceries") and t.categorizer_source == "manual_user"
    assert t.entity_source == "claude_api"


def test_logs_an_audit_event(session):
    t = _sentinel_txn(session)
    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.9, reasoning="x"),
        entity=None,
    )
    clf.classify_txn(session, t)
    events = session.query(TransactionEvent).filter_by(transaction_id=t.id, kind="claude_api").all()
    assert len(events) == 1
    assert '"axis": "category"' in events[0].payload_json


def test_payload_scrubs_cardholder_name(session):
    # The account display name "BofA — Curtis" and the person "Curtis" must not
    # appear in the payload the transport is asked to send.
    t = _sentinel_txn(session, description_raw="VENMO Curtis 1234", merchant="VENMO Curtis")
    transport = FakeTransport(
        CategoryDecision(category="Groceries", is_new_category=False, confidence=0.9, reasoning="x"), None
    )
    ClaudeClassifier(transport, build_context(session)).classify_txn(session, t)
    blob = str(transport.sent).lower()
    assert "curtis" not in blob


def test_classify_bulk_reclassifies_non_manual_skips_manual(session, monkeypatch):
    import app.claude_classify as cc
    from app.transactions_api import BulkClassifyBody, classify_bulk

    t1 = _sentinel_txn(session, dedupe_key="b1")  # red sentinel
    # a yellow/inferred row (non-manual, non-sentinel) — the operator selected it
    # and asked AI, so force=True must re-classify it, not skip it.
    t2 = _sentinel_txn(
        session,
        dedupe_key="b2",
        categorizer_source="learned_vendor_map",
        category_id=_cat(session, "groceries"),
        category_flag="yellow",
        entity_source="card_default",
        cost_center_id=_cc(session, "curtis"),
        entity_flag="yellow",
    )
    # set by hand → must be left untouched
    t3 = _sentinel_txn(
        session,
        dedupe_key="b3",
        categorizer_source="manual_user",
        category_id=_cat(session, "groceries"),
        category_flag="green",
        entity_source="manual_user",
        cost_center_id=_cc(session, "curtis"),
        entity_flag="green",
    )

    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.95, reasoning="x"),
        entity=EntityDecision(cost_center="personal", confidence=0.8, reasoning="y"),
    )
    monkeypatch.setattr(cc, "get_api_key", lambda s: "sk-ant-test")
    monkeypatch.setattr(cc, "build_classifier", lambda s: clf)

    res = classify_bulk(BulkClassifyBody(ids=[t1.id, t2.id, t3.id]), session)
    assert res.classified == 2  # the sentinel row AND the yellow inferred row
    assert res.skipped == 1  # the fully-manual row, untouched
    assert res.errored == 0
    assert session.get(Transaction, t3.id).categorizer_source == "manual_user"  # preserved


def test_classify_many_handles_a_batch(session):
    # The concurrent bulk path must classify every row in the batch (and preserve
    # the per-row outcome), not drop any under parallelism.
    txns = [_sentinel_txn(session, dedupe_key=f"m{i}") for i in range(10)]
    clf = _classifier(
        session,
        category=CategoryDecision(category="Groceries", is_new_category=False, confidence=0.9, reasoning="x"),
        entity=EntityDecision(cost_center="personal", confidence=0.8, reasoning="y"),
    )
    out = clf.classify_many(session, txns, force=True)
    assert len(out) == 10
    assert all(o.changed for o in out.values())
    for t in txns:
        assert t.categorizer_source == "claude_api"
        assert t.category_id == _cat(session, "groceries")


def test_classify_bulk_400_without_key(session):
    from fastapi import HTTPException

    from app.transactions_api import BulkClassifyBody, classify_bulk

    t = _sentinel_txn(session)
    with pytest.raises(HTTPException) as e:
        classify_bulk(BulkClassifyBody(ids=[t.id]), session)
    assert e.value.status_code == 400


def test_build_classifier_none_without_key(session):
    assert build_classifier(session) is None


def test_build_classifier_with_key_but_no_sdk(session, monkeypatch):
    # With a key set but the SDK import failing, build_classifier degrades to None.
    session.add(Secret(key=SECRET_ANTHROPIC_API_KEY, value="sk-ant-test"))
    session.flush()
    import app.claude_classify as cc

    class BoomTransport:
        def __init__(self, *a, **k):
            raise ImportError("no anthropic")

    monkeypatch.setattr(cc, "AnthropicTransport", BoomTransport)
    assert build_classifier(session) is None
