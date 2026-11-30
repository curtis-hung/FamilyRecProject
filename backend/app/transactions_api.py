"""Transactions REST resource — powers the grid (slice 1A.4).

Endpoints:
- ``GET /api/transactions`` — filtered, paginated list of grid-ready rows
  (each row already carries the account / category / cost-center display fields
  the grid needs, so the frontend doesn't join client-side).
- ``GET /api/transactions/flag-counts`` — red / yellow / green totals for the
  flag dock.
- ``PATCH /api/transactions/{id}`` — manual override of category and/or cost
  center. This is the single backend path for every user edit (inline grid edit
  now, side panel later): it stamps the edited axis as ``manual_user`` /
  confidence 1.0 / green and writes a ``transaction_events`` audit row.
- ``POST /api/transactions/bulk`` — apply the same override to many rows at once
  (the grid's bulk-apply toolbar).

Flag filtering (``_apply_flag_filter``) and the dock counts query the indexed
``flag_color_effective`` generated column directly. The per-row output still
computes the effective colour in Python (``_serialize``) so an in-flight edit is
reflected without a DB refresh; both agree by construction.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, model_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import categorizer
from app.db import get_session
from app.ingest.central import CENTRAL_ACCOUNT_SOURCE
from app.ingest.location import parse_location
from app.ingest.service import NormalizedRow
from app.models import (
    Account,
    CategorizationObject,
    Category,
    CostCenter,
    GeographyRule,
    LearnedVendorMap,
    Transaction,
    TransactionEvent,
    sentinel_flag_color,
)

router = APIRouter(prefix="/api/transactions", tags=["transactions"])

_FLAG_RANK = {"green": 0, "yellow": 1, "red": 2}


def _effective(category_flag: str, entity_flag: str) -> str:
    return category_flag if _FLAG_RANK[category_flag] >= _FLAG_RANK[entity_flag] else entity_flag


# ─── Output shape ──────────────────────────────────────────────────────────────


class TransactionOut(BaseModel):
    id: int
    posted_date: date
    transaction_date: date
    amount_cents: int
    currency: str
    description_raw: str
    merchant: Optional[str] = None
    location_city: Optional[str] = None
    location_state: Optional[str] = None
    notes: Optional[str] = None

    account_id: int
    account_display_name: str
    account_bank: Optional[str] = None
    account_last4: Optional[str] = None

    category_id: int
    category_name: str
    cost_center_id: int
    cost_center_name: str
    cost_center_kind: str  # 'personal' | 'business' → drives the Person/Business badge

    category_flag: str
    entity_flag: str
    flag_color_effective: str

    categorizer_source: str
    entity_source: str


class TransactionList(BaseModel):
    rows: list[TransactionOut]
    total: int
    limit: int
    offset: int


def _serialize(t: Transaction, acct: Account, cat: Category, cc: CostCenter) -> TransactionOut:
    return TransactionOut(
        id=t.id,
        posted_date=t.posted_date,
        transaction_date=t.transaction_date,
        amount_cents=t.amount_cents,
        currency=t.currency,
        description_raw=t.description_raw,
        merchant=t.merchant,
        location_city=t.location_city,
        location_state=t.location_state,
        notes=t.notes,
        account_id=acct.id,
        account_display_name=acct.display_name,
        account_bank=acct.bank,
        account_last4=acct.last4,
        category_id=cat.id,
        category_name=cat.name,
        cost_center_id=cc.id,
        cost_center_name=cc.name,
        cost_center_kind=cc.kind,
        category_flag=t.category_flag,
        entity_flag=t.entity_flag,
        flag_color_effective=_effective(t.category_flag, t.entity_flag),
        categorizer_source=t.categorizer_source,
        entity_source=t.entity_source,
    )


# ─── Filtering ─────────────────────────────────────────────────────────────────


def _apply_flag_filter(q, flag: str):
    """`flag` ∈ {all, review, red, yellow, green}. Filters on the indexed
    `flag_color_effective` generated column (the more severe of the two
    sub-flags), so the operator's default "review" view uses the index instead of
    scanning. 'review' (default) = the daily queue: anything not fully green."""
    eff = Transaction.flag_color_effective
    if flag == "all":
        return q
    if flag == "red":
        return q.filter(eff == "red")
    if flag == "green":
        return q.filter(eff == "green")
    if flag == "yellow":
        return q.filter(eff == "yellow")
    # default: review = yellow + red. Expressed as IN (not `!= 'green'`) because
    # SQLite can use the index for IN but never for `!=` — and the column only
    # ever holds these three values, so the two are equivalent.
    return q.filter(eff.in_(["yellow", "red"]))


@router.get("", response_model=TransactionList)
def list_transactions(
    flag: Annotated[str, Query(pattern="^(all|review|red|yellow|green)$")] = "review",
    account_id: Optional[int] = None,
    category_id: Optional[int] = None,
    cost_center_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    q: Optional[str] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
    offset: Annotated[int, Query(ge=0)] = 0,
    s: Session = Depends(get_session),
) -> TransactionList:
    base = s.query(Transaction)
    base = _apply_flag_filter(base, flag)
    if account_id is not None:
        base = base.filter(Transaction.account_id == account_id)
    if category_id is not None:
        base = base.filter(Transaction.category_id == category_id)
    if cost_center_id is not None:
        base = base.filter(Transaction.cost_center_id == cost_center_id)
    if date_from is not None:
        base = base.filter(Transaction.posted_date >= date_from)
    if date_to is not None:
        base = base.filter(Transaction.posted_date <= date_to)
    if q:
        needle = f"%{q.strip().lower()}%"
        base = base.filter(
            or_(
                Transaction.description_normalized.like(needle),
                func.lower(Transaction.merchant).like(needle),
            )
        )

    total = base.with_entities(func.count(Transaction.id)).scalar() or 0
    txns = (
        base.order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )

    # Resolve the display dimensions in bulk to avoid N+1 lookups.
    accounts = {a.id: a for a in s.query(Account).all()}
    categories = {c.id: c for c in s.query(Category).all()}
    cost_centers = {c.id: c for c in s.query(CostCenter).all()}
    rows = [
        _serialize(t, accounts[t.account_id], categories[t.category_id], cost_centers[t.cost_center_id])
        for t in txns
    ]
    return TransactionList(rows=rows, total=total, limit=limit, offset=offset)


# ─── Flag counts (dock) ────────────────────────────────────────────────────────


class FlagCounts(BaseModel):
    red: int
    yellow: int
    green: int
    total: int


@router.get("/flag-counts", response_model=FlagCounts)
def flag_counts(
    account_id: Optional[int] = None,
    cost_center_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    s: Session = Depends(get_session),
) -> FlagCounts:
    q = s.query(Transaction.flag_color_effective, func.count(Transaction.id))
    if account_id is not None:
        q = q.filter(Transaction.account_id == account_id)
    if cost_center_id is not None:
        q = q.filter(Transaction.cost_center_id == cost_center_id)
    if date_from is not None:
        q = q.filter(Transaction.posted_date >= date_from)
    if date_to is not None:
        q = q.filter(Transaction.posted_date <= date_to)
    rows = q.group_by(Transaction.flag_color_effective).all()
    counts = {"red": 0, "yellow": 0, "green": 0}
    for color, n in rows:
        counts[color] += n
    total = sum(counts.values())
    return FlagCounts(red=counts["red"], yellow=counts["yellow"], green=counts["green"], total=total)


# ─── Per-transaction detail (the "Why?" panel) ─────────────────────────────────


class EventOut(BaseModel):
    kind: str
    payload: Optional[dict] = None
    created_at: datetime


class TransactionDetailOut(TransactionOut):
    categorizer_ref_id: Optional[int] = None
    categorizer_ref_name: Optional[str] = None
    categorizer_confidence: Optional[float] = None
    categorizer_explanation: Optional[str] = None
    entity_ref_id: Optional[int] = None
    entity_ref_name: Optional[str] = None
    entity_confidence: Optional[float] = None
    entity_explanation: Optional[str] = None
    events: list[EventOut] = []
    # Reimbursement-account rows behave a little differently in the Why panel
    # (rules from it suggest a short pattern; split portions point to Reconcile).
    reimbursement_account: bool = False
    split_portion: bool = False


def _ref_name(s: Session, source: str, ref_id: Optional[int]) -> Optional[str]:
    if ref_id is None:
        return None
    if source in ("recurring_expectation", "one_off_rule"):
        r = s.get(CategorizationObject, ref_id)
        return r.name if r else None
    if source == "learned_vendor_map":
        m = s.get(LearnedVendorMap, ref_id)
        return m.merchant_normalized if m else None
    if source == "card_default":
        a = s.get(Account, ref_id)
        return a.display_name if a else None
    if source == "geography_rule":
        g = s.get(GeographyRule, ref_id)
        if g is None:
            return None
        return g.name or g.match_city or g.match_state
    if source == "deposit_map":  # a learned payer → building attribution (Reconcile)
        from app.models import DepositAttributionMap

        m = s.get(DepositAttributionMap, ref_id)
        return m.payer_key if m else None
    if source == "central_deposit":  # matched a building's name in the deposit
        c = s.get(CostCenter, ref_id)
        return c.name if c else None
    return None


def _detail(s: Session, t: Transaction) -> TransactionDetailOut:
    base = _serialize(
        t, s.get(Account, t.account_id), s.get(Category, t.category_id), s.get(CostCenter, t.cost_center_id)
    )
    events = (
        s.query(TransactionEvent)
        .filter_by(transaction_id=t.id)
        .order_by(TransactionEvent.created_at.desc(), TransactionEvent.id.desc())
        .all()
    )
    return TransactionDetailOut(
        **base.model_dump(),
        categorizer_ref_id=t.categorizer_ref_id,
        categorizer_ref_name=_ref_name(s, t.categorizer_source, t.categorizer_ref_id),
        categorizer_confidence=t.categorizer_confidence,
        categorizer_explanation=t.categorizer_explanation,
        entity_ref_id=t.entity_ref_id,
        entity_ref_name=_ref_name(s, t.entity_source, t.entity_ref_id),
        entity_confidence=t.entity_confidence,
        entity_explanation=t.entity_explanation,
        events=[
            EventOut(
                kind=e.kind,
                payload=json.loads(e.payload_json) if e.payload_json else None,
                created_at=e.created_at,
            )
            for e in events
        ],
        reimbursement_account=t.source == CENTRAL_ACCOUNT_SOURCE,
        split_portion=t.deposit_split_id is not None,
    )


@router.get("/{txn_id}", response_model=TransactionDetailOut)
def get_transaction(txn_id: int, s: Session = Depends(get_session)) -> TransactionDetailOut:
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return _detail(s, t)


@router.post("/{txn_id}/classify", response_model=TransactionDetailOut)
def classify_transaction(txn_id: int, s: Session = Depends(get_session)) -> TransactionDetailOut:
    """"Ask AI": run the Claude fallback on this one row (force — re-asks even if a
    rule/learned guess already filled an axis, but never overrides a manual edit).
    400 if no Anthropic key is configured."""
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    from app import claude_classify

    if claude_classify.get_api_key(s) is None:
        raise HTTPException(
            status_code=400, detail="Add an Anthropic API key in Settings → AI to use Ask AI."
        )
    classifier = claude_classify.build_classifier(s)
    if classifier is None:
        raise HTTPException(
            status_code=400,
            detail="Couldn't start the AI client. Install it with `make setup`, then restart the backend.",
        )
    outcome = classifier.classify_txn(s, t, force=True)
    s.flush()
    if outcome.errored and not outcome.changed:
        raise HTTPException(
            status_code=502,
            detail="The AI request didn't return a result — check your API key, model, and connection, then try again.",
        )
    return _detail(s, t)


# ─── Manual override (single + bulk) ───────────────────────────────────────────


class OverrideBody(BaseModel):
    category_id: Optional[int] = None
    cost_center_id: Optional[int] = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "OverrideBody":
        if self.category_id is None and self.cost_center_id is None:
            raise ValueError("Provide category_id and/or cost_center_id")
        return self


class BulkOverrideBody(OverrideBody):
    ids: list[int]

    @model_validator(mode="after")
    def _has_ids(self) -> "BulkOverrideBody":
        if not self.ids:
            raise ValueError("ids must be non-empty")
        return self


def _apply_override(
    s: Session, t: Transaction, category_id: Optional[int], cost_center_id: Optional[int]
) -> Optional[str]:
    """Apply a manual override to one transaction and record an audit event.
    Returns the merchant key that was taught to the learned map (if any), so the
    caller can propagate the learning to other same-merchant rows.

    The user is the authority, so a manual edit to a *real* category/cost-center
    becomes manual_user / 1.0 / green (docs/architecture.md §3.4, §4.3). But the
    §3.4 exception "any sentinel is red" wins: manually choosing a sentinel
    means "still unresolved", so that axis stays red and remains in the review
    queue.
    """
    changes: dict[str, dict] = {}
    taught_key: Optional[str] = None
    if category_id is not None and category_id != t.category_id:
        cat = s.get(Category, category_id)
        is_sentinel = bool(cat and cat.is_sentinel)
        changes["category"] = {"from": t.category_id, "to": category_id}
        t.category_id = category_id
        t.category_flag = sentinel_flag_color(cat.slug) if is_sentinel else "green"
        t.categorizer_source = "manual_user"
        t.categorizer_confidence = None if is_sentinel else 1.0
        t.categorizer_ref_id = None
        t.categorizer_explanation = (
            "Manually set to a sentinel (still to resolve)." if is_sentinel else "Set manually by the operator."
        )
        # Teach the learned vendor map (merchant → category) from this
        # confirmation, unless it's a sentinel (§3.1 layer 3, §5.3).
        if not is_sentinel:
            taught_key = _learn_vendor_category(s, t.merchant, category_id)
    if cost_center_id is not None and cost_center_id != t.cost_center_id:
        cc = s.get(CostCenter, cost_center_id)
        is_sentinel = bool(cc and cc.is_sentinel)
        changes["cost_center"] = {"from": t.cost_center_id, "to": cost_center_id}
        t.cost_center_id = cost_center_id
        t.entity_flag = sentinel_flag_color(cc.slug) if is_sentinel else "green"
        t.entity_source = "manual_user"
        t.entity_confidence = None if is_sentinel else 1.0
        t.entity_ref_id = None
        t.entity_explanation = (
            "Manually set to a sentinel (still to resolve)." if is_sentinel else "Set manually by the operator."
        )
    if changes:
        s.add(
            TransactionEvent(
                transaction_id=t.id,
                kind="manual_override",
                payload_json=json.dumps(changes),
            )
        )
    return taught_key


def _learn_vendor_category(s: Session, merchant: Optional[str], category_id: int) -> Optional[str]:
    """Upsert the learned vendor map from a confirmed merchant → category and
    return the merchant key (or None if the merchant was empty). Same category →
    bump the count (more confident); different category → relearn, count = 1."""
    key = categorizer.merchant_key(merchant)
    if not key:
        return None
    entry = s.query(LearnedVendorMap).filter_by(merchant_normalized=key).first()
    if entry is None:
        s.add(LearnedVendorMap(merchant_normalized=key, category_id=category_id, occurrence_count=1))
    elif entry.category_id == category_id:
        entry.occurrence_count += 1
    else:
        entry.category_id = category_id
        entry.occurrence_count = 1
    # Flush so that a later row in the SAME bulk batch (e.g. 10 rows of the same
    # merchant) sees this entry instead of inserting a duplicate.
    s.flush()
    return key


def _validate_targets(
    s: Session, category_id: Optional[int], cost_center_id: Optional[int]
) -> None:
    if category_id is not None and s.get(Category, category_id) is None:
        raise HTTPException(status_code=400, detail=f"Category not found: {category_id}")
    if cost_center_id is not None:
        cc = s.get(CostCenter, cost_center_id)
        if cc is None:
            raise HTTPException(status_code=400, detail=f"Cost center not found: {cost_center_id}")


def _only_rule_axes(
    t: Transaction, res: categorizer.CategorizationResult, rule
) -> categorizer.CategorizationResult:
    """``res`` with every axis that ``rule`` did NOT win put back to the row's
    current tags — so applying one new rule never disturbs AI / learned /
    default tags, nor re-asserts an older rule's choice on an axis the new rule
    says nothing about. Normal precedence still decides whether it wins.

    One exception: when the new rule sets an axis and *ties* the rule already
    stored there (same winner, now flagged yellow as a conflict), the row keeps
    its tag but takes the yellow flag, so the clash shows up for review."""
    import dataclasses

    def won(source: str, ref_id: Optional[int]) -> bool:
        return source in categorizer.RULE_SOURCES and ref_id == rule.id

    def tied(source, ref_id, flag, stored_source, stored_ref, sets_axis) -> bool:
        return (
            sets_axis
            and source in categorizer.RULE_SOURCES
            and (source, ref_id) == (stored_source, stored_ref)
            and flag == "yellow"
        )

    def tie_note(explanation: Optional[str]) -> str:
        return (
            f"{explanation or ''} Ties with the rule '{rule.name}' (equally specific) — "
            "check which one should apply."
        ).strip()

    keep: dict = {}
    # The rule-conflict events worth recording: only for axes this apply changes
    # (one the new rule won, or a tie with the stored winner).
    live_axes: set[str] = set()
    if won(res.categorizer_source, res.categorizer_ref_id):
        live_axes.add("category")
    else:
        keep.update(
            category_id=t.category_id,
            category_flag=t.category_flag,
            categorizer_source=t.categorizer_source,
            categorizer_ref_id=t.categorizer_ref_id,
            categorizer_confidence=t.categorizer_confidence,
            categorizer_explanation=t.categorizer_explanation,
        )
        if tied(
            res.categorizer_source, res.categorizer_ref_id, res.category_flag,
            t.categorizer_source, t.categorizer_ref_id, rule.category_id is not None,
        ) and t.category_flag != "yellow":
            keep["category_flag"] = "yellow"
            keep["categorizer_explanation"] = tie_note(t.categorizer_explanation)
            live_axes.add("category")
    if won(res.entity_source, res.entity_ref_id):
        live_axes.add("entity")
    else:
        keep.update(
            cost_center_id=t.cost_center_id,
            entity_flag=t.entity_flag,
            entity_source=t.entity_source,
            entity_ref_id=t.entity_ref_id,
            entity_confidence=t.entity_confidence,
            entity_explanation=t.entity_explanation,
        )
        if tied(
            res.entity_source, res.entity_ref_id, res.entity_flag,
            t.entity_source, t.entity_ref_id, rule.cost_center_id is not None,
        ) and t.entity_flag != "yellow":
            keep["entity_flag"] = "yellow"
            keep["entity_explanation"] = tie_note(t.entity_explanation)
            live_axes.add("entity")
    keep["events"] = [
        (kind, payload)
        for kind, payload in res.events
        if kind == "rule_conflict" and payload.get("axis") in live_axes
    ]
    return dataclasses.replace(res, **keep)


def _apply_one_rule_result(s: Session, t: Transaction, res: categorizer.CategorizationResult, rule) -> bool:
    """apply_result for "apply this one rule", which also records the rule
    conflicts it surfaces (so the Why panel can say why a row turned yellow —
    ingest does the same for new rows)."""
    filtered = _only_rule_axes(t, res, rule)
    changed = apply_result(t, filtered)
    if changed:
        for kind, payload in filtered.events:
            s.add(TransactionEvent(transaction_id=t.id, kind=kind, payload_json=json.dumps(payload)))
    return changed


def _recategorize_one(
    s: Session, t: Transaction, rules, learned_map, account_defaults, sentinels, geo_rules,
    central=None, *, only_rule=None,
) -> bool:
    """Re-run the cascade on one transaction, per axis, preserving manual edits.
    Returns True if anything changed. Shared by recategorize + propagation.

    Also **backfills** the parsed location onto rows imported before slice 1A.8
    (when `location_city`/`location_state` were always NULL): if both are unset
    we parse them from `description_raw` now and store them, so a later geography
    rule can match without a re-import. Parsing is cheap and idempotent."""
    # The central reimbursement account has its own classifier (app/ingest/central.py:
    # account-scoped rules, then deposit → building attribution); the card cascade
    # would wipe its Reimbursement/building tags back to sentinels. So central rows
    # are re-run only with that classifier (`central`, passed by "Re-run rules"),
    # and never by learning-propagation. Split portions belong to their split.
    if t.source == CENTRAL_ACCOUNT_SOURCE:
        if central is None or t.deposit_split_id is not None:
            return False
        res = central(
            NormalizedRow(
                posted_date=t.posted_date,
                transaction_date=t.transaction_date,
                amount_cents=t.amount_cents,
                description_raw=t.description_raw,
                description_normalized=t.description_normalized,
                merchant=t.merchant,
                reference="",
            )
        )
        return apply_result(t, res) if only_rule is None else _apply_one_rule_result(s, t, res, only_rule)
    cat_manual = t.categorizer_source == "manual_user"
    ent_manual = t.entity_source == "manual_user"
    if cat_manual and ent_manual:
        return False
    if t.location_city is None and t.location_state is None:
        city, state = parse_location(t.description_raw, t.merchant)
        t.location_city = city
        t.location_state = state
    res = categorizer.categorize(
        categorizer.TxnFacts(
            merchant=t.merchant,
            description_raw=t.description_raw,
            description_normalized=t.description_normalized,
            amount_cents=t.amount_cents,
            account_id=t.account_id,
            default_cost_center_id=account_defaults.get(t.account_id),
            location_city=t.location_city,
            location_state=t.location_state,
        ),
        rules,
        learned_map,
        sentinels,
        geo_rules,
    )
    return apply_result(t, res) if only_rule is None else _apply_one_rule_result(s, t, res, only_rule)


def apply_result(
    t: Transaction, res: categorizer.CategorizationResult, *, dry_run: bool = False
) -> bool:
    """Write a cascade result onto a transaction, per axis, skipping any axis the
    operator set by hand. Returns True if a tag or flag changed (or, with
    `dry_run`, would change — nothing is written). Shared by "Re-run rules" and
    the import re-map (ingest/remap.py)."""
    cat_manual = t.categorizer_source == "manual_user"
    ent_manual = t.entity_source == "manual_user"
    changed = False
    if not cat_manual:
        if (t.category_id, t.category_flag, t.categorizer_ref_id) != (
            res.category_id,
            res.category_flag,
            res.categorizer_ref_id,
        ):
            changed = True
    if not ent_manual:
        if (t.cost_center_id, t.entity_flag, t.entity_ref_id) != (
            res.cost_center_id,
            res.entity_flag,
            res.entity_ref_id,
        ):
            changed = True
    if dry_run:
        return changed
    if not cat_manual:
        t.category_id = res.category_id
        t.category_flag = res.category_flag
        t.categorizer_source = res.categorizer_source
        t.categorizer_ref_id = res.categorizer_ref_id
        t.categorizer_confidence = res.categorizer_confidence
        t.categorizer_explanation = res.categorizer_explanation
    if not ent_manual:
        t.cost_center_id = res.cost_center_id
        t.entity_flag = res.entity_flag
        t.entity_source = res.entity_source
        t.entity_ref_id = res.entity_ref_id
        t.entity_confidence = res.entity_confidence
        t.entity_explanation = res.entity_explanation
    return changed


def _propagate_learning(s: Session, merchant_keys: set[Optional[str]]) -> list[Transaction]:
    """After a confirmation teaches the learned map, immediately re-apply the
    cascade to the OTHER (non-manual) rows with the same merchant — so the rest
    of an already-imported statement updates without re-import or a manual rerun.
    Targeted to the affected merchants, so it stays cheap. Returns the rows that
    actually changed (for the caller to push back to the grid in place)."""
    keys = [k for k in merchant_keys if k]
    if not keys:
        return []
    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    account_defaults = categorizer.load_account_defaults(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    txns = s.query(Transaction).filter(func.lower(Transaction.merchant).in_(keys)).all()
    changed = [
        t
        for t in txns
        if _recategorize_one(s, t, rules, learned_map, account_defaults, sentinels, geo_rules)
    ]
    s.flush()
    return changed


def recategorize_account(s: Session, account_id: int) -> int:
    """Re-run the cascade over one account's transactions (per axis, preserving
    manual edits). Used when a card's default cost center changes so existing
    rows reflect it."""
    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    account_defaults = categorizer.load_account_defaults(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    txns = s.query(Transaction).filter_by(account_id=account_id).all()
    updated = sum(
        1
        for t in txns
        if _recategorize_one(s, t, rules, learned_map, account_defaults, sentinels, geo_rules)
    )
    s.flush()
    return updated


class OverrideResult(BaseModel):
    transaction: TransactionOut
    also_updated: list[TransactionOut] = []


def _serialize_full(s: Session, t: Transaction) -> TransactionOut:
    return _serialize(
        t, s.get(Account, t.account_id), s.get(Category, t.category_id), s.get(CostCenter, t.cost_center_id)
    )


@router.patch("/{txn_id}", response_model=OverrideResult)
def override_transaction(
    txn_id: int, body: OverrideBody, s: Session = Depends(get_session)
) -> OverrideResult:
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    _validate_targets(s, body.category_id, body.cost_center_id)
    taught = _apply_override(s, t, body.category_id, body.cost_center_id)
    s.flush()
    changed_by_id: dict[int, Transaction] = {}
    if taught:
        for x in _propagate_learning(s, {taught}):
            changed_by_id[x.id] = x
    # If this assigned a central deposit to a building, learn the payer → building
    # mapping and back-fill other deposits from the same payer.
    if body.cost_center_id is not None:
        from app.ingest.central import learn_and_propagate_deposit

        for x in learn_and_propagate_deposit(s, t):
            changed_by_id[x.id] = x
    also = [_serialize_full(s, x) for x in changed_by_id.values() if x.id != t.id]
    return OverrideResult(transaction=_serialize_full(s, t), also_updated=also)


class NotesBody(BaseModel):
    notes: Optional[str] = None


@router.patch("/{txn_id}/notes", response_model=TransactionOut)
def update_notes(
    txn_id: int, body: NotesBody, s: Session = Depends(get_session)
) -> TransactionOut:
    """Set the operator's free-text note on a transaction. Not a categorization
    axis — no cascade, no flag change, no learning; just stores the text."""
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    note = (body.notes or "").strip()
    t.notes = note or None
    s.flush()
    acct = s.get(Account, t.account_id)
    cat = s.get(Category, t.category_id)
    cc = s.get(CostCenter, t.cost_center_id)
    return _serialize(t, acct, cat, cc)


class BulkResult(BaseModel):
    updated: int


class ConfirmBody(BaseModel):
    category: bool = True
    cost_center: bool = True


def _apply_confirm(s: Session, t: Transaction, do_category: bool, do_cost_center: bool) -> Optional[str]:
    """Accept the current *inferred* tags as correct on the requested axes —
    stamps each manual_user / green without changing the value. Only real
    (non-sentinel) values can be confirmed. The two axes are independent:
    confirming the category teaches the learned map (merchant → category) and
    never touches the cost center, and vice versa. Returns the taught merchant
    key (if the category axis was confirmed) for propagation."""
    changes: dict[str, dict] = {}
    taught: Optional[str] = None
    if do_category and t.categorizer_source != "manual_user":
        cat = s.get(Category, t.category_id)
        if cat and not cat.is_sentinel:
            changes["category"] = {"confirmed": t.category_id}
            t.category_flag = "green"
            t.categorizer_source = "manual_user"
            t.categorizer_confidence = 1.0
            t.categorizer_ref_id = None
            t.categorizer_explanation = "Confirmed by the operator."
            taught = _learn_vendor_category(s, t.merchant, t.category_id)
    if do_cost_center and t.entity_source != "manual_user":
        cc = s.get(CostCenter, t.cost_center_id)
        if cc and not cc.is_sentinel:
            changes["cost_center"] = {"confirmed": t.cost_center_id}
            t.entity_flag = "green"
            t.entity_source = "manual_user"
            t.entity_confidence = 1.0
            t.entity_ref_id = None
            t.entity_explanation = "Confirmed by the operator."
    if changes:
        s.add(TransactionEvent(transaction_id=t.id, kind="confirmed", payload_json=json.dumps(changes)))
    return taught


@router.post("/{txn_id}/confirm", response_model=OverrideResult)
def confirm_transaction(
    txn_id: int, body: Optional[ConfirmBody] = None, s: Session = Depends(get_session)
) -> OverrideResult:
    """Confirm one transaction's inferred tags (see `_apply_confirm`). An axis
    still on a sentinel must actually be set first, not confirmed."""
    t = s.get(Transaction, txn_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    body = body or ConfirmBody()
    taught = _apply_confirm(s, t, body.category, body.cost_center)
    s.flush()
    changed = _propagate_learning(s, {taught}) if taught else []
    also = [_serialize_full(s, x) for x in changed if x.id != t.id]
    return OverrideResult(transaction=_serialize_full(s, t), also_updated=also)


class BulkConfirmBody(BaseModel):
    ids: list[int]
    category: bool = True
    cost_center: bool = True

    @model_validator(mode="after")
    def _check(self) -> "BulkConfirmBody":
        if not self.ids:
            raise ValueError("ids must be non-empty")
        if not self.category and not self.cost_center:
            raise ValueError("Confirm at least one axis")
        return self


@router.post("/confirm-bulk", response_model=BulkResult)
def confirm_bulk(body: BulkConfirmBody, s: Session = Depends(get_session)) -> BulkResult:
    """Bulk version of confirm — accept the current inferred tags on the chosen
    axis(es) for many rows at once. Per-axis on purpose: "Confirm category" across
    a batch of, say, Uber rides teaches the merchant's category and leaves each
    row's cost center alone (rides can belong to different people on the same
    category). Rows whose chosen axis is still a sentinel are skipped (nothing to
    confirm). Returns the count of rows that actually changed."""
    txns = s.query(Transaction).filter(Transaction.id.in_(body.ids)).all()
    taught: set[Optional[str]] = set()
    updated = 0
    for t in txns:
        before = (t.categorizer_source, t.entity_source)
        key = _apply_confirm(s, t, body.category, body.cost_center)
        taught.add(key)
        if (t.categorizer_source, t.entity_source) != before:
            updated += 1
    s.flush()
    _propagate_learning(s, taught)
    return BulkResult(updated=updated)


class BulkClassifyBody(BaseModel):
    ids: list[int]

    @model_validator(mode="after")
    def _has_ids(self) -> "BulkClassifyBody":
        if not self.ids:
            raise ValueError("ids must be non-empty")
        return self


class BulkClassifyResult(BaseModel):
    classified: int  # rows the AI filled/updated an axis on
    skipped: int  # rows left untouched (every axis was a manual edit)
    errored: int  # rows where an AI call was attempted but returned nothing


@router.post("/classify-bulk", response_model=BulkClassifyResult)
def classify_bulk(body: BulkClassifyBody, s: Session = Depends(get_session)) -> BulkClassifyResult:
    """Run the AI fallback over the selected rows (the grid's bulk "Ask AI").
    Uses **force=True** — same as the per-row "Ask AI" — so it (re)classifies
    every non-manual axis of the selected rows, not just sentinels. The operator
    deliberately chose this selection, so we respect that intent rather than
    silently skipping yellow/inferred rows; manual edits are still never touched.
    Cost is bounded by the selection size (and the UI's confirm). The classifier
    (key, context, cached system prompt) is built once and reused across the batch."""
    from app import claude_classify

    if claude_classify.get_api_key(s) is None:
        raise HTTPException(
            status_code=400, detail="Add an Anthropic API key in Settings → AI to use AI categorization."
        )
    classifier = claude_classify.build_classifier(s)
    if classifier is None:
        raise HTTPException(
            status_code=400,
            detail="Couldn't start the AI client. Install it with `make setup`, then restart the backend.",
        )
    txns = s.query(Transaction).filter(Transaction.id.in_(body.ids)).all()
    # Concurrent: the API calls run in parallel, the DB writes stay serial.
    outcomes = classifier.classify_many(s, txns, force=True)
    s.flush()
    classified = sum(1 for o in outcomes.values() if o.changed)
    errored = sum(1 for o in outcomes.values() if o.errored and not o.changed)
    skipped = sum(1 for o in outcomes.values() if not o.changed and not o.errored)
    return BulkClassifyResult(classified=classified, skipped=skipped, errored=errored)


@router.post("/bulk", response_model=BulkResult)
def bulk_override(body: BulkOverrideBody, s: Session = Depends(get_session)) -> BulkResult:
    _validate_targets(s, body.category_id, body.cost_center_id)
    txns = s.query(Transaction).filter(Transaction.id.in_(body.ids)).all()
    taught: set[Optional[str]] = set()
    for t in txns:
        taught.add(_apply_override(s, t, body.category_id, body.cost_center_id))
    s.flush()
    _propagate_learning(s, taught)
    # Learn payer → building for any central deposits assigned to a building here.
    if body.cost_center_id is not None:
        from app.ingest.central import learn_and_propagate_deposit

        for t in txns:
            learn_and_propagate_deposit(s, t)
    return BulkResult(updated=len(txns))


def _central_classifier(s: Session):
    """The central account's classifier for "Re-run rules", or None if there's
    no central account (or its sentinels aren't seeded)."""
    from app.ingest.central import build_central_classifier

    if s.query(Account).filter_by(kind="central").first() is None:
        return None
    try:
        return build_central_classifier(s)
    except RuntimeError:
        return None


class RecategorizeResult(BaseModel):
    updated: int
    total: int


@router.post("/recategorize", response_model=RecategorizeResult)
def recategorize(s: Session = Depends(get_session)) -> RecategorizeResult:
    """Re-run the rules cascade over every transaction, **per axis**, skipping
    any axis a user set manually (manual edits always win, §3.5). Used by the
    Rules UI's "Re-run rules" action and after creating/editing a rule."""
    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    account_defaults = categorizer.load_account_defaults(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    central = _central_classifier(s)
    txns = s.query(Transaction).all()
    updated = sum(
        1
        for t in txns
        if _recategorize_one(
            s, t, rules, learned_map, account_defaults, sentinels, geo_rules, central
        )
    )
    s.flush()
    return RecategorizeResult(updated=updated, total=len(txns))


@router.post("/apply-rule/{rule_id}", response_model=RecategorizeResult)
def apply_rule(rule_id: int, s: Session = Depends(get_session)) -> RecategorizeResult:
    """Apply ONE rule to the rows it matches — the "Make a rule" / "Save as a
    rule" follow-up in the grid, the Why panel and the Reconcile tab. Unlike the
    global "Re-run rules", it touches only rows this rule matches, and on those
    only the axes a rule decides (manual edits still win), so AI-assigned and
    learned tags elsewhere are left alone. ``total`` is how many rows matched."""
    from app.models import CategorizationObject

    rule = s.get(CategorizationObject, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    central_acct = s.query(Account).filter_by(kind="central").first()
    central_id = central_acct.id if central_acct else None
    candidates = [
        t
        for t in s.query(Transaction).all()
        if categorizer.matches(
            rule,
            categorizer.TxnFacts(
                merchant=t.merchant,
                description_raw=t.description_raw,
                description_normalized=t.description_normalized,
                amount_cents=t.amount_cents,
                account_id=t.account_id,
            ),
        )
        # On the reimbursement account only rules that name it apply (decision
        # 2026-10-07); an unscoped rule's match there is ignored.
        and (
            t.source != CENTRAL_ACCOUNT_SOURCE
            or central_id in categorizer.rule_account_ids(rule)
        )
    ]
    if not candidates:
        return RecategorizeResult(updated=0, total=0)
    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    account_defaults = categorizer.load_account_defaults(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    central = _central_classifier(s) if any(t.source == CENTRAL_ACCOUNT_SOURCE for t in candidates) else None
    updated = sum(
        1
        for t in candidates
        if _recategorize_one(
            s, t, rules, learned_map, account_defaults, sentinels, geo_rules, central,
            only_rule=rule,
        )
    )
    s.flush()
    return RecategorizeResult(updated=updated, total=len(candidates))
