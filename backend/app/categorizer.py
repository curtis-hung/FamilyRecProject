"""The categorization cascade (docs/architecture.md §3).

For each transaction the categorizer runs two sequential cascades; the entity
cascade can read the category the first cascade resolved (so a category-
conditioned geography rule like "NYC + Travel → Joint" can fire):

- **Category cascade**: recurring expectation → one-off rule → learned vendor
  map → sentinel.
- **Entity cascade**: recurring expectation → one-off rule → **geography rule**
  (slice 1A.8) → card default → sentinel.

Rule matching grammar: vendor pattern (substring / regex / exact) + optional
amount range (matched on the *magnitude* `abs(amount_cents)`) + optional account
constraint. Geography rules use a separate location grammar (parsed city/state vs
the rule's city + variants + state) — see `_geography_matches`. The Claude API
fallback (both cascades) arrives in slice 1A.9.

Precedence (§3.5): recurring expectations beat one-off rules. Within a kind, the
narrowest amount range wins, then the more specific account constraint, then the
higher priority. A genuine tie still applies the match but downgrades the flag to
yellow and records a `rule_conflict` event. Geography and card-default entity
tags are at-most-yellow — they're inferences the operator reviews (§3.4).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy.orm import Session

from app.models import (
    SENTINEL_CATEGORY_SLUG,
    CategorizationObject,
    Category,
    CostCenter,
    GeographyRule,
    LearnedVendorMap,
    sentinel_flag_color,
)

SENTINEL_PERSONAL_SLUG = "unassigned-personal"

_WS = re.compile(r"\s+")


def merchant_key(merchant: Optional[str]) -> Optional[str]:
    """Normalized key for the learned vendor map (lowercased, whitespace
    collapsed). Both the write side (override) and read side (cascade) use this
    so the same merchant string always maps to the same entry."""
    if not merchant:
        return None
    k = _WS.sub(" ", merchant).strip().lower()
    return k or None


def learned_confidence(occurrences: int) -> float:
    """A single confirmation is tentative (yellow); confidence climbs with
    repetition, reaching green (≥0.9) at the 3rd confirmation. Rounded to avoid
    float drift landing just under a threshold (0.7 + 0.1*2 == 0.8999…)."""
    return round(min(0.95, 0.7 + 0.1 * max(0, occurrences - 1)), 2)


def flag_for_confidence(conf: float) -> str:
    if conf >= 0.9:
        return "green"
    if conf >= 0.6:
        return "yellow"
    return "red"


@dataclass
class LearnedEntry:
    category_id: int
    occurrence_count: int
    row_id: int


@dataclass
class TxnFacts:
    """The minimal transaction facts the cascade needs."""

    merchant: Optional[str]
    description_raw: str
    description_normalized: str
    amount_cents: int
    account_id: int
    default_cost_center_id: Optional[int] = None  # the card's soft prior (§3.2 layer 4)
    location_city: Optional[str] = None  # parsed upstream (app/ingest/location.py)
    location_state: Optional[str] = None  # canonical 2-letter code, or None


@dataclass
class Sentinels:
    category_id: int
    category_flag: str
    cost_center_id: int
    cost_center_flag: str


@dataclass
class CategorizationResult:
    category_id: int
    category_flag: str
    categorizer_source: str
    categorizer_ref_id: Optional[int]
    categorizer_confidence: Optional[float]
    categorizer_explanation: Optional[str]

    cost_center_id: int
    entity_flag: str
    entity_source: str
    entity_ref_id: Optional[int]
    entity_confidence: Optional[float]
    entity_explanation: Optional[str]

    # ('rule_conflict', payload) events to persist against the transaction.
    events: list[tuple[str, dict]] = field(default_factory=list)


# ─── Loading ────────────────────────────────────────────────────────────────────


def load_rules(s: Session) -> list[CategorizationObject]:
    """Active rules only. Caller loads once and reuses across a batch."""
    return (
        s.query(CategorizationObject)
        .filter(CategorizationObject.is_active.is_(True))
        .all()
    )


def load_learned_map(s: Session) -> dict[str, LearnedEntry]:
    """The full learned vendor map, keyed by merchant_normalized."""
    return {
        m.merchant_normalized: LearnedEntry(m.category_id, m.occurrence_count, m.id)
        for m in s.query(LearnedVendorMap).all()
    }


def load_geography_rules(s: Session) -> list[GeographyRule]:
    """Active geography rules only. Caller loads once and reuses across a batch."""
    return s.query(GeographyRule).filter(GeographyRule.is_active.is_(True)).all()


def load_account_defaults(s: Session) -> dict[int, int]:
    """account_id → default_cost_center_id for cards that have one set."""
    from app.models import Account

    return {
        a.id: a.default_cost_center_id
        for a in s.query(Account).all()
        if a.default_cost_center_id is not None
    }


def load_sentinels(s: Session) -> Sentinels:
    cat = s.query(Category).filter_by(slug=SENTINEL_CATEGORY_SLUG).first()
    cc = s.query(CostCenter).filter_by(slug=SENTINEL_PERSONAL_SLUG).first()
    if cat is None or cc is None:
        raise RuntimeError("Sentinel category/cost-center missing; seed did not run.")
    return Sentinels(
        category_id=cat.id,
        category_flag=sentinel_flag_color(cat.slug),
        cost_center_id=cc.id,
        cost_center_flag=sentinel_flag_color(cc.slug),
    )


# ─── Matching ─────────────────────────────────────────────────────────────────


def _vendor_matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    pattern = rule.vendor_pattern.strip()
    if not pattern:
        return False
    merchant = (facts.merchant or "").strip()
    haystack = f"{merchant} {facts.description_raw}".lower()
    if rule.vendor_mode == "substring":
        return pattern.lower() in haystack
    if rule.vendor_mode == "exact":
        target = (merchant or facts.description_raw).strip().lower()
        return target == pattern.lower()
    if rule.vendor_mode == "regex":
        try:
            return re.search(pattern, facts.description_raw, re.IGNORECASE) is not None
        except re.error:
            return False  # an invalid regex simply never matches
    return False


def _amount_matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    mag = abs(facts.amount_cents)
    if rule.amount_min_cents is not None and mag < rule.amount_min_cents:
        return False
    if rule.amount_max_cents is not None and mag > rule.amount_max_cents:
        return False
    return True


def _account_ids(rule: CategorizationObject) -> list[int]:
    if not rule.account_ids:
        return []
    try:
        return [int(x) for x in json.loads(rule.account_ids)]
    except (ValueError, TypeError):
        return []


# The account ids a rule is limited to ([] = any account).
rule_account_ids = _account_ids

# categorizer_source / entity_source values that mean "an operator-authored rule".
RULE_SOURCES = ("recurring_expectation", "one_off_rule")


def _account_matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    ids = _account_ids(rule)
    return not ids or facts.account_id in ids


def _matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    return (
        _vendor_matches(rule, facts)
        and _amount_matches(rule, facts)
        and _account_matches(rule, facts)
    )


def matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    """Public alias for the rule-match predicate — used by the rule-preview API
    ("test against the last 50 transactions", §5.2)."""
    return _matches(rule, facts)


def _amount_span(rule: CategorizationObject) -> float:
    """Narrowness of the amount window; a rule with no range is the widest."""
    if rule.amount_min_cents is None and rule.amount_max_cents is None:
        return float("inf")
    lo = rule.amount_min_cents if rule.amount_min_cents is not None else 0
    hi = rule.amount_max_cents if rule.amount_max_cents is not None else 10**12
    return float(hi - lo)


def _specificity_key(rule: CategorizationObject) -> tuple:
    # Lower sorts first = more specific / preferred.
    return (
        _amount_span(rule),
        0 if _account_ids(rule) else 1,  # account-constrained beats "any"
        -rule.priority,
        rule.id,
    )


def _pick_best(
    matches: list[CategorizationObject],
) -> tuple[Optional[CategorizationObject], Optional[CategorizationObject]]:
    """Return (best, rival). ``rival`` is the runner-up when the top two are
    equally specific (a conflict: best wins only on the id tiebreaker), else None."""
    if not matches:
        return None, None
    ordered = sorted(matches, key=_specificity_key)
    best = ordered[0]
    if len(ordered) > 1:
        # Ignore the id tiebreaker when deciding "equally specific".
        if _specificity_key(best)[:3] == _specificity_key(ordered[1])[:3]:
            return best, ordered[1]
    return best, None


def _conflict_note(rival: CategorizationObject) -> str:
    """Appended to a rule match's explanation when another rule ties it."""
    return f" Ties with the rule '{rival.name}' (equally specific) — check which one should apply."


def _conflict_payload(axis: str, best: CategorizationObject, rival: CategorizationObject) -> dict:
    return {
        "axis": axis,
        "rule_id": best.id,
        "name": best.name,
        "tied_rule_id": rival.id,
        "tied_name": rival.name,
    }


# ─── Geography matching (entity-cascade layer 3, §3.2 / §3.3) ──────────────────


def _geography_matches(
    rule: GeographyRule, facts: TxnFacts, resolved_category_id: int
) -> bool:
    """A geography rule fires when the parsed location satisfies it and (if the
    rule is category-conditioned) the category cascade resolved to that category.

    Match logic (§3.3): parsed_state == match_state (or the rule sets no state),
    AND lowercase(parsed_city) is in the lowercase set of
    {match_city} ∪ match_city_variants (or the rule sets no city). A rule with
    neither city nor state set never matches (it would attribute everything).
    """
    if facts.location_city is None and facts.location_state is None:
        return False

    if rule.match_category_id is not None and rule.match_category_id != resolved_category_id:
        return False

    has_state = bool(rule.match_state)
    has_city = bool(rule.match_city) or bool(rule.match_city_variants)
    if not has_state and not has_city:
        return False

    if has_state:
        if facts.location_state is None or facts.location_state.upper() != rule.match_state.upper():
            return False

    if has_city:
        if facts.location_city is None:
            return False
        accepted = set()
        if rule.match_city:
            accepted.add(rule.match_city.strip().lower())
        if rule.match_city_variants:
            try:
                accepted.update(
                    str(v).strip().lower() for v in json.loads(rule.match_city_variants) if str(v).strip()
                )
            except (ValueError, TypeError):
                pass
        if facts.location_city.strip().lower() not in accepted:
            return False

    return True


def _geography_specificity(rule: GeographyRule) -> tuple:
    """Lower sorts first = more specific = wins. Most conditions set wins; a
    category-conditioned rule beats a location-only one; then explicit priority,
    then id for a stable tiebreak."""
    conditions = (
        (1 if rule.match_category_id is not None else 0)
        + (1 if rule.match_state else 0)
        + (1 if (rule.match_city or rule.match_city_variants) else 0)
    )
    return (-conditions, -rule.priority, rule.id)


def _match_geography(
    geo_rules: list[GeographyRule], facts: TxnFacts, resolved_category_id: int
) -> Optional[GeographyRule]:
    matches = [r for r in geo_rules if _geography_matches(r, facts, resolved_category_id)]
    if not matches:
        return None
    return sorted(matches, key=_geography_specificity)[0]


# ─── Cascade ──────────────────────────────────────────────────────────────────


def _resolve_axis(
    matching: list[CategorizationObject], attr: str
) -> tuple[Optional[CategorizationObject], str, Optional[CategorizationObject]]:
    """Best matching rule that *sets* this axis (recurring beats one-off).

    `attr` is 'category_id' or 'cost_center_id'. A rule that leaves the axis
    NULL doesn't compete for it, so each axis is resolved independently — a
    category-only rule and a cost-center-only rule can both fire on one row.
    """
    rec = [r for r in matching if r.kind == "recurring_expectation" and getattr(r, attr) is not None]
    best_rec, rec_conflict = _pick_best(rec)
    if best_rec is not None:
        return best_rec, "recurring_expectation", rec_conflict
    one = [r for r in matching if r.kind == "one_off_rule" and getattr(r, attr) is not None]
    best_one, one_conflict = _pick_best(one)
    if best_one is not None:
        return best_one, "one_off_rule", one_conflict
    return None, "", None


def categorize(
    facts: TxnFacts,
    rules: list[CategorizationObject],
    learned_map: dict[str, LearnedEntry],
    sentinels: Sentinels,
    geo_rules: Optional[list[GeographyRule]] = None,
) -> CategorizationResult:
    matching = [r for r in rules if _matches(r, facts)]
    geo_rules = geo_rules or []
    events: list[tuple[str, dict]] = []

    # ── Category axis: rules → learned vendor map → sentinel ──
    cat_rule, cat_source, cat_conflict = _resolve_axis(matching, "category_id")
    learned = learned_map.get(merchant_key(facts.merchant) or "")
    if cat_rule is not None:
        category_id = cat_rule.category_id
        category_flag = "yellow" if cat_conflict else "green"
        categorizer_source = cat_source
        categorizer_ref_id: Optional[int] = cat_rule.id
        categorizer_confidence: Optional[float] = 1.0
        categorizer_explanation = f"Matched {cat_source.replace('_', ' ')} '{cat_rule.name}'."
        if cat_conflict:
            categorizer_explanation += _conflict_note(cat_conflict)
            events.append(("rule_conflict", _conflict_payload("category", cat_rule, cat_conflict)))
    elif learned is not None:
        conf = learned_confidence(learned.occurrence_count)
        category_id = learned.category_id
        category_flag = flag_for_confidence(conf)
        categorizer_source = "learned_vendor_map"
        categorizer_ref_id = learned.row_id
        categorizer_confidence = conf
        categorizer_explanation = (
            f"Learned from {learned.occurrence_count} past categorization(s) of this merchant."
        )
    else:
        category_id = sentinels.category_id
        category_flag = sentinels.category_flag
        categorizer_source = "sentinel"
        categorizer_ref_id = None
        categorizer_confidence = None
        categorizer_explanation = "No rule matched yet; awaiting categorization."

    # ── Entity axis: rules → card default → sentinel (geography is a later slice) ──
    ent_rule, ent_source, ent_conflict = _resolve_axis(matching, "cost_center_id")
    if ent_rule is not None:
        cost_center_id = ent_rule.cost_center_id
        entity_flag = "yellow" if ent_conflict else "green"
        entity_source = ent_source
        entity_ref_id: Optional[int] = ent_rule.id
        entity_confidence: Optional[float] = 1.0
        entity_explanation = f"Matched {ent_source.replace('_', ' ')} '{ent_rule.name}'."
        if ent_conflict:
            entity_explanation += _conflict_note(ent_conflict)
            events.append(("rule_conflict", _conflict_payload("entity", ent_rule, ent_conflict)))
        # A recurring expectation on an unexpected card still matches, but yellow (§3.2).
        if (
            ent_source == "recurring_expectation"
            and ent_rule.expected_card_id is not None
            and ent_rule.expected_card_id != facts.account_id
        ):
            entity_flag = "yellow"
            entity_explanation += " Landed on an unexpected card."
    elif (geo := _match_geography(geo_rules, facts, category_id)) is not None:
        # Geography rule (§3.2 layer 3): wins over the card default, loses to any
        # rule above. Always at-most-yellow — location is always reviewable
        # (§3.4), never silently confirmed (house rules: location inference).
        cost_center_id = geo.cost_center_id
        entity_flag = "yellow"
        entity_source = "geography_rule"
        entity_ref_id = geo.id
        entity_confidence = 0.7
        loc = ", ".join(p for p in (facts.location_city, facts.location_state) if p)
        label = geo.name or f"{geo.match_city or geo.match_state}"
        entity_explanation = f"Location '{loc}' matched the location rule '{label}'."
    elif facts.default_cost_center_id is not None:
        # Card default: a soft prior, never an override — only used when no rule
        # filled the entity axis. At most yellow regardless of confidence (§3.2/§3.4).
        cost_center_id = facts.default_cost_center_id
        entity_flag = "yellow"
        entity_source = "card_default"
        entity_ref_id = facts.account_id
        entity_confidence = 0.6
        entity_explanation = "From this card's default cost center — confirm if it differs."
    else:
        cost_center_id = sentinels.cost_center_id
        entity_flag = sentinels.cost_center_flag
        entity_source = "sentinel"
        entity_ref_id = None
        entity_confidence = None
        entity_explanation = "No rule matched yet; awaiting attribution."

    return CategorizationResult(
        category_id=category_id,
        category_flag=category_flag,
        categorizer_source=categorizer_source,
        categorizer_ref_id=categorizer_ref_id,
        categorizer_confidence=categorizer_confidence,
        categorizer_explanation=categorizer_explanation,
        cost_center_id=cost_center_id,
        entity_flag=entity_flag,
        entity_source=entity_source,
        entity_ref_id=entity_ref_id,
        entity_confidence=entity_confidence,
        entity_explanation=entity_explanation,
        events=events,
    )
