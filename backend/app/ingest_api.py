"""CSV import endpoints (slice 1A.3).

Two steps, both scoped to a specific credit-card account:

- ``POST /api/accounts/{id}/imports/preview`` — analyze the uploaded CSV without
  writing anything. Returns the headers, sample rows, the saved column mapping
  for this header layout (if the operator mapped it before), and the adapter's
  suggested mapping. Drives the column-mapping UI.

- ``POST /api/accounts/{id}/imports`` — run the ingest with a confirmed mapping.
  Returns the dedupe-visibility payload required by docs/architecture.md §2:
  imported / skipped / error counts, the skipped rows verbatim (each with a
  ``dedupe_key`` the UI echoes back in ``force_keys`` to force-import), and a
  preview of the normalized rows so signs can be eyeballed before the grid
  exists (slice 1A.4).

The CSV is uploaded as a JSON string (the frontend reads the file as text). For
a single-user local app with statement-sized files this is simpler than
multipart and keeps the file content client-side for the force-import re-submit,
with no extra backend dependency.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_session
from app.ingest.adapters import UnknownBankError
from app.ingest.service import (
    NormalizedRow,
    SkippedRow,
    build_preview,
    run_ingest,
)
from app.models import Account, SourceFile, Transaction

router = APIRouter(prefix="/api/accounts", tags=["imports"])
history_router = APIRouter(prefix="/api/imports", tags=["imports"])


# ─── Request models ────────────────────────────────────────────────────────────


class UploadBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str


class MappingIn(BaseModel):
    transaction_date: str
    posted_date: Optional[str] = None
    amount: str
    description: list[str] = Field(min_length=1)
    reference: Optional[str] = None


class ImportBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str
    mapping: MappingIn
    save_mapping: bool = True
    force_keys: list[str] = Field(default_factory=list)


# ─── Response models ───────────────────────────────────────────────────────────


class PreviewOut(BaseModel):
    headers: list[str]
    signature: str
    bank_display: str
    saved_mapping: Optional[dict] = None
    suggested_mapping: Optional[dict] = None
    sample_rows: list[dict]
    row_count: int


class SkippedRowOut(BaseModel):
    dedupe_key: str
    posted_date: date
    description_raw: str
    amount_cents: int


class ImportedRowOut(BaseModel):
    posted_date: date
    transaction_date: date
    amount_cents: int
    description_raw: str
    merchant: Optional[str] = None


class ErrorRowOut(BaseModel):
    line: int
    reason: str


class ImportResultOut(BaseModel):
    imported: int
    skipped: int
    errors: int
    skipped_rows: list[SkippedRowOut]
    error_rows: list[ErrorRowOut]
    imported_preview: list[ImportedRowOut]
    source_file_id: Optional[int]
    signature: Optional[str]
    mapping_saved: bool


# ─── Helpers ───────────────────────────────────────────────────────────────────


def _get_card(s: Session, account_id: int) -> Account:
    acct = s.get(Account, account_id)
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if acct.kind != "credit_card":
        raise HTTPException(status_code=400, detail="Imports are only supported for credit cards")
    return acct


def _skipped_out(r: SkippedRow) -> SkippedRowOut:
    return SkippedRowOut(
        dedupe_key=r.dedupe_key,
        posted_date=r.posted_date,
        description_raw=r.description_raw,
        amount_cents=r.amount_cents,
    )


def _imported_out(r: NormalizedRow) -> ImportedRowOut:
    return ImportedRowOut(
        posted_date=r.posted_date,
        transaction_date=r.transaction_date,
        amount_cents=r.amount_cents,
        description_raw=r.description_raw,
        merchant=r.merchant,
    )


# ─── Endpoints ─────────────────────────────────────────────────────────────────


@router.post("/{account_id}/imports/preview", response_model=PreviewOut)
def preview_import(
    account_id: int, body: UploadBody, s: Session = Depends(get_session)
) -> PreviewOut:
    acct = _get_card(s, account_id)
    try:
        result = build_preview(s, acct, body.content)
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not result.headers:
        raise HTTPException(status_code=422, detail="The file has no header row / no data.")
    return PreviewOut(
        headers=result.headers,
        signature=result.signature,
        bank_display=result.bank_display,
        saved_mapping=result.saved_mapping,
        suggested_mapping=result.suggested_mapping,
        sample_rows=result.sample_rows,
        row_count=result.row_count,
    )


@router.post("/{account_id}/imports", response_model=ImportResultOut)
def run_import(
    account_id: int, body: ImportBody, s: Session = Depends(get_session)
) -> ImportResultOut:
    acct = _get_card(s, account_id)
    try:
        result = run_ingest(
            s,
            acct,
            body.filename,
            body.content,
            body.mapping.model_dump(),
            save_mapping=body.save_mapping,
            force_keys=body.force_keys,
        )
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    return ImportResultOut(
        imported=result.imported,
        skipped=result.skipped,
        errors=result.errors,
        skipped_rows=[_skipped_out(r) for r in result.skipped_rows],
        error_rows=[ErrorRowOut(line=e.line, reason=e.reason) for e in result.error_rows],
        imported_preview=[_imported_out(r) for r in result.imported_preview],
        source_file_id=result.source_file_id,
        signature=result.signature,
        mapping_saved=result.mapping_saved,
    )


# ─── Import history ────────────────────────────────────────────────────────────


class ImportHistoryItem(BaseModel):
    id: int
    filename: str
    uploaded_at: datetime
    account_id: Optional[int] = None
    account_display_name: Optional[str] = None
    coverage_start: Optional[date] = None
    coverage_end: Optional[date] = None
    row_count: Optional[int] = None
    imported_count: int


@history_router.get("", response_model=list[ImportHistoryItem])
def list_imports(s: Session = Depends(get_session)) -> list[ImportHistoryItem]:
    """Every past upload (newest first) with how many of its rows currently
    live in the DB — the grid's import-history surface. The verbatim
    skipped-rows panel remains part of the upload result (slice 1A.3)."""
    counts = dict(
        s.query(Transaction.source_file_id, func.count(Transaction.id))
        .group_by(Transaction.source_file_id)
        .all()
    )
    accounts = {a.id: a for a in s.query(Account).all()}
    files = s.query(SourceFile).order_by(SourceFile.uploaded_at.desc(), SourceFile.id.desc()).all()
    return [
        ImportHistoryItem(
            id=f.id,
            filename=f.filename,
            uploaded_at=f.uploaded_at,
            account_id=f.account_id,
            account_display_name=(
                accounts[f.account_id].display_name if f.account_id in accounts else None
            ),
            coverage_start=f.coverage_start,
            coverage_end=f.coverage_end,
            row_count=f.row_count,
            imported_count=counts.get(f.id, 0),
        )
        for f in files
    ]
