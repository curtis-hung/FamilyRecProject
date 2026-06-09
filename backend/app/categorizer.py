"""The categorization cascade (slice 1A.5 — layers 1–2).

For each transaction the categorizer runs two sequential cascades
(docs/architecture.md §3):

- **Category cascade**: recurring expectation → one-off rule → sentinel.
- **Entity cascade**: the rule that set the category also sets the cost center
  (both kinds carry a category *and* a cost center), else sentinel.

Matching grammar this slice: vendor pattern (substring / regex / exact) +
optional amount range (matched on the *magnitude* `abs(amount_cents)`) + optional
account constraint. Location- and category-conditioned matching (one-off rules)
and the geography layer arrive in slice 1A.7; the learned vendor map is 1A.6;
the Claude API fallback is 1A.8.

Precedence (§3.5): recurring expectations beat one-off rules. Within a kind, the
narrowest amount range wins, then the more specific account constraint, then the
higher priority. A genuine tie still applies the match but downgrades the flag to
yellow and records a `rule_conflict` event.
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
    sentinel_flag_color,
)

SENTINEL_PERSONAL_SLUG = "unassigned-personal"


@dataclass
class TxnFacts:
    """The minimal transaction facts the cascade needs."""

    merchant: Optional[str]
    description_raw: str
    description_normalized: str
    amount_cents: int
    account_id: int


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


def _account_matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    ids = _account_ids(rule)
    return not ids or facts.account_id in ids


def _matches(rule: CategorizationObject, facts: TxnFacts) -> bool:
    return (
        _vendor_matches(rule, facts)
        and _amount_matches(rule, facts)
        and _account_matches(rule, facts)
    )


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
) -> tuple[Optional[CategorizationObject], bool]:
    """Return (best, is_conflict). Conflict = the top two are equally specific."""
    if not matches:
        return None, False
    ordered = sorted(matches, key=_specificity_key)
    best = ordered[0]
    if len(ordered) > 1:
        # Ignore the id tiebreaker when deciding "equally specific".
        if _specificity_key(best)[:3] == _specificity_key(ordered[1])[:3]:
            return best, True
    return best, False


# ─── Cascade ──────────────────────────────────────────────────────────────────


def _resolve_axis(
    matching: list[CategorizationObject], attr: str
) -> tuple[Optional[CategorizationObject], str, bool]:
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
    return None, "", False


def categorize(
    facts: TxnFacts, rules: list[CategorizationObject], sentinels: Sentinels
) -> CategorizationResult:
    matching = [r for r in rules if _matches(r, facts)]
    events: list[tuple[str, dict]] = []

    # ── Category axis ──
    cat_rule, cat_source, cat_conflict = _resolve_axis(matching, "category_id")
    if cat_rule is not None:
        category_id = cat_rule.category_id
        category_flag = "yellow" if cat_conflict else "green"
        categorizer_source = cat_source
        categorizer_ref_id: Optional[int] = cat_rule.id
        categorizer_confidence: Optional[float] = 1.0
        categorizer_explanation = f"Matched {cat_source.replace('_', ' ')} '{cat_rule.name}'."
        if cat_conflict:
            events.append(("rule_conflict", {"axis": "category", "rule_id": cat_rule.id, "name": cat_rule.name}))
    else:
        category_id = sentinels.category_id
        category_flag = sentinels.category_flag
        categorizer_source = "sentinel"
        categorizer_ref_id = None
        categorizer_confidence = None
        categorizer_explanation = "No rule matched yet; awaiting categorization."

    # ── Entity axis (independent of the category axis) ──
    ent_rule, ent_source, ent_conflict = _resolve_axis(matching, "cost_center_id")
    if ent_rule is not None:
        cost_center_id = ent_rule.cost_center_id
        entity_flag = "yellow" if ent_conflict else "green"
        entity_source = ent_source
        entity_ref_id: Optional[int] = ent_rule.id
        entity_confidence: Optional[float] = 1.0
        entity_explanation = f"Matched {ent_source.replace('_', ' ')} '{ent_rule.name}'."
        if ent_conflict:
            events.append(("rule_conflict", {"axis": "entity", "rule_id": ent_rule.id, "name": ent_rule.name}))
        # A recurring expectation on an unexpected card still matches, but yellow (§3.2).
        if (
            ent_source == "recurring_expectation"
            and ent_rule.expected_card_id is not None
            and ent_rule.expected_card_id != facts.account_id
        ):
            entity_flag = "yellow"
            entity_explanation += " Landed on an unexpected card."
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
