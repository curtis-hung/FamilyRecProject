"""Pure helpers for turning raw CSV cells into the normalized transaction schema.

These functions are bank-agnostic. Bank-specific behavior (sign convention,
suggested column mapping) lives in the adapters under `app/ingest/adapters/`.

Sign convention (docs/house-rules.md): money out is stored negative, money in
positive. Each adapter is responsible for handing `parse_amount_cents` a string
that already carries the correct sign for *its* bank, or for flipping it; this
module only does the string→signed-int-cents arithmetic.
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


def parse_amount_cents(raw: str) -> int:
    """Parse a money cell into signed integer cents.

    Handles `$`, thousands commas, surrounding whitespace, a leading/trailing
    sign, and accounting-style parentheses for negatives — e.g. `($82.34)`,
    `-$82.34`, and `-82.34` all parse to -8234.

    The sign in the returned value is exactly the sign present in the string;
    flipping to the internal convention (if a bank needs it) is the adapter's
    job, done before calling this.
    """
    cell = raw.strip()
    if cell == "":
        raise ValueError("Empty amount cell")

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

    try:
        value = Decimal(cell)
    except InvalidOperation as e:
        raise ValueError(f"Unrecognized amount: {raw!r}") from e

    cents = int((value * 100).quantize(Decimal("1")))
    return -cents if negative else cents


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
