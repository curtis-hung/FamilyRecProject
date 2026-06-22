"""Central (reimbursement) account ingestion + deposit attribution (Phase 2,
slices 2.1–2.2)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts_api import CentralCreate, create_central, get_central
from app.ingest.adapters import get_adapter
from app.ingest.central import match_building, run_central_ingest
from app.models import Account, Base, Category, CostCenter, Transaction

CENTRAL_MAP = {
    "transaction_date": "Date",
    "posted_date": "Date",
    "amount": "Amount",
    "description": ["Description"],
}


def _csv(rows: list[tuple[str, str, str]]) -> str:
    head = "Date,Description,Amount\n"
    return head + "".join(f"{d},{desc},{amt}\n" for d, desc, amt in rows)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(CostCenter(name="Needs-Review", slug="needs-review", kind="business", is_sentinel=True))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    # Two buildings (business cost centers).
    s.add(CostCenter(name="Maple Court", slug="maple-court", kind="business"))
    s.add(CostCenter(name="Oak Plaza", slug="oak-plaza", kind="business"))
    s.add(Account(kind="central", display_name="Family Reimbursement", bank="generic"))
    s.commit()
    return s


def _central(s):
    return s.query(Account).filter_by(kind="central").one()


def _buildings(s):
    return [c for c in s.query(CostCenter).filter_by(kind="business").all() if not c.is_sentinel]


# ─── Generic adapter sign convention (§2.3) ────────────────────────────────────


def test_generic_adapter_trusts_csv_signs():
    a = get_adapter("generic")
    assert a.amount_to_cents("-82.34") == -8234  # money out stays negative
    assert a.amount_to_cents("500.00") == 50000  # money in stays positive
    assert a.amount_to_cents("($82.34)") == -8234  # accounting parens → negative


# ─── Building matching ─────────────────────────────────────────────────────────


def test_match_building_single_no_and_ambiguous(session):
    bldgs = _buildings(session)
    assert match_building("ACH DEPOSIT MAPLE COURT LLC", bldgs).name == "Maple Court"
    assert match_building("REIMB OAK PLAZA MGMT", bldgs).name == "Oak Plaza"
    assert match_building("RANDOM DEPOSIT", bldgs) is None
    assert match_building("MAPLE COURT AND OAK PLAZA", bldgs) is None  # ambiguous → None


# ─── Central ingestion + attribution ───────────────────────────────────────────


def test_central_deposits_attributed_to_buildings(session):
    csv = _csv(
        [
            ("06/01/2026", "ACH MAPLE COURT MGMT REIMB", "1200.00"),  # matched deposit
            ("06/02/2026", "DEPOSIT FROM SOMEWHERE", "800.00"),  # unmatched deposit
        ]
    )
    res = run_central_ingest(session, _central(session), "central.csv", csv, CENTRAL_MAP)
    assert res.imported == 2

    txns = {t.amount_cents: t for t in session.query(Transaction).all()}
    reimb = session.query(Category).filter_by(slug="reimbursement").one()
    maple = session.query(CostCenter).filter_by(slug="maple-court").one()
    needs_review = session.query(CostCenter).filter_by(slug="needs-review").one()

    matched = txns[120000]
    assert matched.source == "csv_central"
    assert matched.category_id == reimb.id and matched.cost_center_id == maple.id
    assert matched.category_flag == "green" and matched.entity_flag == "green"
    assert matched.entity_source == "central_deposit"

    unmatched = txns[80000]
    assert unmatched.category_id == reimb.id and unmatched.cost_center_id == needs_review.id
    assert unmatched.entity_flag == "red"  # unmatched deposit → Needs-Review


def test_central_non_deposit_rows_go_to_sentinels(session):
    csv = _csv([("06/03/2026", "BANK FEE", "-15.00")])  # money out, not a reimbursement
    run_central_ingest(session, _central(session), "central.csv", csv, CENTRAL_MAP)
    t = session.query(Transaction).one()
    assert t.amount_cents == -1500
    assert t.categorizer_source == "sentinel" and t.entity_source == "sentinel"
    assert t.category_flag == "red"
    # It lands on Needs-Review, never on a real building (won't skew a tally).
    cc = session.get(CostCenter, t.cost_center_id)
    assert cc.is_sentinel


def test_central_reimbursement_category_created_once(session):
    csv = _csv([("06/01/2026", "MAPLE COURT", "100.00"), ("06/02/2026", "OAK PLAZA", "200.00")])
    run_central_ingest(session, _central(session), "c.csv", csv, CENTRAL_MAP)
    assert session.query(Category).filter_by(slug="reimbursement").count() == 1


# ─── At-most-one central account ───────────────────────────────────────────────


def test_create_central_rejects_a_second(session):
    # The fixture already created one central account.
    with pytest.raises(Exception) as ei:  # HTTPException 409
        create_central(CentralCreate(display_name="Another Central", bank="generic"), session)
    assert "already exists" in str(ei.value.detail)


def test_get_central_returns_it(session):
    out = get_central(session)
    assert out is not None and out.kind == "central"


def test_db_index_blocks_two_central_rows(session):
    session.add(Account(kind="central", display_name="Second Central", bank="generic"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
