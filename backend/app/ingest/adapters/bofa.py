"""Bank of America credit-card CSV adapter (first ingestion adapter, slice 1A.3).

Typical BofA credit-card export header:

    Posted Date,Reference Number,Payee,Address,Amount

Sign convention: BofA credit-card exports already store **purchases as
negative** and **payments/credits as positive**, which matches our internal
convention exactly (money out negative, money in positive). So `flip_sign` is
False — the adapter parses the amount through as-is. The sign-convention unit
test (tests/test_bofa_adapter.py) pins this behavior. `flip_sign` only sets the
*suggested* amount style for a new layout; if a statement ever comes in with
charges positive, the operator picks "money out is positive" in the import form
(saved with that card's mapping) — no code change.

BofA gives only a single "Posted Date" (no separate transaction date), so the
suggested mapping points both date fields at it. "Payee" is the merchant and
"Address" carries the city/state the location parser will use in slice 1A.7, so
the suggested description maps to both columns (joined), preserving the location
text inside `description_raw` for later parsing without modeling it yet.
"""

from __future__ import annotations

from app.ingest.adapters.base import FieldMapping, IngestAdapter


class BankOfAmericaAdapter(IngestAdapter):
    bank_key = "bofa"
    bank_display = "Bank of America"
    flip_sign = False  # charges already negative in BofA credit-card exports

    def guess_mapping(self, headers: list[str]) -> FieldMapping | None:
        # The exact BofA layout is recognised by its template first (base class);
        # this handles near-miss BofA layouts.
        lower = {h.strip().lower(): h for h in headers}

        date_col = lower.get("posted date") or next(
            (orig for low, orig in lower.items() if "date" in low), None
        )
        amount_col = lower.get("amount") or next(
            (orig for low, orig in lower.items() if "amount" in low), None
        )
        payee_col = lower.get("payee") or lower.get("description")
        address_col = lower.get("address")
        ref_col = lower.get("reference number") or lower.get("reference")

        if not (date_col and amount_col and payee_col):
            # Fall back to the generic guesser for unexpected layouts.
            return super().guess_mapping(headers)

        description = [payee_col]
        if address_col:
            description.append(address_col)
        mapping: FieldMapping = {
            "transaction_date": date_col,
            "posted_date": date_col,
            "amount_style": self.default_amount_style,
            "amount": amount_col,
            "description": description,
        }
        # BofA's "Reference Number" is unique per posted transaction; using it
        # lets two same-day/same-amount/same-merchant charges import as distinct.
        if ref_col:
            mapping["reference"] = ref_col
        return mapping
