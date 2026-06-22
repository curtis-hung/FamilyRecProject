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

Because the per-entity running tally in the dashboards is already the signed sum
of charges + reimbursements since the reconciliation start (§8.2), attributed
deposits immediately move each building toward settled — no extra wiring.
"""

from __future__ import annotations

from typing import Callable

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.categorizer import CategorizationResult
from app.ingest.service import NormalizedRow, run_ingest
from app.models import Account, Category, CostCenter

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

    def classify(nr: NormalizedRow) -> CategorizationResult:
        if nr.amount_cents > 0:  # a deposit into the reimbursement account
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
