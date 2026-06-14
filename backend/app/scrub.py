"""Payload scrubbing for the Claude API (slice 1A.9).

The house rules (docs/house-rules.md §Security) enumerate *exactly* which fields
may leave the machine, and require `description_raw` to be scrubbed first. This
module is the single chokepoint: nothing reaches the Anthropic client except what
`build_category_payload` / `build_entity_payload` return.

Scrubbing rules applied to `description_raw` before send:
- strip card last4 patterns (`XXXX1234`, `*1234`, `····1234`) and long digit runs
  that look like full card/account numbers;
- strip strings matching active family-member names (case-insensitive);
- strip account display-name personal identifiers (the display name verbatim);
- collapse whitespace.

**Personal cost-center identity (which family member) is never sent.** The entity
payload only carries the *kinds* of cost centers (`personal` / anonymized
`business` slugs like `Building-1`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

_WS = re.compile(r"\s+")
# Card last4 masks: XXXX1234 / xxxx1234, *1234 / ****1234, ····1234 (middle dots).
_MASK_LAST4 = re.compile(r"(?:[xX]{2,}|\*+|·+|•+)\s*\d{4}\b")
# A run of 12–19 digits looks like a full card / account number.
_LONG_DIGITS = re.compile(r"\b\d{12,19}\b")


@dataclass
class ScrubContext:
    """Local-only identifiers to strip before sending. Loaded once per batch."""

    family_names: list[str] = field(default_factory=list)
    account_identifiers: list[str] = field(default_factory=list)

    @property
    def _name_patterns(self) -> list[re.Pattern[str]]:
        pats: list[re.Pattern[str]] = []
        # Longest first so "Mary Jane" is removed before "Jane".
        for name in sorted({*self.family_names, *self.account_identifiers}, key=len, reverse=True):
            n = name.strip()
            if len(n) >= 2:  # skip 1-char "names" that would shred normal text
                pats.append(re.compile(re.escape(n), re.IGNORECASE))
        return pats


def scrub_description(raw: Optional[str], ctx: ScrubContext) -> str:
    """Return `description_raw` with PII removed and whitespace collapsed."""
    if not raw:
        return ""
    text = raw
    text = _MASK_LAST4.sub(" ", text)
    text = _LONG_DIGITS.sub(" ", text)
    for pat in ctx._name_patterns:
        text = pat.sub(" ", text)
    return _WS.sub(" ", text).strip()


def build_category_payload(
    *,
    merchant: Optional[str],
    description_raw: Optional[str],
    amount_cents: int,
    transaction_date: str,
    currency: str,
    location_city: Optional[str],
    location_state: Optional[str],
    ctx: ScrubContext,
) -> dict:
    """The per-transaction payload for the category-cascade Claude call. Only the
    house-rules-permitted fields, with `description_raw` scrubbed and `merchant`
    run through the same scrubber (it can echo a cardholder name)."""
    payload: dict = {
        "merchant": scrub_description(merchant, ctx) or None,
        "description": scrub_description(description_raw, ctx),
        "amount_cents": amount_cents,
        "transaction_date": transaction_date,
        "currency": currency,
    }
    if location_city:
        payload["location_city"] = location_city
    if location_state:
        payload["location_state"] = location_state
    return payload


def build_entity_payload(
    *,
    category_payload: dict,
    resolved_category: str,
    business_slugs: list[str],
) -> dict:
    """The entity-cascade Claude call (runs after category resolved). Adds the
    resolved category and the anonymized *kinds* of available cost centers. The
    only personal option is the literal string `'personal'` — no family-member
    name is ever included."""
    return {
        **category_payload,
        "resolved_category": resolved_category,
        "cost_center_options": ["personal", *business_slugs],
    }
