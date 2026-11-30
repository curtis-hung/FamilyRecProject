"""Issuer templates: the known CSV layouts of the major US card issuers
(decision 2026-11-18).

A template records how one issuer writes its download — which columns hold the
date, description and amount, and how it signs money out — so the import mapping
is the same every time, whichever card or person imports the file. A file is
recognised **from its own header row**, not from the card's bank setting, so the
right mapping is suggested even for a card set to "Generic", and a mismatch
("this card is set to Chase but the file is a Citi export") can be flagged.

Layouts are the issuers' exports as best known in 2026. Banks do change them; a
file that no longer matches simply isn't recognised (the generic guesser and the
operator's mapping take over), and the import warnings (`app/ingest/checks.py`) plus
the live preview catch a mapping that looks wrong. When a real sample file for an
issuer is available, add it (anonymized) to the template tests.

Sign conventions, per issuer (internal convention: money out negative):
- Chase, Bank of America, US Bank, Wells Fargo, Barclays: purchases negative
  → "signed".
- Amex, Discover, Apple Card: purchases positive, payments negative
  → "positive_out".
- Citi, Capital One: separate Debit (purchases) / Credit (payments) columns
  → "debit_credit" (magnitudes are used, so Citi's negative credits are fine).
"""

from __future__ import annotations

from dataclasses import dataclass, field

FieldMapping = dict[str, object]


@dataclass(frozen=True)
class IssuerTemplate:
    key: str  # also the adapter's bank_key
    display: str
    # Lower-cased header names that must all be present to recognise the layout.
    required: tuple[str, ...]
    # Mapping with lower-cased header names; resolved to the file's spelling.
    mapping: FieldMapping
    # How this issuer writes its amounts, in plain words (shown in warnings).
    sign_note: str
    # At least one of these must also be present (to tell apart layouts whose
    # required columns are generic, like Amex's "Date, Description, Amount").
    any_of: tuple[str, ...] = ()
    # Optional columns used when present (e.g. a reference id).
    optional: FieldMapping = field(default_factory=dict)
    # Columns that carry the card number / last 4, for the wrong-card check.
    card_columns: tuple[str, ...] = ()
    # For a header-less download: the column names to give it, in order.
    positional_headers: tuple[str, ...] = ()
    # False for a layout too generic to recognise on its own (e.g. Barclays'
    # "Transaction Date, Description, Category, Amount" matches many cleaned-up
    # spreadsheets): it's used only when the card's bank is set to this issuer.
    auto_detect: bool = True


TEMPLATES: tuple[IssuerTemplate, ...] = (
    IssuerTemplate(
        key="chase",
        display="Chase",
        required=("transaction date", "post date", "description", "amount", "type"),
        mapping={
            "transaction_date": "transaction date",
            "posted_date": "post date",
            "description": ["description"],
            "amount_style": "signed",
            "amount": "amount",
        },
        optional={"notes": "memo"},
        sign_note="writes purchases as negative amounts",
    ),
    IssuerTemplate(
        key="citi",
        display="Citi",
        required=("status", "date", "description", "debit", "credit"),
        mapping={
            "transaction_date": "date",
            "posted_date": "date",
            "description": ["description"],
            "amount_style": "debit_credit",
            "debit": "debit",
            "credit": "credit",
        },
        sign_note="puts purchases in a Debit column and payments in a Credit column",
    ),
    IssuerTemplate(
        key="amex",
        display="American Express",
        required=("date", "description", "amount"),
        # Amex-specific columns only: "Account #" is common on bank statements
        # too, and on its own it would read a signed bank file as Amex's
        # positive-out layout (deposits as withdrawals).
        any_of=("card member", "appears on your statement as", "extended details"),
        mapping={
            "transaction_date": "date",
            "posted_date": "date",
            "description": ["description"],
            "amount_style": "positive_out",
            "amount": "amount",
        },
        optional={"reference": "reference"},
        card_columns=("account #",),
        sign_note="writes purchases as positive amounts and payments as negative",
    ),
    IssuerTemplate(
        key="discover",
        display="Discover",
        required=("trans. date", "post date", "description", "amount", "category"),
        mapping={
            "transaction_date": "trans. date",
            "posted_date": "post date",
            "description": ["description"],
            "amount_style": "positive_out",
            "amount": "amount",
        },
        sign_note="writes purchases as positive amounts and payments as negative",
    ),
    IssuerTemplate(
        key="capital_one",
        display="Capital One",
        required=("transaction date", "posted date", "card no.", "description", "debit", "credit"),
        mapping={
            "transaction_date": "transaction date",
            "posted_date": "posted date",
            "description": ["description"],
            "amount_style": "debit_credit",
            "debit": "debit",
            "credit": "credit",
        },
        card_columns=("card no.",),
        sign_note="puts purchases in a Debit column and payments in a Credit column",
    ),
    IssuerTemplate(
        key="bofa",
        display="Bank of America",
        required=("posted date", "reference number", "payee", "amount"),
        mapping={
            "transaction_date": "posted date",
            "posted_date": "posted date",
            "description": ["payee", "address"],
            "amount_style": "signed",
            "amount": "amount",
            "reference": "reference number",
        },
        sign_note="writes purchases as negative amounts",
    ),
    IssuerTemplate(
        key="us_bank",
        display="U.S. Bank",
        required=("date", "transaction", "name", "memo", "amount"),
        mapping={
            "transaction_date": "date",
            "posted_date": "date",
            "description": ["name"],
            "amount_style": "signed",
            "amount": "amount",
        },
        sign_note="writes purchases as negative amounts",
    ),
    IssuerTemplate(
        key="apple_card",
        display="Apple Card",
        required=("transaction date", "clearing date", "description", "merchant", "amount (usd)"),
        mapping={
            "transaction_date": "transaction date",
            "posted_date": "clearing date",
            "description": ["description"],
            "amount_style": "positive_out",
            "amount": "amount (usd)",
        },
        sign_note="writes purchases as positive amounts and payments as negative",
    ),
    IssuerTemplate(
        key="barclays",
        display="Barclays",
        required=("transaction date", "description", "category", "amount"),
        auto_detect=False,
        mapping={
            "transaction_date": "transaction date",
            "posted_date": "transaction date",
            "description": ["description"],
            "amount_style": "signed",
            "amount": "amount",
        },
        sign_note="writes purchases as negative amounts",
    ),
    IssuerTemplate(
        key="wells_fargo",
        display="Wells Fargo",
        # Wells Fargo downloads have no header row; parse_csv gives a 5-column
        # header-less file these names (see `positional_headers`).
        required=("date", "amount", "wf indicator", "wf check number", "description"),
        positional_headers=("Date", "Amount", "WF Indicator", "WF Check Number", "Description"),
        mapping={
            "transaction_date": "date",
            "posted_date": "date",
            "description": ["description"],
            "amount_style": "signed",
            "amount": "amount",
        },
        sign_note="writes purchases as negative amounts",
    ),
)


def by_key(key: str | None) -> IssuerTemplate | None:
    return next((t for t in TEMPLATES if key and t.key == key.lower()), None)


def detect(headers: list[str], prefer: str | None = None) -> IssuerTemplate | None:
    """The issuer whose layout this header row matches, or None. When several
    match, the one with the most required columns (the most specific) wins.
    prefer (the card's bank) also allows that issuer's non-auto-detected layout."""
    present = {h.strip().lower() for h in headers}
    hits = [
        t
        for t in TEMPLATES
        if (t.auto_detect or (prefer and t.key == prefer.lower()))
        and all(c in present for c in t.required)
        and (not t.any_of or any(c in present for c in t.any_of))
    ]
    if not hits:
        return None
    return max(hits, key=lambda t: (len(t.required) + (1 if t.any_of else 0)))


def resolve(template: IssuerTemplate, headers: list[str]) -> FieldMapping:
    """The template's mapping with the file's own header spelling (case and
    spacing kept), including optional columns the file has."""
    by_low = {h.strip().lower(): h for h in headers}

    def col(name: str) -> str | None:
        return by_low.get(name)

    out: FieldMapping = {}
    for k, v in {**template.mapping, **template.optional}.items():
        if k == "amount_style":
            out[k] = v
        elif isinstance(v, list):
            cols = [c for c in (col(x) for x in v) if c]
            if cols:
                out[k] = cols
        elif isinstance(v, str):
            c = col(v)
            if c:
                out[k] = c
    return out


def positional_template(first_row: list[str]) -> IssuerTemplate | None:
    """For a header-less file: a template whose column count matches."""
    return next(
        (t for t in TEMPLATES if t.positional_headers and len(t.positional_headers) == len(first_row)),
        None,
    )
