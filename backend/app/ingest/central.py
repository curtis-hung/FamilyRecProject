"""Central (reimbursement) account ingestion + deposit attribution (Phase 2,
slices 2.1–2.2).

The family runs one ``kind='central'`` account: the bank account the building
management company pays reimbursements into. Its CSV is imported through the same
pipeline as a credit card (`run_ingest`), but with a different per-row
classifier injected:

- **Deposits** (amount > 0) are reimbursements. We scan the description for a
  building's name/slug; a single match attributes the deposit to that building
  under the ``Reimbursement`` category (green). No/ambiguous match → the
  ``Needs-Review`` sentinel (§2.2), category still ``Reimbursement``.
- **Non-deposits** (debits/transfers) aren't reimbursements → sentinels, so they
  never pollute a building's running tally.
- **Rules scoped to this account run first** (decision 2026-10-07): the statement
  is the account's full activity, so card payments, transfers and interest sit
  next to the reimbursements. A rule whose account list includes the central
  account (e.g. "CITI AUTOPAY → Transfer, Joint") tags such rows before the
  deposit matching above. Rules without that account never apply here, so a
  card-oriented rule like "CHASE → Travel" can't turn a card *payment* into spend.

Because the per-entity running tally in the dashboards is already the signed sum
of charges + reimbursements since the reconciliation start (§8.2), attributed
deposits immediately move each building toward settled — no extra wiring.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Callable

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.categorizer import CategorizationResult
from app.ingest.service import NormalizedRow, run_ingest
from app.models import Account, Category, CostCenter, DepositAttributionMap, Transaction

REIMBURSEMENT_CATEGORY_NAME = "Reimbursement"
REIMBURSEMENT_CATEGORY_SLUG = "reimbursement"
# categorizer/entity source for an auto-attributed central deposit (extends the
# §2 source enum, like 'historical_seed' did).
CENTRAL_SOURCE = "central_deposit"
CENTRAL_ACCOUNT_SOURCE = "csv_central"


def get_or_create_reimbursement_category(s: Session) -> Category:
    cat = s.query(Category).filter_by(slug=REIMBURSEMENT_CATEGORY_SLUG).first()
    if cat is None:
        max_so = (
            s.query(func.coalesce(func.max(Category.sort_order), 0))
            .filter(Category.is_sentinel.is_(False))
            .scalar()
        ) or 0
        cat = Category(
            name=REIMBURSEMENT_CATEGORY_NAME,
            slug=REIMBURSEMENT_CATEGORY_SLUG,
            is_active=True,
            sort_order=max_so + 10,
        )
        s.add(cat)
        s.flush()
    return cat


def match_building(description: str, buildings: list[CostCenter]) -> CostCenter | None:
    """Return the single building whose name/slug appears in the deposit
    description, or None if zero or more than one match (ambiguous → review)."""
    text = (description or "").lower()
    hits: list[CostCenter] = []
    for b in buildings:
        tokens = {
            b.name.strip().lower(),
            b.slug.strip().lower(),
            b.slug.replace("-", " ").strip().lower(),
        }
        if any(len(tok) >= 3 and tok in text for tok in tokens):
            hits.append(b)
    return hits[0] if len(hits) == 1 else None


# ─── Learned deposit-payer → building map (Chunk C) ─────────────────────────────

DEPOSIT_MAP_SOURCE = "deposit_map"
_DIGITS = re.compile(r"\d+")
_NON_ALPHA = re.compile(r"[^a-z ]+")
_WS = re.compile(r"\s+")
# Generic ACH/bank tokens that carry no payer identity — a key made only of these
# can't distinguish one payer from another, so we never learn or match on it (a
# bare "ACH CREDIT 12345" must not silently attribute every deposit to a building).
_DEPOSIT_NOISE = {
    "ach", "eft", "deposit", "credit", "debit", "transfer", "payment", "dep",
    "ppd", "ccd", "web", "tel", "indn", "des", "trn", "id", "co", "the", "llc", "inc",
}


def deposit_key(description: str) -> str | None:
    """A stable key for a reimbursement deposit's *payer*. Lowercase, drop digits
    (check numbers / dates vary run to run) and punctuation, collapse whitespace.
    Returns None when nothing distinctive remains (only generic bank noise), so we
    won't learn or match on an uninformative description."""
    cleaned = _NON_ALPHA.sub(" ", _DIGITS.sub(" ", (description or "").lower()))
    tokens = [t for t in _WS.split(cleaned) if t]
    if not any(t not in _DEPOSIT_NOISE and len(t) >= 3 for t in tokens):
        return None
    return " ".join(tokens) or None


def load_deposit_map(s: Session) -> dict[str, tuple[int, int]]:
    """payer_key → (map_row_id, cost_center_id), loaded once per import batch."""
    return {m.payer_key: (m.id, m.cost_center_id) for m in s.query(DepositAttributionMap).all()}


def _upsert_deposit_map(s: Session, key: str, cost_center_id: int) -> DepositAttributionMap:
    entry = s.query(DepositAttributionMap).filter_by(payer_key=key).first()
    if entry is None:
        entry = DepositAttributionMap(
            payer_key=key, cost_center_id=cost_center_id, occurrence_count=1
        )
        s.add(entry)
    elif entry.cost_center_id == cost_center_id:
        entry.occurrence_count += 1
    else:  # operator re-pointed this payer to a different building
        entry.cost_center_id = cost_center_id
        entry.occurrence_count = 1
    s.flush()
    return entry


def _propagate_deposit(
    s: Session, key: str, cost_center_id: int, map_id: int, *, exclude_id: int | None = None
) -> list[Transaction]:
    """Re-tag other central deposits from the same payer that aren't manually set
    and aren't already on this building — so confirming one back-fills the rest."""
    changed: list[Transaction] = []
    deposits = (
        s.query(Transaction)
        .filter(Transaction.source == CENTRAL_ACCOUNT_SOURCE, Transaction.amount_cents > 0)
        .all()
    )
    for t in deposits:
        if t.id == exclude_id or t.entity_source == "manual_user":
            continue
        if t.cost_center_id == cost_center_id or deposit_key(t.description_raw) != key:
            continue
        t.cost_center_id = cost_center_id
        t.entity_flag = "green"
        t.entity_source = DEPOSIT_MAP_SOURCE
        t.entity_ref_id = map_id
        t.entity_confidence = 0.9
        t.entity_explanation = "Attributed from a learned deposit → building rule."
        changed.append(t)
    s.flush()
    return changed


def learn_and_propagate_deposit(s: Session, txn: Transaction) -> list[Transaction]:
    """If ``txn`` is a central deposit the operator just attributed to a building,
    remember the payer → building mapping and re-tag other unassigned deposits from
    the same payer. Returns the *other* rows that changed (for the grid to update
    in place). A no-op for anything that isn't a building-attributed central
    deposit."""
    if txn.source != CENTRAL_ACCOUNT_SOURCE or txn.amount_cents <= 0:
        return []
    cc = s.get(CostCenter, txn.cost_center_id)
    if cc is None or cc.is_sentinel or cc.kind != "business":
        return []
    key = deposit_key(txn.description_raw)
    if not key:
        return []
    entry = _upsert_deposit_map(s, key, txn.cost_center_id)
    return _propagate_deposit(s, key, txn.cost_center_id, entry.id, exclude_id=txn.id)


def build_central_classifier(s: Session) -> Callable[[NormalizedRow], CategorizationResult]:
    """Per-row classifier for the central account (injected into `run_ingest`)."""
    buildings = [
        b
        for b in s.query(CostCenter).filter_by(kind="business", is_active=True).all()
        if not b.is_sentinel
    ]
    reimb = get_or_create_reimbursement_category(s)
    needs_review = s.query(CostCenter).filter_by(slug="needs-review").first()
    uncategorized = s.query(Category).filter_by(slug="uncategorized").first()
    if needs_review is None or uncategorized is None:
        raise RuntimeError("Sentinels missing; seed did not run.")
    deposit_map = load_deposit_map(s)
    building_ids = {b.id for b in buildings}

    # Rules that name the central account (see module docstring). Only the rule
    # layer: no learned map / geography / card default on this account.
    from app import categorizer

    central = s.query(Account).filter_by(kind="central").first()
    central_id = central.id if central else -1
    scoped_rules = [
        r for r in categorizer.load_rules(s) if central_id in categorizer.rule_account_ids(r)
    ]
    rule_sentinels = categorizer.load_sentinels(s) if scoped_rules else None

    def classify(nr: NormalizedRow) -> CategorizationResult:
        """The deposit / non-deposit classification below, with any scoped rule
        laid over it **per axis**: a rule replaces only the axis it wins, so a
        category-only rule still lets the payer map / building name set the
        building (and vice versa)."""
        res = _base(nr)
        if not scoped_rules or rule_sentinels is None:
            return res
        r = categorizer.categorize(
            categorizer.TxnFacts(
                merchant=nr.merchant,
                description_raw=nr.description_raw,
                description_normalized=nr.description_normalized,
                amount_cents=nr.amount_cents,
                account_id=central_id,
            ),
            scoped_rules,
            {},
            rule_sentinels,
        )
        overlay: dict = {}
        if r.categorizer_source in categorizer.RULE_SOURCES:
            overlay.update(
                category_id=r.category_id,
                category_flag=r.category_flag,
                categorizer_source=r.categorizer_source,
                categorizer_ref_id=r.categorizer_ref_id,
                categorizer_confidence=r.categorizer_confidence,
                categorizer_explanation=r.categorizer_explanation,
            )
        if r.entity_source in categorizer.RULE_SOURCES:
            overlay.update(
                cost_center_id=r.cost_center_id,
                entity_flag=r.entity_flag,
                entity_source=r.entity_source,
                entity_ref_id=r.entity_ref_id,
                entity_confidence=r.entity_confidence,
                entity_explanation=r.entity_explanation,
            )
        # Keep the rule layer's events (e.g. a "rule_conflict" when two scoped
        # rules tie) so the Why panel's history shows them.
        return dataclasses.replace(res, events=r.events, **overlay) if overlay else res

    def _base(nr: NormalizedRow) -> CategorizationResult:
        if nr.amount_cents > 0:  # a deposit into the reimbursement account
            # 1) Learned payer → building map (the operator's explicit past
            # assignments) wins over the fuzzy name match — it's how a deposit
            # that names the management company, not the building, gets attributed.
            key = deposit_key(nr.description_raw)
            mapped = deposit_map.get(key) if key else None
            if mapped is not None and mapped[1] in building_ids:
                map_id, cc_id = mapped
                return CategorizationResult(
                    category_id=reimb.id,
                    category_flag="green",
                    categorizer_source=CENTRAL_SOURCE,
                    categorizer_ref_id=None,
                    categorizer_confidence=0.9,
                    categorizer_explanation="Reimbursement deposit (central account).",
                    cost_center_id=cc_id,
                    entity_flag="green",
                    entity_source=DEPOSIT_MAP_SOURCE,
                    entity_ref_id=map_id,
                    entity_confidence=0.9,
                    entity_explanation="Attributed from a learned deposit → building rule.",
                    events=[],
                )
            # 2) Literal building name/slug in the description.
            building = match_building(nr.description_raw, buildings)
            if building is not None:
                return CategorizationResult(
                    category_id=reimb.id,
                    category_flag="green",
                    categorizer_source=CENTRAL_SOURCE,
                    categorizer_ref_id=None,
                    categorizer_confidence=0.9,
                    categorizer_explanation="Reimbursement deposit (central account).",
                    cost_center_id=building.id,
                    entity_flag="green",
                    entity_source=CENTRAL_SOURCE,
                    entity_ref_id=building.id,
                    entity_confidence=0.9,
                    entity_explanation=f"Matched building '{building.name}' in the deposit description.",
                    events=[],
                )
            return CategorizationResult(
                category_id=reimb.id,
                category_flag="green",
                categorizer_source=CENTRAL_SOURCE,
                categorizer_ref_id=None,
                categorizer_confidence=0.6,
                categorizer_explanation="Reimbursement deposit (central account).",
                cost_center_id=needs_review.id,
                entity_flag="red",
                entity_source=CENTRAL_SOURCE,
                entity_ref_id=None,
                entity_confidence=None,
                entity_explanation="Could not match a building in the deposit description — needs review.",
                events=[],
            )
        # Non-deposit central row (debit/transfer): not a reimbursement → sentinels
        # so it never affects a building's running tally.
        return CategorizationResult(
            category_id=uncategorized.id,
            category_flag="red",
            categorizer_source="sentinel",
            categorizer_ref_id=None,
            categorizer_confidence=None,
            categorizer_explanation="Non-deposit central-account row.",
            cost_center_id=needs_review.id,
            entity_flag="red",
            entity_source="sentinel",
            entity_ref_id=None,
            entity_confidence=None,
            entity_explanation="Non-deposit central-account row — needs review.",
            events=[],
        )

    return classify


def run_central_ingest(
    s: Session,
    account: Account,
    filename: str,
    content: str,
    mapping,
    *,
    save_mapping: bool = False,
    force_keys: list[str] | None = None,
):
    """Import the central account's CSV: reuses `run_ingest`'s parse/dedupe/
    source-file scaffolding with deposit attribution + ``source='csv_central'``."""
    return run_ingest(
        s,
        account,
        filename,
        content,
        mapping,
        save_mapping=save_mapping,
        force_keys=force_keys,
        classify=build_central_classifier(s),
        source=CENTRAL_ACCOUNT_SOURCE,
        post_classify=None,
    )
