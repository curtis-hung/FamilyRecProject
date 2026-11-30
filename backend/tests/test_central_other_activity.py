"""The central account's non-reimbursement activity (decision 2026-10-07).

The reimbursement account's statement is its full activity: card payments,
transfers, interest and the odd personal payment sit next to the reimbursements.
- Categories can be "left out of totals" (Transfer, Interest): such rows never
  count in a person's spend, a building's balance, or a reconciliation run.
- Rules scoped to the central account tag its rows first (at import and on
  "Re-run rules"); unscoped (card) rules never apply there.
- "Money out to review" lists the account's untagged outgoing rows.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import dashboards, reconcile
from app.ingest.central import run_central_ingest
from app.models import Account, Base, CategorizationObject, Category, CostCenter, Transaction
from app.transactions_api import apply_rule, recategorize

CENTRAL_MAP = {"transaction_date": "Date", "amount": "Amount", "description": ["Description"]}
STATEMENT = """Date,Description,Amount
06/02/2026,ACH DEPOSIT MAPLE COURT REIMB,300.00
06/05/2026,CITI AUTOPAY DES:PAYMENT ID:XXXX1234,-1500.00
06/06/2026,CITI AUTOPAY DES:PAYMENT ID:XXXX5678,-900.00
06/07/2026,Interest Earned,0.63
06/08/2026,DUKE DES:NELNET ID:XXXX,-250.00
"""


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Transfer", slug="transfer", sort_order=10, exclude_from_totals=True))
    s.add(Category(name="Travel", slug="travel", sort_order=20))
    for name, slug, kind, sentinel in [
        ("Needs-Review", "needs-review", "personal", True),
        ("Unassigned-Personal", "unassigned-personal", "personal", True),
        ("Joint", "joint", "personal", False),
        ("Maple Court", "maple-court", "business", False),
    ]:
        s.add(CostCenter(name=name, slug=slug, kind=kind, is_sentinel=sentinel))
    s.add(Account(kind="central", display_name="Family Reimbursement", bank="generic"))
    s.add(Account(kind="credit_card", display_name="Card", bank="generic"))
    s.commit()
    return s


def _get(s: Session, model, slug: str):
    return s.query(model).filter_by(slug=slug).one()


def _central(s: Session) -> Account:
    return s.query(Account).filter_by(kind="central").one()


def _rule(s: Session, pattern: str, *, scoped: bool, category="transfer", cc="joint"):
    s.add(
        CategorizationObject(
            kind="one_off_rule", name=pattern, vendor_mode="substring", vendor_pattern=pattern,
            category_id=_get(s, Category, category).id, cost_center_id=_get(s, CostCenter, cc).id,
            account_ids=json.dumps([_central(s).id]) if scoped else None,
        )
    )
    s.flush()


def _by_desc(s: Session, prefix: str) -> list[Transaction]:
    return [t for t in s.query(Transaction) if t.description_raw.startswith(prefix)]


def _tag(t: Transaction, category: Category, cc: CostCenter) -> None:
    t.category_id, t.cost_center_id = category.id, cc.id
    t.category_flag = t.entity_flag = "green"
    t.categorizer_source = t.entity_source = "manual_user"


# ─── Rules on the central account ──────────────────────────────────────────────


def test_scoped_rule_tags_card_payments_at_import(session: Session):
    _rule(session, "CITI AUTOPAY", scoped=True)
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)

    for t in _by_desc(session, "CITI AUTOPAY"):
        assert (t.category_id, t.cost_center_id) == (
            _get(session, Category, "transfer").id,
            _get(session, CostCenter, "joint").id,
        )
        assert t.categorizer_source == "one_off_rule" and t.category_flag == "green"
    # The reimbursement is still attributed by name, untouched by the rule layer.
    (dep,) = _by_desc(session, "ACH DEPOSIT")
    assert dep.cost_center_id == _get(session, CostCenter, "maple-court").id


def test_unscoped_card_rule_never_applies_to_the_central_account(session: Session):
    # A card rule like "CITI → Travel" must not turn a card *payment* into spend.
    _rule(session, "CITI", scoped=False, category="travel")
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)

    for t in _by_desc(session, "CITI AUTOPAY"):
        assert t.categorizer_source == "sentinel"
        assert t.cost_center_id == _get(session, CostCenter, "needs-review").id


def test_rerun_rules_reaches_existing_central_rows_but_not_manual_or_split(session: Session):
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)
    first, second = _by_desc(session, "CITI AUTOPAY")
    _tag(second, _get(session, Category, "travel"), _get(session, CostCenter, "joint"))
    session.flush()

    _rule(session, "CITI AUTOPAY", scoped=True)
    recategorize(session)

    assert first.category_id == _get(session, Category, "transfer").id
    assert second.category_id == _get(session, Category, "travel").id  # hand-set wins
    (dep,) = _by_desc(session, "ACH DEPOSIT")
    assert dep.cost_center_id == _get(session, CostCenter, "maple-court").id


def test_apply_rule_touches_only_its_matches_and_leaves_ai_tags_alone(session: Session):
    # "Make a rule" (grid / Why panel / Reconcile) applies just the new rule: rows
    # it doesn't match keep their AI tags, which a global "Re-run rules" would reset.
    from app.ingest.service import run_ingest

    card = session.query(Account).filter_by(kind="credit_card").one()
    run_ingest(
        session, card, "card.csv",
        "Date,Description,Amount\n06/01/2026,DELTA AIR LINES,-300.00\n06/02/2026,CORNER BISTRO,-40.00\n",
        CENTRAL_MAP,
    )
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)
    (bistro,) = _by_desc(session, "CORNER BISTRO")
    bistro.category_id = _get(session, Category, "travel").id
    bistro.categorizer_source, bistro.category_flag = "claude_api", "yellow"
    session.flush()

    # An unscoped card rule matching "DELTA" — and, by substring, nothing else.
    _rule(session, "DELTA", scoped=False, category="travel")
    rule = session.query(CategorizationObject).filter_by(vendor_pattern="DELTA").one()
    res = apply_rule(rule.id, session)

    (delta,) = _by_desc(session, "DELTA")
    assert delta.categorizer_source == "one_off_rule"
    assert (bistro.categorizer_source, bistro.category_flag) == ("claude_api", "yellow")
    assert res.total == 1 and res.updated == 1

    # An unscoped rule never reaches reimbursement-account rows, even on a match.
    _rule(session, "CITI AUTOPAY", scoped=False, category="travel")
    rule = session.query(CategorizationObject).filter_by(vendor_pattern="CITI AUTOPAY").one()
    assert apply_rule(rule.id, session).total == 0
    assert all(t.categorizer_source == "sentinel" for t in _by_desc(session, "CITI AUTOPAY"))


def test_apply_rule_never_reasserts_an_older_rules_other_axis(session: Session):
    # An older rule sets DELTA's owner (Joint); the operator then moved one DELTA
    # charge elsewhere (e.g. Ask AI). Saving a NEW category-only rule for DELTA
    # must not put that charge back on Joint — only the new rule's axis changes.
    from app.ingest.service import run_ingest

    card = session.query(Account).filter_by(kind="credit_card").one()
    run_ingest(session, card, "card.csv", "Date,Description,Amount\n06/01/2026,DELTA AIR LINES,-300.00\n", CENTRAL_MAP)
    session.add(
        CategorizationObject(
            kind="one_off_rule", name="old", vendor_mode="substring", vendor_pattern="DELTA AIR",
            cost_center_id=_get(session, CostCenter, "joint").id,
        )
    )
    session.flush()
    recategorize(session)
    (delta,) = _by_desc(session, "DELTA")
    assert delta.cost_center_id == _get(session, CostCenter, "joint").id
    delta.cost_center_id = _get(session, CostCenter, "maple-court").id
    delta.entity_source, delta.entity_ref_id = "claude_api", None
    session.flush()

    _rule(session, "DELTA", scoped=False, category="travel", cc="needs-review")
    new = session.query(CategorizationObject).filter_by(vendor_pattern="DELTA").one()
    new.cost_center_id = None  # category-only
    session.flush()
    apply_rule(new.id, session)

    assert delta.category_id == _get(session, Category, "travel").id
    assert delta.cost_center_id == _get(session, CostCenter, "maple-court").id
    assert delta.entity_source == "claude_api"


def test_apply_rule_flags_a_tie_with_the_stored_rule_yellow(session: Session):
    # A new rule exactly as specific as the one already tagging a row: the older
    # rule keeps winning, but the row turns yellow so the clash gets reviewed.
    from app.ingest.service import run_ingest

    card = session.query(Account).filter_by(kind="credit_card").one()
    run_ingest(session, card, "card.csv", "Date,Description,Amount\n06/01/2026,DELTA AIR LINES,-300.00\n", CENTRAL_MAP)
    for pattern, cat in (("DELTA", "travel"), ("DELTA AIR", "transfer")):
        session.add(
            CategorizationObject(
                kind="one_off_rule", name=pattern, vendor_mode="substring", vendor_pattern=pattern,
                category_id=_get(session, Category, cat).id, account_ids=json.dumps([card.id]),
            )
        )
        session.flush()
        if cat == "travel":
            recategorize(session)
    (delta,) = _by_desc(session, "DELTA")
    assert (delta.category_id, delta.category_flag) == (_get(session, Category, "travel").id, "green")
    entity_before = (delta.cost_center_id, delta.entity_flag, delta.entity_source)

    new = session.query(CategorizationObject).filter_by(vendor_pattern="DELTA AIR").one()
    apply_rule(new.id, session)
    assert delta.category_id == _get(session, Category, "travel").id  # older rule still wins
    assert delta.category_flag == "yellow"
    assert (delta.cost_center_id, delta.entity_flag, delta.entity_source) == entity_before
    # …and says why: the explanation names the tying rule, and the history has it.
    from app.models import TransactionEvent

    assert "Ties with the rule 'DELTA AIR'" in delta.categorizer_explanation
    conflicts = lambda: session.query(TransactionEvent).filter_by(  # noqa: E731
        transaction_id=delta.id, kind="rule_conflict"
    ).count()
    session.flush()
    assert conflicts() == 1
    apply_rule(new.id, session)  # applying again changes nothing
    session.flush()
    assert conflicts() == 1
    assert delta.categorizer_explanation.count("Ties with") == 1
    # A later global "Re-run rules" keeps naming the rival (the categorizer itself
    # does), and the history entry carries both rules.
    recategorize(session)
    assert "Ties with the rule 'DELTA AIR'" in delta.categorizer_explanation
    import json as _json

    ev = session.query(TransactionEvent).filter_by(transaction_id=delta.id, kind="rule_conflict").first()
    payload = _json.loads(ev.payload_json)
    assert (payload["name"], payload["tied_name"]) == ("DELTA", "DELTA AIR")


def test_tied_scoped_rules_on_import_record_the_conflict(session: Session):
    from app.models import TransactionEvent

    for pattern in ("CITI AUTOPAY", "CITI AUTOPAY DES"):
        _rule(session, pattern, scoped=True)
    session.query(CategorizationObject).filter_by(vendor_pattern="CITI AUTOPAY DES").one().category_id = (
        _get(session, Category, "travel").id
    )
    session.flush()
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)
    first = _by_desc(session, "CITI AUTOPAY")[0]
    assert first.category_flag == "yellow"
    kinds = [e.kind for e in session.query(TransactionEvent).filter_by(transaction_id=first.id)]
    assert "rule_conflict" in kinds


def test_category_only_rule_keeps_building_attribution_at_import_and_rerun(session: Session):
    # A scoped category-only rule matching a deposit sets the category, but the
    # building still comes from the deposit's own name / learned payer.
    central = _central(session)
    session.add(
        CategorizationObject(
            kind="one_off_rule", name="ach", vendor_mode="substring", vendor_pattern="ACH DEPOSIT",
            category_id=_get(session, Category, "travel").id, account_ids=json.dumps([central.id]),
        )
    )
    session.flush()
    run_central_ingest(session, central, "c.csv", STATEMENT, CENTRAL_MAP)
    (dep,) = _by_desc(session, "ACH DEPOSIT")
    maple = _get(session, CostCenter, "maple-court").id
    assert dep.category_id == _get(session, Category, "travel").id
    assert dep.cost_center_id == maple

    recategorize(session)
    assert dep.cost_center_id == maple


# ─── Money out to review ───────────────────────────────────────────────────────


def test_money_out_queue_lists_untagged_outgoing_rows_only(session: Session):
    _rule(session, "CITI AUTOPAY", scoped=True)
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)

    queue = reconcile.unreviewed_outgoing(session)

    assert [q.description_raw for q in queue] == ["DUKE DES:NELNET ID:XXXX"]
    # Deposits are never in it (they have their own queue).
    assert all(q.amount_cents < 0 for q in queue)


# ─── Left out of totals ────────────────────────────────────────────────────────


def test_transfers_never_count_in_spend_balances_or_runs(session: Session):
    run_central_ingest(session, _central(session), "c.csv", STATEMENT, CENTRAL_MAP)
    transfer, travel = _get(session, Category, "transfer"), _get(session, Category, "travel")
    joint, maple = _get(session, CostCenter, "joint"), _get(session, CostCenter, "maple-court")
    for t in _by_desc(session, "CITI AUTOPAY"):  # card payments → Transfer, Joint
        _tag(t, transfer, joint)
    (nelnet,) = _by_desc(session, "DUKE")  # a real personal payment → counts
    _tag(nelnet, travel, joint)
    (interest,) = _by_desc(session, "Interest")  # tagged to the building by mistake
    _tag(interest, transfer, maple)
    session.flush()

    summary = {e.name: e for e in dashboards.entity_summaries(session, today=date(2026, 6, 30))}
    assert summary["Joint"].headline_cents == 25000  # only Nelnet, not the $2,400 payments
    assert summary["Maple Court"].headline_cents == 30000  # the reimbursement, not the interest
    detail = dashboards.entity_detail(session, joint.id, today=date(2026, 6, 30))
    assert detail is not None and detail.tally_cents == 25000
    assert {c.name for w in detail.windows for c in w.by_category} == {"Travel"}
    assert len(detail.recent) == 3  # still listed, just not counted

    run = reconcile.compute_and_persist_run(session, date(2026, 6, 1), date(2026, 6, 30))
    e = next(x for x in reconcile.load_run_detail(session, run.id).entities if x.name == "Maple Court")
    assert (e.charges_cents, e.reimbursements_cents) == (0, 30000)
    drill = reconcile.entity_transactions(session, run.id, maple.id) or []
    assert [d.description_raw for d in drill] == ["ACH DEPOSIT MAPLE COURT REIMB"]
