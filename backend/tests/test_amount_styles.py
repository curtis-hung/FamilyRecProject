"""Amount styles — how a file writes money in vs money out (decision 2026-10-05).

The sign-convention guarantee (docs/house-rules.md: money out negative, money in
positive) now holds per *amount style* rather than per bank adapter, because the
style is a saved setting on each card's column mapping:

- ``signed``        one column, money out already negative (BofA, most banks)
- ``positive_out``  one column, money out written positive (many card issuers)
- ``debit_credit``  separate Debit (out) and Credit (in) columns

Plus the CR/DR-suffix and trailing-minus spellings, and the "signs look
reversed" warning on credit-card files.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest.adapters.base import IngestAdapter
from app.ingest.adapters.bofa import BankOfAmericaAdapter
from app.ingest.normalize import (
    amount_from_cell,
    amount_from_debit_credit,
    parse_amount_cents,
)
from app.ingest.service import preview_normalized_rows, run_ingest, sign_check, validate_mapping
from app.models import Account, Base, Category, CostCenter, CsvColumnMapping, Transaction

# ─── Pure parsing ──────────────────────────────────────────────────────────────


def test_trailing_minus_is_negative():
    assert parse_amount_cents("82.34-") == -8234
    assert parse_amount_cents("$1,082.34-") == -108234


def test_cr_dr_suffix_sets_direction_regardless_of_style():
    # DR = money out, CR = money in — whatever the rest of the file does.
    for money_out_positive in (False, True):
        assert amount_from_cell("82.34 DR", money_out_positive=money_out_positive) == -8234
        assert amount_from_cell("82.34 CR", money_out_positive=money_out_positive) == 8234
        assert amount_from_cell("82.34cr", money_out_positive=money_out_positive) == 8234


def test_positive_out_flips_a_plain_amount():
    assert amount_from_cell("82.34", money_out_positive=True) == -8234  # a charge
    assert amount_from_cell("-500.00", money_out_positive=True) == 50000  # a payment
    assert amount_from_cell("82.34", money_out_positive=False) == 8234


def test_debit_credit_columns_use_magnitudes():
    assert amount_from_debit_credit("82.34", "") == -8234
    assert amount_from_debit_credit("-82.34", "") == -8234  # some banks write debits negative
    assert amount_from_debit_credit("", "500.00") == 50000
    assert amount_from_debit_credit("0.00", "500.00") == 50000  # zero counts as empty


def test_debit_credit_rejects_both_or_neither():
    with pytest.raises(ValueError, match="both"):
        amount_from_debit_credit("1.00", "2.00")
    with pytest.raises(ValueError, match="neither"):
        amount_from_debit_credit("", " ")


# ─── Mapping suggestion + validation ───────────────────────────────────────────


def test_suggests_debit_credit_when_there_is_no_amount_column():
    m = IngestAdapter().suggest_mapping(["Date", "Description", "Debit", "Credit"])
    assert m is not None
    assert m["amount_style"] == "debit_credit"
    assert (m["debit"], m["credit"]) == ("Debit", "Credit")
    assert "amount" not in m


def test_suggestion_carries_the_adapters_default_style():
    m = BankOfAmericaAdapter().suggest_mapping(
        ["Posted Date", "Reference Number", "Payee", "Address", "Amount"]
    )
    assert m is not None and m["amount_style"] == "signed"


def test_validate_mapping_checks_the_styles_columns():
    headers = ["Date", "Description", "Debit", "Credit"]
    ok = {"transaction_date": "Date", "description": ["Description"],
          "amount_style": "debit_credit", "debit": "Debit", "credit": "Credit"}
    validate_mapping(ok, headers)
    with pytest.raises(ValueError, match="debit and credit"):
        validate_mapping({**ok, "credit": None}, headers)
    with pytest.raises(ValueError, match="amount"):
        validate_mapping({**ok, "amount_style": "signed"}, headers)  # no amount column mapped
    with pytest.raises(ValueError, match="Unknown amount style"):
        validate_mapping({**ok, "amount_style": "sideways"}, headers)


# ─── End to end through run_ingest / preview ───────────────────────────────────


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(Account(kind="credit_card", display_name="Card", bank="generic"))
    s.add(Account(kind="central", display_name="Central", bank="generic"))
    s.commit()
    return s


def _card(s: Session) -> Account:
    return s.query(Account).filter_by(kind="credit_card").one()


def _central(s: Session) -> Account:
    return s.query(Account).filter_by(kind="central").one()


# A card export that writes charges as POSITIVE (and the payment negative).
POSITIVE_OUT_CSV = """Date,Description,Amount
04/01/2026,STARBUCKS,5.25
04/02/2026,WHOLE FOODS,82.34
04/03/2026,SHELL OIL,40.00
04/04/2026,DELTA AIR LINES,345.10
04/05/2026,PAYMENT THANK YOU,-500.00
"""
ONE_COL = {"transaction_date": "Date", "description": ["Description"], "amount": "Amount"}


def test_positive_out_style_imports_charges_negative(session: Session):
    run_ingest(session, _card(session), "s.csv", POSITIVE_OUT_CSV,
               {**ONE_COL, "amount_style": "positive_out"})
    amounts = [t.amount_cents for t in session.query(Transaction).order_by(Transaction.posted_date)]
    assert amounts == [-525, -8234, -4000, -34510, 50000]


def test_debit_credit_style_imports(session: Session):
    csv = """Date,Description,Debit,Credit
04/01/2026,STARBUCKS,5.25,
04/05/2026,PAYMENT THANK YOU,,500.00
"""
    mapping = {"transaction_date": "Date", "description": ["Description"],
               "amount_style": "debit_credit", "debit": "Debit", "credit": "Credit"}
    result = run_ingest(session, _card(session), "s.csv", csv, mapping)
    assert result.errors == 0
    amounts = [t.amount_cents for t in session.query(Transaction).order_by(Transaction.posted_date)]
    assert amounts == [-525, 50000]


def test_mapping_saved_before_amount_styles_still_imports_the_old_way(session: Session):
    # A pre-2026-10-05 saved mapping has no amount_style → the adapter default
    # ("signed" for generic), i.e. exactly the old behaviour.
    csv = "Date,Description,Amount\n04/01/2026,STARBUCKS,-5.25\n"
    run_ingest(session, _card(session), "s.csv", csv, ONE_COL)
    assert session.query(Transaction).one().amount_cents == -525


def test_amount_style_is_saved_with_the_mapping(session: Session):
    import json

    mapping = {**ONE_COL, "amount_style": "positive_out"}
    run_ingest(session, _card(session), "s.csv", POSITIVE_OUT_CSV, mapping, save_mapping=True)
    saved = json.loads(session.query(CsvColumnMapping).one().mapping_json)
    assert saved["amount_style"] == "positive_out"


def test_sign_warning_on_a_card_file_that_is_mostly_money_in(session: Session):
    # Same file, but mapped as "signed" — every charge would land as money IN.
    result = run_ingest(session, _card(session), "s.csv", POSITIVE_OUT_CSV,
                        {**ONE_COL, "amount_style": "signed"})
    assert result.sign_warning and "4 of 5" in result.sign_warning

    prev = preview_normalized_rows(session, _card(session), POSITIVE_OUT_CSV,
                                   {**ONE_COL, "amount_style": "signed"})
    assert prev.sign_warning is not None
    fixed = preview_normalized_rows(session, _card(session), POSITIVE_OUT_CSV,
                                    {**ONE_COL, "amount_style": "positive_out"})
    assert fixed.sign_warning is None


def test_sign_check_skips_the_central_account_and_tiny_files(session: Session):
    assert sign_check(_central(session), [100, 200, 300, 400, 500]) is None  # deposits are normal
    assert sign_check(_card(session), [100, 200, 300]) is None  # too few rows to judge
    assert sign_check(_card(session), [-100, -200, 300, 400]) is None  # half/half is fine
    assert sign_check(_card(session), [-100, 200, 300, 400]) is not None
