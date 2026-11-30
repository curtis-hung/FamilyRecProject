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

from datetime import date, datetime, timedelta
from typing import Literal, Optional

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
    preview_normalized_rows,
    run_ingest,
    xlsx_to_csv_text,
)
from app.models import Account, SourceFile, Transaction, TransactionEvent

router = APIRouter(prefix="/api/accounts", tags=["imports"])
history_router = APIRouter(prefix="/api/imports", tags=["imports"])


# ─── Request models ────────────────────────────────────────────────────────────


class UploadBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str = ""  # CSV text; empty when the file is an .xlsx (see content_b64)
    content_b64: Optional[str] = None  # base64 .xlsx — converted to CSV server-side


AmountStyle = Literal["signed", "positive_out", "debit_credit"]


class MappingIn(BaseModel):
    transaction_date: str
    posted_date: Optional[str] = None
    # How the file writes money in vs out (decision 2026-10-05). None → the
    # bank adapter's default. `amount` is used by the one-column styles;
    # `debit` + `credit` by "debit_credit". Checked in validate_mapping.
    amount_style: Optional[AmountStyle] = None
    amount: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    description: list[str] = Field(min_length=1)
    reference: Optional[str] = None
    notes: Optional[str] = None


class PreviewMappingIn(BaseModel):
    """Lenient mapping for the live preview — every field optional so a partial,
    mid-edit mapping doesn't 422; missing required fields surface as a friendly
    `mapping_error` in the dry-run result instead."""

    transaction_date: str = ""
    posted_date: Optional[str] = None
    amount_style: Optional[AmountStyle] = None
    # Optional: the form sends null for a Debit/Credit layout. (Was `str = ""`,
    # which rejected that with a 422, so the live preview never showed for any
    # Debit/Credit statement — found 2026-11-18 by the Citi template e2e test.)
    amount: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    description: list[str] = Field(default_factory=list)
    reference: Optional[str] = None
    notes: Optional[str] = None


class ImportBody(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str = ""  # CSV text; empty when the file is an .xlsx (see content_b64)
    content_b64: Optional[str] = None  # base64 .xlsx — converted to CSV server-side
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


class MappingWarningOut(BaseModel):
    """A "this download looks mapped wrong" warning (app/ingest/checks.py)."""

    code: str
    message: str


def _warnings_out(ws: list) -> list[MappingWarningOut]:
    return [MappingWarningOut(code=w.code, message=w.message) for w in ws]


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
    sign_warning: Optional[str] = None
    warnings: list[MappingWarningOut] = Field(default_factory=list)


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


class NormalizedPreviewOut(BaseModel):
    rows: list[NormalizedPreviewRowOut]
    row_errors: list[ErrorRowOut]
    mapping_error: Optional[str] = None
    sign_warning: Optional[str] = None
    warnings: list[MappingWarningOut] = Field(default_factory=list)
    # The recognised issuer layout, for the form's "Use the <issuer> layout".
    template_key: Optional[str] = None
    template_display: Optional[str] = None
    template_mapping: Optional[dict] = None


# ─── Helpers ───────────────────────────────────────────────────────────────────


def _get_card(s: Session, account_id: int) -> Account:
    acct = s.get(Account, account_id)
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if acct.kind not in ("credit_card", "central"):
        raise HTTPException(status_code=400, detail="Imports are only supported for accounts")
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


def _csv_text(content: str, content_b64: Optional[str]) -> str:
    """The CSV text to parse, from either a text upload (a real CSV) or a base64
    ``.xlsx`` upload (converted to CSV here). One line so every import endpoint
    accepts a spreadsheet without touching the rest of the path."""
    return xlsx_to_csv_text(content_b64) if content_b64 else content


@router.post("/{account_id}/imports/preview", response_model=PreviewOut)
def preview_import(
    account_id: int, body: UploadBody, s: Session = Depends(get_session)
) -> PreviewOut:
    acct = _get_card(s, account_id)
    try:
        result = build_preview(s, acct, _csv_text(body.content, body.content_b64))
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        # e.g. a non-CSV binary file (an .xlsx dropped into the CSV import).
        raise HTTPException(status_code=422, detail=str(e)) from e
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


class PreviewRowsBody(BaseModel):
    content: str = ""
    content_b64: Optional[str] = None  # base64 .xlsx (converted to CSV server-side)
    mapping: PreviewMappingIn


@router.post("/{account_id}/imports/preview-rows", response_model=NormalizedPreviewOut)
def preview_import_rows(
    account_id: int, body: PreviewRowsBody, s: Session = Depends(get_session)
) -> NormalizedPreviewOut:
    """Live-preview dry run: normalize the first rows under a candidate mapping
    and return the result (signed amounts, parsed dates, merchant, location,
    notes) — no writes, no dedupe. The frontend calls this debounced as the
    operator edits the mapping, so the preview always matches what import does."""
    acct = _get_card(s, account_id)
    try:
        text = _csv_text(body.content, body.content_b64)
    except ValueError as e:
        # An unreadable .xlsx (or non-CSV) → show it inline like a mapping problem.
        return NormalizedPreviewOut(rows=[], row_errors=[], mapping_error=str(e))
    try:
        result = preview_normalized_rows(s, acct, text, body.mapping.model_dump())
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return NormalizedPreviewOut(
        rows=[
            NormalizedPreviewRowOut(
                transaction_date=r.nr.transaction_date,
                posted_date=r.nr.posted_date,
                amount_cents=r.nr.amount_cents,
                description_raw=r.nr.description_raw,
                merchant=r.nr.merchant,
                location_city=r.nr.location_city,
                location_state=r.nr.location_state,
                notes=r.nr.notes,
                reference=r.nr.reference or None,
                category_name=r.category_name,
                cost_center_name=r.cost_center_name,
            )
            for r in result.rows
        ],
        row_errors=[ErrorRowOut(line=e.line, reason=e.reason) for e in result.row_errors],
        mapping_error=result.mapping_error,
        sign_warning=result.sign_warning,
        warnings=_warnings_out(result.warnings),
        template_key=result.template_key,
        template_display=result.template_display,
        template_mapping=result.template_mapping,
    )


@router.post("/{account_id}/imports", response_model=ImportResultOut)
def run_import(
    account_id: int, body: ImportBody, s: Session = Depends(get_session)
) -> ImportResultOut:
    acct = _get_card(s, account_id)
    # The central reimbursement account runs deposit attribution instead of the
    # credit-card cascade (Phase 2); both share run_ingest's parse/dedupe path.
    if acct.kind == "central":
        from app.ingest.central import run_central_ingest

        ingest = run_central_ingest
    else:
        ingest = run_ingest
    try:
        result = ingest(
            s,
            acct,
            body.filename,
            _csv_text(body.content, body.content_b64),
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
        sign_warning=result.sign_warning,
        warnings=_warnings_out(result.warnings),
    )


# ─── Fix the mapping after import (re-map) ─────────────────────────────────────


class RemapFileOut(BaseModel):
    id: int
    filename: str
    uploaded_at: datetime


class RemapLayoutOut(BaseModel):
    signature: str
    headers: list[str]
    mapping: dict
    suggested_mapping: Optional[dict] = None
    files: list[RemapFileOut]
    sample_content: str  # newest file's CSV text — feeds the form's live preview


class RemapInfoOut(BaseModel):
    bank_display: str
    layouts: list[RemapLayoutOut]
    legacy_files: list[RemapFileOut]  # imported before files were kept


class RemapBody(BaseModel):
    signature: str
    mapping: MappingIn


class RemapSampleOut(BaseModel):
    filename: str
    line: int
    before_date: date
    before_amount_cents: int
    before_description: str
    after_date: date
    after_amount_cents: int
    after_description: str


class RemapResultOut(BaseModel):
    files: int
    rows_matched: int
    unreadable: int
    updated: int
    sign_flips: int
    retagged: int
    kept_manual: int
    added: int
    skipped_duplicates: int
    left_as_is: int
    problems: list[str]
    samples: list[RemapSampleOut]
    sign_warning: Optional[str] = None


def _file_out(f: SourceFile) -> RemapFileOut:
    return RemapFileOut(id=f.id, filename=f.filename, uploaded_at=f.uploaded_at)


@router.get("/{account_id}/remap", response_model=RemapInfoOut)
def remap_info(account_id: int, s: Session = Depends(get_session)) -> RemapInfoOut:
    """The account's stored import layouts, each with its current mapping and
    the newest file's text (so the mapping form can live-preview against it)."""
    from app.ingest.adapters import get_adapter
    from app.ingest.remap import account_layouts

    acct = _get_card(s, account_id)
    try:
        adapter = get_adapter(acct.bank)
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    layouts, legacy = account_layouts(s, acct)
    return RemapInfoOut(
        bank_display=adapter.bank_display,
        layouts=[
            RemapLayoutOut(
                signature=lay.signature,
                headers=lay.headers,
                mapping=lay.mapping,
                suggested_mapping=adapter.suggest_mapping(
                    lay.headers, card_templates=acct.kind == "credit_card"
                ),
                files=[_file_out(f) for f in lay.files],
                sample_content=lay.sample_content,
            )
            for lay in layouts
        ],
        legacy_files=[_file_out(f) for f in legacy],
    )


def _remap(s: Session, account_id: int, body: RemapBody, *, dry_run: bool) -> RemapResultOut:
    from app.ingest.remap import remap_account

    acct = _get_card(s, account_id)
    try:
        r = remap_account(s, acct, body.signature, body.mapping.model_dump(), dry_run=dry_run)
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return RemapResultOut(
        files=r.files,
        rows_matched=r.rows_matched,
        unreadable=r.unreadable,
        updated=r.updated,
        sign_flips=r.sign_flips,
        retagged=r.retagged,
        kept_manual=r.kept_manual,
        added=r.added,
        skipped_duplicates=r.skipped_duplicates,
        left_as_is=r.left_as_is,
        problems=r.problems,
        samples=[RemapSampleOut(**vars(x)) for x in r.samples],
        sign_warning=r.sign_warning,
    )


@router.post("/{account_id}/remap/preview", response_model=RemapResultOut)
def remap_preview(
    account_id: int, body: RemapBody, s: Session = Depends(get_session)
) -> RemapResultOut:
    """Dry run: report exactly what applying would change, writing nothing."""
    return _remap(s, account_id, body, dry_run=True)


@router.post("/{account_id}/remap", response_model=RemapResultOut)
def remap_apply(
    account_id: int, body: RemapBody, s: Session = Depends(get_session)
) -> RemapResultOut:
    """Apply a corrected mapping to every stored file of one layout, updating the
    rows in place. All-or-nothing: if any row has a problem, nothing changes."""
    out = _remap(s, account_id, body, dry_run=False)
    if out.problems:  # nothing was written
        raise HTTPException(status_code=409, detail=out.problems)
    return out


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


# ─── Coverage timeline ─────────────────────────────────────────────────────────


class Span(BaseModel):
    start: date
    end: date


class AccountCoverage(BaseModel):
    account_id: int
    account_display_name: str
    covered: list[Span]  # merged spans (adjacent/overlapping unioned)
    gaps: list[Span]  # missing ranges between covered spans


class CoverageResponse(BaseModel):
    min_date: Optional[date] = None
    max_date: Optional[date] = None
    accounts: list[AccountCoverage]


def _merge_spans(spans: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Union overlapping/adjacent spans (consecutive days count as contiguous)."""
    merged: list[tuple[date, date]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _gaps(merged: list[tuple[date, date]]) -> list[tuple[date, date]]:
    gaps: list[tuple[date, date]] = []
    for prev, cur in zip(merged, merged[1:]):
        gap_start = prev[1] + timedelta(days=1)
        gap_end = cur[0] - timedelta(days=1)
        if gap_start <= gap_end:
            gaps.append((gap_start, gap_end))
    return gaps


@history_router.get("/coverage", response_model=CoverageResponse)
def coverage(s: Session = Depends(get_session)) -> CoverageResponse:
    """Per credit-card account: merged coverage spans + the gaps between them,
    derived from the union of each account's source-file spans. Drives the
    Accounts-tab coverage timeline and (later) Phase 2's reconcile-window gating."""
    files = (
        s.query(SourceFile)
        .filter(SourceFile.coverage_start.isnot(None), SourceFile.coverage_end.isnot(None))
        .all()
    )
    by_account: dict[int, list[tuple[date, date]]] = {}
    for f in files:
        if f.account_id is not None:
            by_account.setdefault(f.account_id, []).append((f.coverage_start, f.coverage_end))

    accounts = (
        s.query(Account)
        .filter(Account.kind == "credit_card")
        .order_by(Account.sort_order, Account.display_name)
        .all()
    )
    out: list[AccountCoverage] = []
    all_dates: list[date] = []
    for a in accounts:
        merged = _merge_spans(by_account.get(a.id, []))
        for st, en in merged:
            all_dates.extend((st, en))
        out.append(
            AccountCoverage(
                account_id=a.id,
                account_display_name=a.display_name,
                covered=[Span(start=st, end=en) for st, en in merged],
                gaps=[Span(start=st, end=en) for st, en in _gaps(merged)],
            )
        )

    return CoverageResponse(
        min_date=min(all_dates) if all_dates else None,
        max_date=max(all_dates) if all_dates else None,
        accounts=out,
    )


# ─── Delete an import ──────────────────────────────────────────────────────────


class DeleteImportResult(BaseModel):
    deleted_transactions: int


@history_router.delete("/{source_file_id}", response_model=DeleteImportResult)
def delete_import(source_file_id: int, s: Session = Depends(get_session)) -> DeleteImportResult:
    """Undo an import: delete the source file's transactions (and their audit
    events), then the source-file record. Frees the dedupe slots so a corrected
    file re-imports cleanly. Manual edits on those rows are lost."""
    sf = s.get(SourceFile, source_file_id)
    if sf is None:
        raise HTTPException(status_code=404, detail="Import not found")

    txn_ids = s.query(Transaction.id).filter_by(source_file_id=source_file_id)
    n = s.query(func.count(Transaction.id)).filter_by(source_file_id=source_file_id).scalar() or 0
    s.query(TransactionEvent).filter(TransactionEvent.transaction_id.in_(txn_ids)).delete(
        synchronize_session=False
    )
    s.query(Transaction).filter_by(source_file_id=source_file_id).delete(synchronize_session=False)
    s.delete(sf)
    s.flush()
    return DeleteImportResult(deleted_transactions=n)
