"""Transactions API tests: list filtering, manual-override semantics, bulk,
and flag counts. Calls the route functions directly with an in-memory session
(same approach as test_ingest)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest.service import run_ingest
from app.models import Account, Base, Category, CostCenter, Transaction, TransactionEvent
from app.transactions_api import (
    BulkOverrideBody,
    NotesBody,
    OverrideBody,
    bulk_override,
    flag_counts,
    list_transactions,
    override_transaction,
    update_notes,
)

SAMPLE = """Posted Date,Reference Number,Payee,Address,Amount
04/12/2026,R1,WHOLE FOODS MKT,SAN FRANCISCO CA US,-82.34
04/13/2026,R2,PAYMENT - THANK YOU,,500.00
04/14/2026,R3,DELTA AIR LINES,ATLANTA GA US,-345.10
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
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Needs-Review", slug="needs-review", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    s.add(Account(kind="credit_card", display_name="BofA Test", bank="bofa"))
    s.commit()
    run_ingest(s, s.query(Account).first(), "stmt.csv", SAMPLE, MAPPING)
    s.commit()
    return s


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


def test_list_defaults_to_review_and_all_imported_rows_are_red(session: Session):
    review = list_transactions(s=session)
    assert review.total == 3  # every sentinel row is red → in the review queue
    assert all(r.flag_color_effective == "red" for r in review.rows)
    # newest first
    assert [r.posted_date.isoformat() for r in review.rows] == ["2026-04-14", "2026-04-13", "2026-04-12"]

    assert list_transactions(flag="green", s=session).total == 0
    assert list_transactions(flag="all", s=session).total == 3


def test_text_and_account_filters(session: Session):
    assert list_transactions(q="delta", s=session).total == 1
    assert list_transactions(q="nope", s=session).total == 0
    aid = session.query(Account).first().id
    assert list_transactions(account_id=aid, s=session).total == 3


def test_manual_override_sets_green_and_writes_event(session: Session):
    t = session.query(Transaction).order_by(Transaction.posted_date).first()
    out = override_transaction(t.id, OverrideBody(category_id=_cat(session, "groceries")), session).transaction
    assert out.category_name == "Groceries"
    assert out.category_flag == "green"
    assert out.categorizer_source == "manual_user"
    # entity axis untouched: still on the Unassigned-Personal sentinel → yellow
    # "to-do: assign the person", so the row drops from red to yellow.
    assert out.entity_flag == "yellow"
    assert out.flag_color_effective == "yellow"

    refreshed = session.get(Transaction, t.id)
    assert refreshed.categorizer_confidence == 1.0
    ev = session.query(TransactionEvent).filter_by(transaction_id=t.id).all()
    assert len(ev) == 1 and ev[0].kind == "manual_override"


def test_override_both_axes_turns_row_green(session: Session):
    t = session.query(Transaction).first()
    out = override_transaction(
        t.id,
        OverrideBody(category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "curtis")),
        session,
    ).transaction
    assert out.flag_color_effective == "green"
    # now it leaves the review queue
    assert t.id not in {r.id for r in list_transactions(s=session).rows}
    assert list_transactions(flag="green", s=session).total == 1


def test_bulk_override(session: Session):
    ids = [t.id for t in session.query(Transaction).all()]
    res = bulk_override(
        BulkOverrideBody(ids=ids, cost_center_id=_cc(session, "curtis")), session
    )
    assert res.updated == 3
    assert all(r.entity_flag == "green" for r in list_transactions(flag="all", s=session).rows)


def test_flag_counts(session: Session):
    c = flag_counts(s=session)
    # imported rows: Uncategorized (red) + Unassigned-Personal (yellow) → red overall
    assert (c.red, c.yellow, c.green, c.total) == (3, 0, 0, 3)
    t = session.query(Transaction).first()
    override_transaction(
        t.id,
        OverrideBody(category_id=_cat(session, "groceries"), cost_center_id=_cc(session, "curtis")),
        session,
    )
    c2 = flag_counts(s=session)
    assert (c2.red, c2.green, c2.total) == (2, 1, 3)


def test_manual_assignment_to_sentinels_uses_their_flag_colors(session: Session):
    t = session.query(Transaction).first()
    # → a real cost center turns the entity axis green...
    out1 = override_transaction(t.id, OverrideBody(cost_center_id=_cc(session, "curtis")), session).transaction
    assert out1.entity_flag == "green"
    # ...Unassigned-Personal is a to-do ("personal, but who?") → yellow, not green.
    up = session.query(CostCenter).filter_by(slug="unassigned-personal").first().id
    out2 = override_transaction(t.id, OverrideBody(cost_center_id=up), session).transaction
    assert out2.entity_flag == "yellow"
    # ...Needs-Review (don't even know personal vs business) → red.
    nr = session.query(CostCenter).filter_by(slug="needs-review").first().id
    out3 = override_transaction(t.id, OverrideBody(cost_center_id=nr), session).transaction
    assert out3.entity_flag == "red"
    # all three keep it out of "green-only" and in the review queue
    assert t.id in {r.id for r in list_transactions(s=session).rows}


def test_update_notes_sets_text_without_touching_flags(session: Session):
    t = session.query(Transaction).order_by(Transaction.id).first()
    before = (t.category_flag, t.entity_flag, t.categorizer_source, t.entity_source)
    out = update_notes(t.id, NotesBody(notes="  check with Peggy  "), session)
    assert out.notes == "check with Peggy"  # trimmed
    session.refresh(t)
    assert t.notes == "check with Peggy"
    # notes is not a categorization axis — nothing about the cascade changes
    assert (t.category_flag, t.entity_flag, t.categorizer_source, t.entity_source) == before
    # blank clears it back to NULL
    assert update_notes(t.id, NotesBody(notes="   "), session).notes is None


def test_override_requires_at_least_one_axis():
    with pytest.raises(ValueError):
        OverrideBody()
