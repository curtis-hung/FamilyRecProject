"""Historical Excel import endpoints (slice 1B.1, dev/training tool).

Two steps, mirroring the live CSV import but workbook-wide:

- ``POST /api/historical/preview`` — read the uploaded .xlsx (no writes) and
  return every sheet's headers, a few sample rows, and a best-effort suggested
  column mapping. Drives the per-sheet mapping UI.
- ``POST /api/historical/import`` — import the planned sheets. Each sheet carries
  its own disposition (import / skip), target account, sign convention, and
  column mapping (§8.3 — year-to-year layouts vary, so mapping is per-sheet).

The workbook is uploaded as **base64** (Excel is binary, unlike the CSV import's
text payload). For a single-user local dev tool this keeps the contract simple
and symmetric with the CSV path.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import db_state, get_session
from app.ingest.excel import WorkbookError
from app.ingest.historical import (
    HistoricalMapping,
    MergeDecision,
    RuleSeedSelection,
    SheetPlan,
    apply_category_review,
    apply_rule_seeds,
    build_category_review,
    build_historical_preview,
    build_rule_seeds,
    preview_historical_rows,
    run_historical_import,
)
from app.seed_export import SeedExportError, export_seed_db

router = APIRouter(prefix="/api/historical", tags=["historical"])


# ─── Request models ──────────────────────────────────────────────────────────


class HistoricalUploadBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_b64: str


class MappingIn(BaseModel):
    transaction_date: str = ""
    posted_date: Optional[str] = None
    amount: str = ""
    description: list[str] = Field(default_factory=list)
    merchant: Optional[str] = None
    category: Optional[str] = None
    cost_center: Optional[str] = None
    location: Optional[str] = None
    reference: Optional[str] = None
    notes: Optional[str] = None


class SheetPlanIn(BaseModel):
    sheet_name: str
    action: str = "import"  # 'import' | 'skip'
    account_id: Optional[int] = None
    flip_sign: bool = False
    mapping: Optional[MappingIn] = None


class HistoricalImportBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_b64: str
    sheets: list[SheetPlanIn]


# ─── Response models ─────────────────────────────────────────────────────────


class SheetPreviewOut(BaseModel):
    name: str
    headers: list[str]
    sample_rows: list[dict]
    row_count: int
    suggested_mapping: dict


class PreviewOut(BaseModel):
    sheets: list[SheetPreviewOut]


class SheetImportResultOut(BaseModel):
    sheet_name: str
    status: str
    account_display_name: Optional[str] = None
    imported: int
    skipped: int
    errors: int
    error_samples: list[str]


class HistoricalImportResultOut(BaseModel):
    sheets: list[SheetImportResultOut]
    imported: int
    skipped: int
    errors: int
    created_categories: list[str]


# ─── Endpoints ────────────────────────────────────────────────────────────────


@router.post("/preview", response_model=PreviewOut)
def preview_historical(body: HistoricalUploadBody) -> PreviewOut:
    try:
        sheets = build_historical_preview(body.content_b64)
    except WorkbookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return PreviewOut(
        sheets=[
            SheetPreviewOut(
                name=s.name,
                headers=s.headers,
                sample_rows=s.sample_rows,
                row_count=s.row_count,
                suggested_mapping=s.suggested_mapping,
            )
            for s in sheets
        ]
    )


class HistoricalPreviewRowsBody(BaseModel):
    content_b64: str
    sheet_name: str
    flip_sign: bool = False
    account_id: Optional[int] = None  # so the cascade's card-default layer is accurate
    mapping: MappingIn


class NormalizedPreviewRowOut(BaseModel):
    transaction_date: date
    posted_date: date
    amount_cents: int
    description_raw: str
    merchant: Optional[str] = None
    location_city: Optional[str] = None
    location_state: Optional[str] = None
    notes: Optional[str] = None
    reference: Optional[str] = None
    category_name: str
    cost_center_name: str


class RowErrorOut(BaseModel):
    line: int
    reason: str


class NormalizedPreviewOut(BaseModel):
    rows: list[NormalizedPreviewRowOut]
    row_errors: list[RowErrorOut]
    mapping_error: Optional[str] = None


@router.post("/preview-rows", response_model=NormalizedPreviewOut)
def preview_historical_rows_endpoint(
    body: HistoricalPreviewRowsBody, s: Session = Depends(get_session)
) -> NormalizedPreviewOut:
    """Live-preview dry run for one sheet under a candidate mapping + flip-sign
    (see historical.preview_historical_rows). No writes; matches import output,
    including the category / cost-center each row would be tagged with."""
    m = HistoricalMapping(
        transaction_date=body.mapping.transaction_date,
        amount=body.mapping.amount,
        description=body.mapping.description,
        posted_date=body.mapping.posted_date,
        merchant=body.mapping.merchant,
        category=body.mapping.category,
        cost_center=body.mapping.cost_center,
        location=body.mapping.location,
        reference=body.mapping.reference,
        notes=body.mapping.notes,
    )
    try:
        result = preview_historical_rows(
            s, body.content_b64, body.sheet_name, m, body.flip_sign, account_id=body.account_id
        )
    except WorkbookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return NormalizedPreviewOut(
        rows=[
            NormalizedPreviewRowOut(
                transaction_date=r.transaction_date,
                posted_date=r.posted_date,
                amount_cents=r.amount_cents,
                description_raw=r.description_raw,
                merchant=r.merchant,
                location_city=r.location_city,
                location_state=r.location_state,
                notes=r.notes,
                reference=r.reference,
                category_name=r.category_name,
                cost_center_name=r.cost_center_name,
            )
            for r in result.rows
        ],
        row_errors=[RowErrorOut(line=ln, reason=reason) for ln, reason in result.row_errors],
        mapping_error=result.mapping_error,
    )


@router.post("/import", response_model=HistoricalImportResultOut)
def import_historical(
    body: HistoricalImportBody, s: Session = Depends(get_session)
) -> HistoricalImportResultOut:
    plans = [
        SheetPlan(
            sheet_name=p.sheet_name,
            action=p.action,
            account_id=p.account_id,
            flip_sign=p.flip_sign,
            mapping=(
                HistoricalMapping(
                    transaction_date=p.mapping.transaction_date,
                    amount=p.mapping.amount,
                    description=p.mapping.description,
                    posted_date=p.mapping.posted_date,
                    merchant=p.mapping.merchant,
                    category=p.mapping.category,
                    cost_center=p.mapping.cost_center,
                    location=p.mapping.location,
                    reference=p.mapping.reference,
                    notes=p.mapping.notes,
                )
                if p.mapping is not None
                else None
            ),
        )
        for p in body.sheets
    ]
    try:
        result = run_historical_import(s, body.filename, body.content_b64, plans)
    except WorkbookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    return HistoricalImportResultOut(
        sheets=[
            SheetImportResultOut(
                sheet_name=r.sheet_name,
                status=r.status,
                account_display_name=r.account_display_name,
                imported=r.imported,
                skipped=r.skipped,
                errors=r.errors,
                error_samples=r.error_samples,
            )
            for r in result.sheets
        ],
        imported=result.imported,
        skipped=result.skipped,
        errors=result.errors,
        created_categories=result.created_categories,
    )


# ─── Part 2: canonical category review (§8.1 step 4) ───────────────────────────


class CategoryProposalOut(BaseModel):
    id: int
    name: str
    txn_count: int
    suggested_action: str
    suggested_target_id: Optional[int] = None
    suggested_target_name: Optional[str] = None


class ReviewTargetOut(BaseModel):
    id: int
    name: str
    is_active: bool


class CategoryReviewOut(BaseModel):
    proposals: list[CategoryProposalOut]
    targets: list[ReviewTargetOut]


class MergeDecisionIn(BaseModel):
    proposal_id: int
    action: str  # 'activate' | 'merge' | 'skip'
    target_id: Optional[int] = None


class ReviewApplyBody(BaseModel):
    decisions: list[MergeDecisionIn]


class ReviewApplyResultOut(BaseModel):
    activated: int
    merged: int
    skipped: int
    reassigned_transactions: int


@router.get("/category-review", response_model=CategoryReviewOut)
def get_category_review(s: Session = Depends(get_session)) -> CategoryReviewOut:
    review = build_category_review(s)
    return CategoryReviewOut(
        proposals=[
            CategoryProposalOut(
                id=p.id,
                name=p.name,
                txn_count=p.txn_count,
                suggested_action=p.suggested_action,
                suggested_target_id=p.suggested_target_id,
                suggested_target_name=p.suggested_target_name,
            )
            for p in review.proposals
        ],
        targets=[ReviewTargetOut(id=t.id, name=t.name, is_active=t.is_active) for t in review.targets],
    )


@router.post("/category-review/apply", response_model=ReviewApplyResultOut)
def apply_category_review_endpoint(
    body: ReviewApplyBody, s: Session = Depends(get_session)
) -> ReviewApplyResultOut:
    decisions = [
        MergeDecision(proposal_id=d.proposal_id, action=d.action, target_id=d.target_id)
        for d in body.decisions
    ]
    try:
        result = apply_category_review(s, decisions)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return ReviewApplyResultOut(
        activated=result.activated,
        merged=result.merged,
        skipped=result.skipped,
        reassigned_transactions=result.reassigned_transactions,
    )


# ─── Part 3: seed-rule generation (§8.1 step 5) ────────────────────────────────


class RuleSeedOut(BaseModel):
    merchant: str
    sample_merchant: str
    category_id: int
    category_name: str
    count: int
    confidence: float
    distinct_categories: int


class RuleSeedsOut(BaseModel):
    min_count: int
    seeds: list[RuleSeedOut]


class RuleSeedSelectionIn(BaseModel):
    merchant: str
    category_id: int


class RuleSeedApplyBody(BaseModel):
    selections: list[RuleSeedSelectionIn]


class RuleSeedApplyResultOut(BaseModel):
    created: int
    skipped: int


@router.get("/rule-seeds", response_model=RuleSeedsOut)
def get_rule_seeds(min_count: int = 3, s: Session = Depends(get_session)) -> RuleSeedsOut:
    min_count = max(1, min_count)
    seeds = build_rule_seeds(s, min_count=min_count)
    return RuleSeedsOut(
        min_count=min_count,
        seeds=[
            RuleSeedOut(
                merchant=x.merchant,
                sample_merchant=x.sample_merchant,
                category_id=x.category_id,
                category_name=x.category_name,
                count=x.count,
                confidence=x.confidence,
                distinct_categories=x.distinct_categories,
            )
            for x in seeds
        ],
    )


@router.post("/rule-seeds/apply", response_model=RuleSeedApplyResultOut)
def apply_rule_seeds_endpoint(
    body: RuleSeedApplyBody, s: Session = Depends(get_session)
) -> RuleSeedApplyResultOut:
    selections = [
        RuleSeedSelection(merchant=x.merchant, category_id=x.category_id) for x in body.selections
    ]
    result = apply_rule_seeds(s, selections)
    return RuleSeedApplyResultOut(created=result.created, skipped=result.skipped)


# ─── Part 4: seal the shippable seed.db (§8.4) ─────────────────────────────────


class SeedExportResultOut(BaseModel):
    path: str
    deleted: dict[str, int]
    kept: dict[str, int]


@router.post("/export-seed", response_model=SeedExportResultOut)
def export_seed() -> SeedExportResultOut:
    """Write the slimmed `build/seed.db` from the unlocked working DB. Dev tool."""
    passphrase = db_state.current_passphrase()
    if not db_state.is_unlocked() or not passphrase:
        raise HTTPException(status_code=423, detail="Unlock the database first.")
    try:
        # Take a turn on the connection so no request is mid-write while the
        # copy is read: the seed is then a clean point-in-time snapshot.
        with db_state.exclusive():
            result = export_seed_db(passphrase)
    except SeedExportError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return SeedExportResultOut(path=result.path, deleted=result.deleted, kept=result.kept)
