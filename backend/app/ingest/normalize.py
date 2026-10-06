"""Pure helpers for turning raw CSV cells into the normalized transaction schema.

These functions are bank-agnostic. Bank-specific behavior (sign convention,
suggested column mapping) lives in the adapters under `app/ingest/adapters/`.

Sign convention (docs/house-rules.md): money out is stored negative, money in
positive. How a given file expresses direction is the mapping's `amount_style`
(see `AMOUNT_STYLES`); `amount_from_cell` / `amount_from_debit_credit` turn a
row's amount cells into the internal convention.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# Date formats US banks commonly emit in CSV exports. Tried in order.
_DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%m-%d-%Y", "%d/%m/%Y")

_WHITESPACE = re.compile(r"\s+")


def normalize_description(raw: str) -> str:
    """Lowercase + collapse whitespace. Used for matching and the dedupe key."""
    return _WHITESPACE.sub(" ", raw).strip().lower()


def parse_date(raw: str) -> date:
    """Parse a date cell, trying the common US bank formats.

    Raises ValueError if none match — the caller treats that as a bad row.
    """
    cell = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cell, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


_CR_DR_SUFFIX = re.compile(r"\s*(CR|DR)\.?$", re.IGNORECASE)


def parse_amount_marked(raw: str) -> tuple[int, str | None]:
    """Parse a money cell into ``(signed cents, marker)``.

    Handles `$`, thousands commas, surrounding whitespace, a leading or
    trailing sign, and accounting-style parentheses for negatives — e.g.
    `($82.34)`, `-$82.34`, `-82.34`, and `82.34-` all parse to -8234.

    Some banks write the direction as a suffix instead of a sign: `82.34 DR`
    (debit = money out) / `82.34 CR` (credit = money in). The suffix is
    returned as ``marker`` ("DR" / "CR", else None) so the caller can treat it
    as authoritative — it says the direction outright, regardless of how the
    rest of the file signs its amounts (see `amount_from_cell`).
    """
    cell = raw.strip()
    if cell == "":
        raise ValueError("Empty amount cell")

    marker = None
    m = _CR_DR_SUFFIX.search(cell)
    if m:
        marker = m.group(1).upper()
        cell = cell[: m.start()].strip()

    negative = False
    if cell.startswith("(") and cell.endswith(")"):
        negative = True
        cell = cell[1:-1]

    cell = cell.replace("$", "").replace(",", "").replace(" ", "")
    if cell.startswith("+"):
        cell = cell[1:]
    if cell.startswith("-"):
        negative = not negative
        cell = cell[1:]
    elif cell.endswith("-"):  # trailing minus, e.g. "82.34-"
        negative = not negative
        cell = cell[:-1]

    try:
        value = Decimal(cell)
    except InvalidOperation as e:
        raise ValueError(f"Unrecognized amount: {raw!r}") from e

    cents = int((value * 100).quantize(Decimal("1")))
    return (-cents if negative else cents), marker


def parse_amount_cents(raw: str) -> int:
    """Parse a money cell into signed integer cents — the sign exactly as
    written in the string (a CR/DR suffix is stripped but not applied; use
    `amount_from_cell` for the internal convention)."""
    return parse_amount_marked(raw)[0]


# How a file expresses money in vs money out (decision log 2026-10-05). Saved
# per account + layout on the column mapping, so each bank's convention is a
# setting the operator picks in the import form, not code.
#   signed        one amount column; money out is negative (BofA, most banks)
#   positive_out  one amount column; money out is POSITIVE (e.g. many card issuers)
#   debit_credit  two columns: a Debit (money out) and a Credit (money in) column
AMOUNT_STYLES = ("signed", "positive_out", "debit_credit")


def amount_from_cell(raw: str, *, money_out_positive: bool) -> int:
    """One amount column → internal convention (money out negative).

    A CR/DR suffix wins over the file's sign style: DR is always money out and
    CR always money in."""
    cents, marker = parse_amount_marked(raw)
    if marker == "DR":
        return -abs(cents)
    if marker == "CR":
        return abs(cents)
    return -cents if money_out_positive else cents


def amount_from_debit_credit(debit_raw: str, credit_raw: str) -> int:
    """Separate Debit / Credit columns → internal convention.

    Exactly one side should carry a non-zero value. Banks differ on whether the
    debit column is written positive or negative, so magnitudes are used: a
    debit is always money out (negative), a credit always money in (positive).
    A blank or zero cell counts as empty."""

    def magnitude(cell: str) -> int:
        return abs(parse_amount_marked(cell)[0]) if cell and cell.strip() else 0

    debit, credit = magnitude(debit_raw), magnitude(credit_raw)
    if debit and credit:
        raise ValueError(
            f"Row has both a debit ({debit_raw.strip()}) and a credit ({credit_raw.strip()})"
        )
    if debit:
        return -debit
    if credit:
        return credit
    raise ValueError("Row has neither a debit nor a credit amount")


def best_effort_merchant(primary_description: str) -> str | None:
    """A light merchant guess for slice 1A.3.

    Full merchant extraction and location parsing arrive in later slices
    (1A.6 learned vendor map, 1A.7 location parser). For now we just collapse
    whitespace on the primary description column so the grid has something
    readable to show; the learned map will refine it.
    """
    cleaned = _WHITESPACE.sub(" ", primary_description).strip()
    return cleaned or None


def compute_dedupe_key(
    account_id: int,
    posted_date: date,
    amount_cents: int,
    description_normalized: str,
    discriminator: str = "",
) -> str:
    """SHA-1 of (account_id, posted_date, amount_cents, description_normalized,
    discriminator).

    Re-importing the same CSV must be a no-op, but two *genuinely distinct*
    charges that happen to share a date, amount, and merchant (e.g. two subway
    rides) must both import. The `discriminator` is what separates those two
    cases (see app/ingest/service.py):

    - When the bank gives a per-transaction reference / id, that's the
      discriminator — globally stable, so re-imports dedupe and distinct
      charges (distinct references) don't collide.
    - Otherwise the discriminator is the row's occurrence index among identical
      rows *within the same file* (`#0`, `#1`, …) — so N identical rows in one
      statement import as N charges, and re-importing that same statement still
      produces the same N keys and dedupes.

    UNIQUE at the DB level either way.
    """
    payload = (
        f"{account_id}|{posted_date.isoformat()}|{amount_cents}"
        f"|{description_normalized}|{discriminator}"
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def header_signature(headers: list[str]) -> str:
    """Stable hash of a CSV's header row.

    Keyed on the trimmed, lowercased, order-preserving column names so the same
    statement layout always maps to the same saved column mapping. Order is
    preserved because two banks could share column *names* in a different order.
    """
    norm = "|".join(h.strip().lower() for h in headers)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()
