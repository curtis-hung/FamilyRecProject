"""Issuer templates + "does this download look mapped wrong?" checks
(decision 2026-11-18).

Each issuer gets the sign-convention test architecture §2.3 requires of an
adapter: a sample download (one purchase, one payment) is recognised from its
headers, the suggested mapping is the issuer's layout, and importing it lands
the purchase as money OUT (negative) and the payment as money IN (positive).

The samples follow each issuer's export layout as best known in 2026. When a real
(anonymized) file for an issuer is available, add it here.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest import templates
from app.ingest.adapters import get_adapter
from app.ingest.service import parse_csv, preview_normalized_rows, run_ingest
from app.models import Account, Base, Category, CostCenter, Transaction

# key → a sample download with a $5.25 purchase and a $500.00 payment.
SAMPLES: dict[str, str] = {
    "chase": (
        "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
        "10/01/2026,10/02/2026,STARBUCKS STORE 1234,Food & Drink,Sale,-5.25,\n"
        "10/05/2026,10/05/2026,Payment Thank You-Mobile,,Payment,500.00,\n"
    ),
    "citi": (
        "Status,Date,Description,Debit,Credit\n"
        "Cleared,10/01/2026,STARBUCKS STORE 1234,5.25,\n"
        "Cleared,10/05/2026,ONLINE PAYMENT THANK YOU,,-500.00\n"
    ),
    "amex": (
        "Date,Description,Card Member,Account #,Amount\n"
        "10/01/2026,STARBUCKS STORE 1234,JANE DOE,-41004,5.25\n"
        "10/05/2026,AUTOPAY PAYMENT - THANK YOU,JANE DOE,-41004,-500.00\n"
    ),
    "discover": (
        "Trans. Date,Post Date,Description,Amount,Category\n"
        "10/01/2026,10/02/2026,STARBUCKS STORE 1234,5.25,Restaurants\n"
        "10/05/2026,10/05/2026,INTERNET PAYMENT - THANK YOU,-500.00,Payments and Credits\n"
    ),
    "capital_one": (
        "Transaction Date,Posted Date,Card No.,Description,Category,Debit,Credit\n"
        "2026-10-01,2026-10-02,1004,STARBUCKS STORE 1234,Dining,5.25,\n"
        "2026-10-05,2026-10-05,1004,CAPITAL ONE AUTOPAY PYMT,Payment/Credit,,500.00\n"
    ),
    "bofa": (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "10/02/2026,24431,STARBUCKS STORE 1234,SEATTLE WA,-5.25\n"
        "10/05/2026,24492,PAYMENT - THANK YOU,,500.00\n"
    ),
    "us_bank": (
        "Date,Transaction,Name,Memo,Amount\n"
        "2026-10-01,DEBIT,STARBUCKS STORE 1234,Download from usbank.com,-5.25\n"
        "2026-10-05,CREDIT,PAYMENT THANK YOU,Download from usbank.com,500.00\n"
    ),
    "apple_card": (
        "Transaction Date,Clearing Date,Description,Merchant,Category,Type,Amount (USD),Purchased By\n"
        "10/01/2026,10/02/2026,STARBUCKS STORE 1234 SEATTLE WA,Starbucks,Restaurants,Purchase,5.25,Jane\n"
        "10/05/2026,10/05/2026,ACH DEPOSIT INTERNET TRANSFER PAYMENT,Payment,Payment,Payment,-500.00,Jane\n"
    ),
    # Barclays: a banner before the header row.
    "barclays": (
        "Barclays Bank Delaware\n"
        "Account Number: XXXXXXXXXXXX1004\n"
        "Account Balance as of November 01 2026:,$1234.56\n"
        "\n"
        "Transaction Date,Description,Category,Amount\n"
        "10/01/2026,STARBUCKS STORE 1234,Food,-5.25\n"
        "10/05/2026,PAYMENT RECEIVED THANK YOU,Payment,500.00\n"
    ),
    # Wells Fargo: no header row at all.
    "wells_fargo": (
        '"10/01/2026","-5.25","*","","STARBUCKS STORE 1234"\n'
        '"10/05/2026","500.00","*","","ONLINE PAYMENT THANK YOU"\n'
    ),
}


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.commit()
    return s


def _card(s: Session, bank: str, last4: str | None = None) -> Account:
    a = Account(kind="credit_card", display_name=f"{bank} card", bank=bank, last4=last4)
    s.add(a)
    s.flush()
    return a


def _codes(ws) -> set[str]:
    return {w.code for w in ws}


# ─── Every issuer: recognised, mapped, and signed right ────────────────────────


def test_every_template_has_a_sample():
    assert {t.key for t in templates.TEMPLATES} == set(SAMPLES)


@pytest.mark.parametrize("key", sorted(SAMPLES))
def test_issuer_download_imports_with_the_right_signs(session: Session, key: str):
    csv = SAMPLES[key]
    headers, rows = parse_csv(csv)
    assert len(rows) == 2, "the banner / missing header was handled"
    assert templates.detect(headers, prefer=key).key == key

    card = _card(session, key)
    mapping = get_adapter(key).suggest_mapping(headers)
    assert mapping == templates.resolve(templates.by_key(key), headers)

    run_ingest(session, card, f"{key}.csv", csv, mapping)

    by_desc = {t.description_raw: t.amount_cents for t in session.query(Transaction)}
    purchase = next(v for d, v in by_desc.items() if "STARBUCKS" in d)
    payment = next(v for d, v in by_desc.items() if "STARBUCKS" not in d)
    assert purchase == -525, f"{key}: a purchase is money out"
    assert payment == 50000, f"{key}: a payment is money in"


def test_a_generic_card_still_gets_the_issuer_layout():
    # Recognised from the file itself, whatever the card's bank setting.
    headers, _ = parse_csv(SAMPLES["citi"])
    assert get_adapter("generic").suggest_mapping(headers)["amount_style"] == "debit_credit"


def test_barclays_layout_is_only_assumed_for_a_barclays_card():
    # "Transaction Date, Description, Category, Amount" is too generic to call.
    headers = ["Transaction Date", "Description", "Category", "Amount"]
    assert templates.detect(headers) is None
    assert templates.detect(headers, prefer="barclays").key == "barclays"


def test_account_number_alone_is_not_amex():
    # A plain signed bank statement with an "Account #" column must not be read as
    # Amex's positive-out layout (deposits would become withdrawals).
    headers = ["Date", "Description", "Account #", "Amount"]
    assert templates.detect(headers) is None
    m = get_adapter("generic").suggest_mapping(headers)
    assert m["amount_style"] == "signed"


def test_reimbursement_account_never_gets_a_card_layout(session: Session):
    from app.ingest.service import build_preview

    central = Account(kind="central", display_name="Family Reimbursement", bank="generic")
    session.add(central)
    session.flush()
    # Even a file that looks exactly like an Amex export: it's a bank statement.
    p = build_preview(session, central, SAMPLES["amex"])
    assert p.suggested_mapping["amount_style"] == "signed"


def test_switching_a_card_to_an_issuer_keeps_old_mappings_signs(session: Session):
    # A mapping saved before amount styles existed has no amount_style. Changing
    # the card from Generic to Amex must not flip it: a re-upload would otherwise
    # add reversed duplicates instead of skipping the rows already imported.
    legacy = {"transaction_date": "Date", "description": ["Description"], "amount": "Amount"}
    csv = "Date,Description,Amount\n10/01/2026,STARBUCKS STORE 1234,-5.25\n"
    card = _card(session, "generic")
    run_ingest(session, card, "a.csv", csv, legacy)
    card.bank = "amex"
    session.flush()
    res = run_ingest(session, card, "a-again.csv", csv, legacy)
    assert res.imported == 0
    assert [t.amount_cents for t in session.query(Transaction)] == [-525]
    # New, unrecognised layouts on an Amex card still get Amex's style suggested.
    assert get_adapter("amex").suggest_mapping(["Date", "Payee", "Amount"])["amount_style"] == "positive_out"


def test_a_description_containing_date_is_not_mistaken_for_a_header():
    csv = "Posted,Desc,Amt\n10/01/2026,ACCOUNT UPDATE FEE,-5.00\n10/02/2026,STARBUCKS,-5.25\n"
    headers, rows = parse_csv(csv)
    assert headers == ["Posted", "Desc", "Amt"] and len(rows) == 2


def test_an_unknown_headerless_file_gets_numbered_columns():
    headers, rows = parse_csv("10/01/2026,STARBUCKS,-5.25\n10/02/2026,SHELL,-40.00\n")
    assert headers == ["Column 1", "Column 2", "Column 3"] and len(rows) == 2


# ─── The "looks mapped wrong" checks ──────────────────────────────────────────


def _preview(session: Session, card: Account, csv: str, mapping: dict):
    return preview_normalized_rows(session, card, csv, mapping)


def test_a_correctly_mapped_issuer_file_raises_nothing(session: Session):
    for key in ("chase", "citi", "amex", "capital_one"):
        card = _card(session, key)
        headers, _ = parse_csv(SAMPLES[key])
        p = _preview(session, card, SAMPLES[key], get_adapter(key).suggest_mapping(headers))
        assert p.warnings == [], key
        assert p.template_key == key


def test_citi_file_read_as_one_amount_column_is_flagged(session: Session):
    card = _card(session, "citi")
    wrong = {"transaction_date": "Date", "description": ["Description"], "amount": "Debit",
             "amount_style": "positive_out"}
    p = _preview(session, card, SAMPLES["citi"], wrong)
    codes = _codes(p.warnings)
    assert "template_mismatch" in codes  # "looks like a Citi download … Debit/Credit"
    assert "empty_amount" in codes  # the payment row has no Debit
    assert p.template_mapping["amount_style"] == "debit_credit"  # what "Use the Citi layout" applies


def test_wrong_issuer_and_wrong_card_are_flagged(session: Session):
    chase_card = _card(session, "chase", last4="9999")
    p = _preview(session, chase_card, SAMPLES["capital_one"],
                 templates.resolve(templates.by_key("capital_one"), parse_csv(SAMPLES["capital_one"])[0]))
    codes = _codes(p.warnings)
    assert "issuer_mismatch" in codes  # card set to Chase, file is Capital One
    assert "card_mismatch" in codes  # file's card no. 1004 ≠ last 4 9999


def test_matching_last4_is_not_flagged(session: Session):
    card = _card(session, "capital_one", last4="1004")
    headers, _ = parse_csv(SAMPLES["capital_one"])
    p = _preview(session, card, SAMPLES["capital_one"], get_adapter("capital_one").suggest_mapping(headers))
    assert "card_mismatch" not in _codes(p.warnings)


def test_payments_coming_out_as_money_out_are_flagged(session: Session):
    # A Chase file read with the wrong style: the payment becomes money out.
    card = _card(session, "generic")
    csv = (
        "Date,Description,Amount\n"
        "10/01/2026,STARBUCKS,-5.25\n10/02/2026,SHELL,-40.00\n10/03/2026,TARGET,-12.00\n"
        "10/05/2026,PAYMENT THANK YOU,500.00\n"
    )
    p = _preview(session, card, csv, {"transaction_date": "Date", "description": ["Description"],
                                      "amount": "Amount", "amount_style": "positive_out"})
    # 3 of 4 rows money in → the existing sign warning fires; the payment check
    # stays quiet so the same problem isn't reported twice.
    assert p.sign_warning and "payments_reversed" not in _codes(p.warnings)

    # Read correctly, the payment is money in → nothing to flag.
    p = _preview(session, card, csv, {"transaction_date": "Date", "description": ["Description"],
                                      "amount": "Amount", "amount_style": "signed"})
    assert not p.sign_warning and "payments_reversed" not in _codes(p.warnings)

    # A short file (too few rows for the sign check) read the wrong way round:
    # the payment comes out as money out → flagged.
    short = "Date,Description,Amount\n10/01/2026,STARBUCKS,5.25\n10/05/2026,PAYMENT THANK YOU,-500.00\n"
    p = _preview(session, card, short, {"transaction_date": "Date", "description": ["Description"],
                                        "amount": "Amount", "amount_style": "signed"})
    assert not p.sign_warning
    assert "payments_reversed" in _codes(p.warnings)


def test_description_column_that_barely_varies_is_flagged(session: Session):
    card = _card(session, "generic")
    body = "".join(f"10/{i:02d}/2026,MERCHANT {i},Dining,-{i}.00\n" for i in range(1, 13))
    csv = "Date,Description,Category,Amount\n" + body
    p = _preview(session, card, csv, {"transaction_date": "Date", "description": ["Category"],
                                      "amount": "Amount", "amount_style": "signed"})
    assert "description_suspect" in _codes(p.warnings)


def test_future_and_swapped_dates_are_flagged(session: Session):
    card = _card(session, "generic")
    csv = "Txn,Posted,Description,Amount\n" + "".join(
        f"03/1{i}/2099,03/0{i}/2099,SHOP {i},-1.00\n" for i in range(1, 6)
    )
    p = _preview(session, card, csv, {"transaction_date": "Txn", "posted_date": "Posted",
                                      "description": ["Description"], "amount": "Amount",
                                      "amount_style": "signed"})
    assert {"dates_future", "dates_swapped"} <= _codes(p.warnings)


def test_live_preview_accepts_a_debit_credit_mapping_with_no_amount_column():
    # The form sends amount=null for a Debit/Credit layout; the preview endpoint
    # used to reject that (422), so Debit/Credit files never got a live preview.
    from app.ingest_api import PreviewMappingIn

    m = PreviewMappingIn(transaction_date="Date", amount_style="debit_credit", amount=None,
                         debit="Debit", credit="Credit", description=["Description"])
    assert m.model_dump()["amount"] is None


def test_import_result_carries_the_warnings(session: Session):
    card = _card(session, "citi")
    wrong = {"transaction_date": "Date", "description": ["Description"], "amount": "Debit",
             "amount_style": "positive_out"}
    r = run_ingest(session, card, "citi.csv", SAMPLES["citi"], wrong)
    assert "template_mismatch" in _codes(r.warnings)
