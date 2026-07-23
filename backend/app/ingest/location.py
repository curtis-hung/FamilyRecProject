"""Location parsing utility (docs/architecture.md §3.3.1, slice 1A.8).

Turns a bank's ``description_raw`` into ``(parsed_city, parsed_state)``,
normalizing the state to a canonical 2-letter code **exactly once, here**. The
full 50-states + DC mapping lives in this module, never in any geography rule —
a rule's ``match_state`` is always already a 2-letter code.

This sits upstream of the geography-rules cascade layer: ingest parses each row
and stores the result on ``transactions.location_city`` / ``location_state``, and
the geography layer (app/categorizer.py) reads those stored values back.

Why a heuristic, and what its failure mode is
---------------------------------------------
US bank descriptions are unstructured: the merchant, an optional store number,
the city, and the state are concatenated with no reliable delimiter. Perfectly
segmenting the city out of free text is not solvable cleanly. We therefore use a
deliberately *conservative* heuristic:

- The location is a **trailing** token (US banks append it at the end), so we
  only look at the end of the string.
- The state is recognized as either a 2-letter code or a full state name.
- The city is the run of UPPERCASE alphabetic words immediately preceding the
  state (capped at 3 words). Banks emit the appended city/state in upper case;
  the run stops at the first token that isn't all-caps-alpha (a mixed-case
  merchant word, or a token with digits like a store number ``#123``).

The important property is the **direction of the error**: when the heuristic is
unsure or the merchant text bleeds into the run, it *over-captures* (e.g.
``"WHOLE FOODS BROOKLYN"``), which then simply fails to match any geography
rule's city/variant list — so the row falls through to the card default or
sentinel. A miss is safe (no attribution); a *false* match would mis-attribute
money, which this design avoids. Geography matches are yellow-flagged and
operator-reviewable regardless.
"""

from __future__ import annotations

import re
from typing import Optional

# Canonical 2-letter code → full state name (50 states + DC). The reverse map is
# derived below. This is the single source of truth for state normalization.
_ABBR_TO_NAME = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana",
    "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_VALID_ABBRS = set(_ABBR_TO_NAME)
_NAME_TO_ABBR = {name.lower(): abbr for abbr, name in _ABBR_TO_NAME.items()}

# Full state names sorted longest-first so "New York" wins over a hypothetical
# shorter prefix when scanning. Used to build the trailing-name regex.
_NAMES_ALT = "|".join(
    re.escape(n) for n in sorted(_ABBR_TO_NAME.values(), key=len, reverse=True)
)

_WS = re.compile(r"\s+")
# An optional trailing ZIP (and country) we strip before looking for the state,
# e.g. "BROOKLYN NY 11201" or "BROOKLYN NY 11201-1234 USA".
_TRAILING_NOISE = re.compile(r"(?:\s+(?:\d{5}(?:-\d{4})?|USA|US))+\s*$", re.IGNORECASE)
# City = up to 3 trailing words before the state, in one of two shapes (tried in
# this order):
#   1. ALL-CAPS words — the classic bank shape, e.g. "SAN FRANCISCO CA". Each
#      word is >= 2 chars (apostrophes/periods/hyphens allowed inside).
#   2. Title-case words — e.g. "Hobbs NM", "New York NY". A Title-case word must
#      contain a lowercase letter, so the run naturally stops at an ALL-CAPS
#      merchant token: "BAYOU ROOFING LLC Hobbs NM" yields "Hobbs", not the
#      merchant. (Mixed-case exports used to parse to nothing at all.)
_CAPS_WORD = r"[A-Z][A-Z.'\-]+"
_TITLE_WORD = r"[A-Z][a-z]+(?:['.\-][A-Za-z]+)*"
_TRAILING_CAPS_CITY_STATE = re.compile(
    rf"(?P<city>{_CAPS_WORD}(?:\s+{_CAPS_WORD}){{0,2}})\s+(?P<state>[A-Z]{{2}})$"
)
_TRAILING_TITLE_CITY_STATE = re.compile(
    rf"(?P<city>{_TITLE_WORD}(?:\s+{_TITLE_WORD}){{0,2}})\s+(?P<state>[A-Z]{{2}})$"
)
# Comma form: "..., City, ST" or "..., City, New York" — the city is the segment
# right before the final comma+state, which may be mixed case.
_COMMA_CITY_STATE = re.compile(
    rf"(?P<city>[A-Za-z][A-Za-z.'\- ]*?)\s*,\s*(?P<state>[A-Za-z]{{2}}|{_NAMES_ALT})$",
    re.IGNORECASE,
)


def normalize_state(token: Optional[str]) -> Optional[str]:
    """Return the canonical 2-letter code for a state token, or None.

    Accepts both ``"NY"`` and ``"New York"`` (any case). This is the only place
    state normalization happens (§3.3.1).
    """
    if not token:
        return None
    t = token.strip()
    if t.upper() in _VALID_ABBRS:
        return t.upper()
    return _NAME_TO_ABBR.get(t.lower())


def _clean_city(city: str) -> Optional[str]:
    c = _WS.sub(" ", city).strip(" ,").strip()
    return c or None


def _extract(text: str) -> tuple[Optional[str], Optional[str]]:
    """Pull a trailing ``(city, state)`` out of one already-noise-stripped
    string, or ``(None, None)``. Tries the comma form (strongest signal), then an
    ALL-CAPS city run, then a Title-case run."""
    if not text:
        return (None, None)

    # Comma form first — an explicit delimiter is the strongest signal, and it
    # tolerates mixed case and full state names.
    m = _COMMA_CITY_STATE.search(text)
    if m:
        state = normalize_state(m.group("state"))
        city = _clean_city(m.group("city"))
        if state and city:
            # The city segment may still carry a leading merchant; keep only the
            # last 3 words to stay consistent with the space-form cap.
            return (" ".join(city.split()[-3:]), state)

    # Space form: trailing 2-letter state preceded by a city run — ALL-CAPS
    # first (unchanged behaviour), then Title-case as a fallback for mixed-case
    # exports.
    for pattern in (_TRAILING_CAPS_CITY_STATE, _TRAILING_TITLE_CITY_STATE):
        m = pattern.search(text)
        if m:
            state = normalize_state(m.group("state"))
            city = _clean_city(m.group("city"))
            if state and city:
                return (city, state)

    return (None, None)


def parse_location(
    description_raw: Optional[str], merchant: Optional[str] = None
) -> tuple[Optional[str], Optional[str]]:
    """Extract ``(city, state)`` from a raw description.

    ``state`` is a canonical 2-letter code (or None). ``city`` is the raw
    extracted string preserved verbatim for case-insensitive variant matching in
    the rule layer (e.g. ``"BROOKLYN"`` or ``"Hobbs"``). Returns ``(None, None)``
    when no recognizable trailing location is found.

    When ``merchant`` is given and the description begins with it (many banks
    emit ``"<MERCHANT> <CITY> <ST>"``), the parser *prefers* the result of
    dropping that prefix — it stops an all-caps merchant from bleeding into an
    all-caps city run, e.g. ``("WHOLE FOODS MKT SAN FRANCISCO CA", "WHOLE FOODS
    MKT")`` → ``"SAN FRANCISCO"`` not ``"MKT SAN FRANCISCO"``.

    But the merchant *guess* can be the whole description (``best_effort_merchant``
    returns the primary column verbatim), which would strip the location away
    entirely. So the strip is **non-destructive**: we use it only when it still
    yields a location, otherwise we parse the full description.
    """
    if not description_raw:
        return (None, None)
    full = _TRAILING_NOISE.sub("", _WS.sub(" ", description_raw).strip()).strip()
    if not full:
        return (None, None)

    # Prefer the merchant-stripped parse when it finds something…
    if merchant:
        m = _WS.sub(" ", merchant).strip()
        if m and full.lower().startswith(m.lower()):
            stripped = _TRAILING_NOISE.sub("", full[len(m):].strip()).strip()
            city, state = _extract(stripped)
            if city and state:
                return (city, state)

    # …otherwise fall back to the full description (the merchant guess may have
    # swallowed the location).
    return _extract(full)
