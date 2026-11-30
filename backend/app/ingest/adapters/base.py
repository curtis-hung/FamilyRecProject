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

from app.ingest.normalize import AMOUNT_STYLES, amount_from_cell, amount_from_debit_credit

# A field mapping is { normalized_field: csv_column_name(s) }.
#   transaction_date: str            (required)
#   posted_date:      str | None     (optional; defaults to transaction_date)
#   amount_style:     str | None     (one of normalize.AMOUNT_STYLES; when absent —
#                                     e.g. a mapping saved before 2026-10-05 — the
#                                     adapter's default applies)
#   amount:           str            (required unless amount_style = debit_credit)
#   debit, credit:    str            (required when amount_style = debit_credit)
#   description:      list[str]      (required; ≥1 column, joined with a space)
#   reference:        str | None     (optional; the bank's per-transaction id —
#                                     when set, it disambiguates legitimate
#                                     duplicate charges from re-imports)
#   notes:            str | None     (optional; a free-text column carried onto
#                                     the transaction's editable notes field)
FieldMapping = dict[str, object]

REQUIRED_FIELDS = ("transaction_date", "description")


def amount_columns(mapping: FieldMapping, default_style: str) -> tuple[str, list[str]]:
    """The mapping's amount style + the column(s) it reads. Raises ValueError
    when the style is unknown or its columns aren't mapped."""
    style = mapping.get("amount_style") or default_style
    if style not in AMOUNT_STYLES:
        raise ValueError(f"Unknown amount style: {style!r}")
    if style == "debit_credit":
        debit, credit = mapping.get("debit"), mapping.get("credit")
        if not debit or not credit:
            raise ValueError("Mapping is missing required field: debit and credit columns")
        return style, [str(debit), str(credit)]
    if not mapping.get("amount"):
        raise ValueError("Mapping is missing required field: amount")
    return style, [str(mapping["amount"])]


class IngestAdapter:
    #: canonical key stored on accounts.bank and used for registry lookup
    bank_key: str = ""
    #: human-readable bank name shown in the UI
    bank_display: str = ""
    #: True if the bank stores charges as positive (so we flip to go negative).
    #: Only the *default* amount style for a new layout — the saved mapping's
    #: `amount_style` is what an import actually uses.
    flip_sign: bool = False

    @property
    def default_amount_style(self) -> str:
        """The style for a saved mapping that has none (saved before 2026-10-05).
        Must not change when a card's bank changes, or remembered mappings would
        flip sign."""
        return "positive_out" if self.flip_sign else "signed"

    @property
    def suggested_amount_style(self) -> str:
        """The style suggested for a new, unrecognised layout on this bank."""
        return self.default_amount_style

    def suggest_mapping(
        self, headers: list[str], *, card_templates: bool = True
    ) -> FieldMapping | None:
        """Best-guess mapping from a header row, or None if nothing fits.

        A recognised issuer layout (app/ingest/templates.py) wins — it's matched
        on the file's own headers, so a Chase export gets Chase's mapping even on
        a card set to "Generic". Otherwise the adapter's own guess.
        ``card_templates=False`` (the reimbursement bank account) skips the card
        issuer layouts: a bank statement is never a card export."""
        from app.ingest import templates

        t = templates.detect(headers, prefer=self.bank_key) if card_templates else None
        if t is not None:
            return templates.resolve(t, headers)
        return self.guess_mapping(headers)

    def guess_mapping(self, headers: list[str]) -> FieldMapping | None:
        """Heuristic mapping for an unrecognised layout.

        Handles the common shape: a single column whose name contains "date", a
        single "amount" column (or Debit + Credit), and a single text/description
        column. Banks with a more specific layout override this (see BofA).
        """
        lower = {h.strip().lower(): h for h in headers}

        date_col = next((orig for low, orig in lower.items() if "date" in low), None)
        amount_col = next(
            (orig for low, orig in lower.items() if "amount" in low or low == "amt"), None
        )
        # Separate Debit / Credit columns (common on bank and some card exports).
        debit_col = next((orig for low, orig in lower.items() if low.startswith("debit")), None)
        credit_col = next((orig for low, orig in lower.items() if low.startswith("credit")), None)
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
        split = bool(debit_col and credit_col) and not amount_col
        if not (date_col and desc_col and (amount_col or split)):
            return None
        mapping: FieldMapping = {
            "transaction_date": date_col,
            "posted_date": date_col,
            "description": [desc_col],
        }
        if split:
            mapping.update(amount_style="debit_credit", debit=debit_col, credit=credit_col)
        else:
            mapping.update(amount_style=self.suggested_amount_style, amount=amount_col)
        if ref_col:
            mapping["reference"] = ref_col
        if notes_col:
            mapping["notes"] = notes_col
        return mapping

    def amount_to_cents(self, raw: str) -> int:
        """Parse an amount cell into signed cents under this bank's default style."""
        return amount_from_cell(raw, money_out_positive=self.flip_sign)

    def row_amount_cents(self, mapping: FieldMapping, raw: dict[str, str]) -> int:
        """A CSV row's amount in the internal convention, per the mapping's
        `amount_style` (falling back to this adapter's default)."""
        style, cols = amount_columns(mapping, self.default_amount_style)
        if style == "debit_credit":
            return amount_from_debit_credit(raw.get(cols[0], ""), raw.get(cols[1], ""))
        if not raw[cols[0]].strip():
            # Name the column: the usual cause is a file with separate Debit /
            # Credit columns read as one column (payments sit in the other one).
            raise ValueError(f'The "{cols[0]}" column is empty on this row')
        return amount_from_cell(raw[cols[0]], money_out_positive=(style == "positive_out"))
