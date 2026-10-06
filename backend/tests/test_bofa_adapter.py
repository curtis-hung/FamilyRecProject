"""Sign-convention unit test for the Bank of America adapter.

Per docs/architecture.md §2.3, every ingestion adapter must assert that, for a
known sample CSV, **charges land negative and credits land positive** in the
internal normalized schema. An adapter that fails this is not registered.
"""

from __future__ import annotations

from app.ingest.adapters import get_adapter
from app.ingest.adapters.bofa import BankOfAmericaAdapter
from app.ingest.normalize import parse_amount_cents

# A small, representative BofA credit-card export.
SAMPLE = """Posted Date,Reference Number,Payee,Address,Amount
04/12/2026,2455012345,WHOLE FOODS MKT,SAN FRANCISCO CA US,-82.34
04/13/2026,2455012346,PAYMENT - THANK YOU,,500.00
04/14/2026,2455012347,DELTA AIR LINES,ATLANTA GA US,-345.10
04/15/2026,2455012348,STATEMENT CREDIT,,12.50
"""


def test_registry_resolves_bofa():
    assert isinstance(get_adapter("bofa"), BankOfAmericaAdapter)
    assert isinstance(get_adapter("Bank of America"), BankOfAmericaAdapter)


def test_charges_negative_credits_positive():
    adapter = BankOfAmericaAdapter()
    # Charges (money out) stay negative.
    assert adapter.amount_to_cents("-82.34") == -8234
    assert adapter.amount_to_cents("-345.10") == -34510
    # Credits / payments (money in) stay positive.
    assert adapter.amount_to_cents("500.00") == 50000
    assert adapter.amount_to_cents("12.50") == 1250


def test_amount_parsing_edge_cases():
    # Currency symbol, thousands separators, accounting parentheses, signs.
    assert parse_amount_cents("$1,234.56") == 123456
    assert parse_amount_cents("($82.34)") == -8234
    assert parse_amount_cents("-$82.34") == -8234
    assert parse_amount_cents("+82.34") == 8234
    assert parse_amount_cents("0") == 0


def test_suggest_mapping_for_bofa_layout():
    adapter = BankOfAmericaAdapter()
    headers = ["Posted Date", "Reference Number", "Payee", "Address", "Amount"]
    mapping = adapter.suggest_mapping(headers)
    assert mapping == {
        "transaction_date": "Posted Date",
        "posted_date": "Posted Date",
        # BofA writes charges negative already → the plain "signed" style.
        "amount_style": "signed",
        "amount": "Amount",
        # Address is preserved in the description so the location parser (1A.7)
        # can use it later without re-modeling it now.
        "description": ["Payee", "Address"],
        # Reference Number disambiguates legitimate duplicate charges.
        "reference": "Reference Number",
    }
