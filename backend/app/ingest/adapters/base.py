"""Ingestion adapter base class.

An adapter encapsulates the two things that differ between banks:

1. **Suggested column mapping** — given a CSV's header row, a best guess at
   which columns are date / amount / description, used to pre-fill the
   column-mapping UI on the first upload of a new header signature.
2. **Sign convention** — whether the bank's `Amount` column already matches our
   internal convention (money out negative) or needs flipping.

Everything downstream operates on the single normalized schema, so adding a
bank never touches the ingest service or any categorization code (the clean
ingestion abstraction required by docs/house-rules.md).

Per docs/architecture.md §2.3, each adapter ships a sign-convention unit test
asserting "charges land negative, credits land positive"; an adapter that does
not pass that test is not registered.
"""

from __future__ import annotations

from app.ingest.normalize import parse_amount_cents

# A field mapping is { normalized_field: csv_column_name(s) }.
#   transaction_date: str            (required)
#   posted_date:      str | None     (optional; defaults to transaction_date)
#   amount:           str            (required)
#   description:      list[str]      (required; ≥1 column, joined with a space)
#   reference:        str | None     (optional; the bank's per-transaction id —
#                                     when set, it disambiguates legitimate
#                                     duplicate charges from re-imports)
#   notes:            str | None     (optional; a free-text column carried onto
#                                     the transaction's editable notes field)
FieldMapping = dict[str, object]

REQUIRED_FIELDS = ("transaction_date", "amount", "description")


class IngestAdapter:
    #: canonical key stored on accounts.bank and used for registry lookup
    bank_key: str = ""
    #: human-readable bank name shown in the UI
    bank_display: str = ""
    #: True if the bank stores charges as positive (so we flip to go negative)
    flip_sign: bool = False

    def suggest_mapping(self, headers: list[str]) -> FieldMapping | None:
        """Best-guess mapping from a header row, or None if nothing fits.

        The default implementation handles the common shape: a single column
        whose name contains "date", a single "amount" column, and a single
        text/description column. Banks with a more specific layout override
        this (see BofA).
        """
        lower = {h.strip().lower(): h for h in headers}

        date_col = next((orig for low, orig in lower.items() if "date" in low), None)
        amount_col = next(
            (orig for low, orig in lower.items() if "amount" in low or low == "amt"), None
        )
        desc_col = next(
            (
                orig
                for low, orig in lower.items()
                if low in ("description", "payee", "merchant", "name", "memo")
            ),
            None,
        )
        ref_col = next(
            (
                orig
                for low, orig in lower.items()
                if low in ("reference number", "reference", "transaction id", "trans id", "id")
            ),
            None,
        )
        # Conservative: only a column literally called notes/note/comment(s).
        # Deliberately NOT "memo" — banks use that for the description text.
        notes_col = next(
            (orig for low, orig in lower.items() if low in ("notes", "note", "comment", "comments")),
            None,
        )
        if not (date_col and amount_col and desc_col):
            return None
        mapping: FieldMapping = {
            "transaction_date": date_col,
            "posted_date": date_col,
            "amount": amount_col,
            "description": [desc_col],
        }
        if ref_col:
            mapping["reference"] = ref_col
        if notes_col:
            mapping["notes"] = notes_col
        return mapping

    def amount_to_cents(self, raw: str) -> int:
        """Parse an amount cell into signed cents in the internal convention."""
        cents = parse_amount_cents(raw)
        return -cents if self.flip_sign else cents
