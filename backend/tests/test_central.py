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


# ─── Chunk C: learned deposit-payer → building map ─────────────────────────────


def _maple(s):
    return next(b for b in _buildings(s) if b.slug == "maple-court")


def test_deposit_key_strips_digits_and_rejects_all_noise():
    from app.ingest.central import deposit_key

    # Same payer, different check numbers → same key.
    assert deposit_key("ACH CREDIT ABC PROPERTY MGMT LLC 12345") == deposit_key(
        "ACH CREDIT ABC PROPERTY MGMT LLC 67890"
    )
    assert deposit_key("ABC PROPERTY 111") is not None
    assert deposit_key("ACH CREDIT 12345") is None  # only generic bank noise → no key
    assert deposit_key("") is None


def test_learned_map_attributes_a_payer_that_doesnt_name_the_building(session):
    from app.ingest.central import deposit_key
    from app.models import DepositAttributionMap

    maple = _maple(session)
    # Payer names the management company, NOT the building — name-match can't help.
    session.add(
        DepositAttributionMap(
            payer_key=deposit_key("ACH ABC PROPERTY MGMT 12345"), cost_center_id=maple.id
        )
    )
    session.commit()
    run_central_ingest(
        session, _central(session), "c.csv",
        _csv([("2026-06-10", "ACH ABC PROPERTY MGMT 67890", "500.00")]), CENTRAL_MAP,
    )
    t = session.query(Transaction).filter(Transaction.amount_cents > 0).one()
    assert t.cost_center_id == maple.id
    assert t.entity_source == "deposit_map" and t.entity_flag == "green"


def test_assigning_a_deposit_teaches_the_map_and_backfills_the_rest(session):
    from app.models import DepositAttributionMap
    from app.transactions_api import OverrideBody, override_transaction

    maple = _maple(session)
    # Two deposits from the same payer, neither naming the building → both review.
    run_central_ingest(
        session, _central(session), "c.csv",
        _csv([
            ("2026-06-10", "ACH ABC PROPERTY MGMT 111", "500.00"),
            ("2026-06-20", "ACH ABC PROPERTY MGMT 222", "500.00"),
        ]),
        CENTRAL_MAP,
    )
    deposits = (
        session.query(Transaction).filter(Transaction.amount_cents > 0)
        .order_by(Transaction.posted_date).all()
    )
    assert all(session.get(CostCenter, d.cost_center_id).slug == "needs-review" for d in deposits)

    # Assign the first to Maple Court → learns the payer and back-fills the second.
    res = override_transaction(deposits[0].id, OverrideBody(cost_center_id=maple.id), session)
    assert any(x.cost_center_id == maple.id for x in res.also_updated)

    session.expire_all()
    both = session.query(Transaction).filter(Transaction.amount_cents > 0).all()
    assert all(t.cost_center_id == maple.id for t in both)
    assert session.query(DepositAttributionMap).count() == 1


def test_rerun_rules_does_not_wipe_central_attribution(session):
    from app.transactions_api import recategorize

    maple = _maple(session)
    run_central_ingest(
        session, _central(session), "c.csv",
        _csv([("2026-06-10", "REIMBURSEMENT MAPLE COURT", "500.00")]), CENTRAL_MAP,
    )
    t = session.query(Transaction).filter(Transaction.amount_cents > 0).one()
    assert t.cost_center_id == maple.id and t.entity_source == "central_deposit"

    # "Re-run rules" runs the standard cascade over everything — it must leave the
    # central account's deposit attribution alone, not reset it to sentinels.
    recategorize(session)
    session.expire_all()
    t = session.query(Transaction).filter(Transaction.amount_cents > 0).one()
    assert t.cost_center_id == maple.id and t.entity_source == "central_deposit"


def test_deposit_map_crud_repoint_and_forget(session):
    from app.deposit_map_api import (
        DepositMapPatch,
        delete_deposit_map,
        list_deposit_map,
        patch_deposit_map,
    )
    from app.ingest.central import deposit_key
    from app.models import DepositAttributionMap

    maple = _maple(session)
    oak = next(b for b in _buildings(session) if b.slug == "oak-plaza")
    session.add(
        DepositAttributionMap(payer_key=deposit_key("ACH XYZ MANAGEMENT 999"), cost_center_id=maple.id)
    )
    session.commit()
    run_central_ingest(
        session, _central(session), "c.csv",
        _csv([("2026-06-10", "ACH XYZ MANAGEMENT 111", "500.00")]), CENTRAL_MAP,
    )

    listed = list_deposit_map(session)
    assert len(listed) == 1 and listed[0].cost_center_name == "Maple Court" and listed[0].match_count == 1
    eid = listed[0].id

    # Re-point to Oak Plaza → the attributed deposit moves with it.
    patch_deposit_map(eid, DepositMapPatch(cost_center_id=oak.id), session)
    session.expire_all()
    assert session.get(CostCenter, session.query(Transaction).filter(Transaction.amount_cents > 0).one().cost_center_id).slug == "oak-plaza"

    # Forget → the deposit reverts to Needs-Review and the entry is gone.
    res = delete_deposit_map(eid, session)
    assert res.reverted == 1
    session.expire_all()
    assert session.get(CostCenter, session.query(Transaction).filter(Transaction.amount_cents > 0).one().cost_center_id).slug == "needs-review"
    assert session.query(DepositAttributionMap).count() == 0
