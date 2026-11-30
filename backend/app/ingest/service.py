"""Ingest orchestration: CSV bytes → normalized, sentinel-tagged transactions.

Flow (slice 1A.3):
1. Parse the CSV into a header row + data rows (robust to ragged rows / BOM).
2. Resolve the account's bank adapter and the column mapping (saved mapping for
   this header signature, else the adapter's suggestion, else the one the user
   just confirmed in the column-mapping UI).
3. Normalize each row to the internal schema, applying the adapter's sign
   convention. Rows that can't be parsed (junk/total lines) are collected as
   `errors`, never silently dropped.
4. Tag every row with the sentinels (`Uncategorized` + `Unassigned-Personal`,
   both red) — the only categorizer that exists this slice. `categorizer_source`
   and `entity_source` are `'sentinel'`.
5. Dedupe on the SHA-1 key (docs/architecture.md §2). Duplicates are skipped and
   reported verbatim so the operator can see them — silent dedupe is
   unacceptable. A row whose base key is in `force_keys` is imported anyway with
   a salted key (the "Force-import as new" affordance).
6. Record the upload in `source_files` and (optionally) persist the mapping.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from sqlalchemy.orm import Session

from app import categorizer
from app.ingest.adapters import get_adapter
from app.ingest.adapters.base import REQUIRED_FIELDS, FieldMapping, amount_columns
from app.ingest.location import parse_location
from app.ingest.normalize import (
    best_effort_merchant,
    compute_dedupe_key,
    header_signature,
    normalize_description,
    parse_amount_cents,  # noqa: F401  (re-exported for tests/back-compat)
    parse_date,
)
from app.models import (
    Account,
    Category,
    CostCenter,
    CsvColumnMapping,
    SourceFile,
    Transaction,
    TransactionEvent,
)

# Injectable per-row classification (run_ingest). The default is the credit-card
# cascade; Phase 2's central account injects deposit attribution instead.
RowClassifier = Callable[["NormalizedRow"], "categorizer.CategorizationResult"]
PostClassifier = Callable[["Session", "Transaction"], None]


# ─── Parsed/normalized intermediate shapes ─────────────────────────────────────


@dataclass
class NormalizedRow:
    posted_date: date
    transaction_date: date
    amount_cents: int
    description_raw: str
    description_normalized: str
    merchant: str | None
    reference: str  # bank's per-transaction id, or "" if the file has none
    location_city: str | None = None  # parsed from description_raw (§3.3.1)
    location_state: str | None = None  # canonical 2-letter code, or None
    notes: str | None = None  # optional free-text column → transaction.notes
    dedupe_key: str = ""  # assigned in run_ingest once the file-wide ordinal is known


@dataclass
class SkippedRow:
    dedupe_key: str
    posted_date: date
    description_raw: str
    amount_cents: int


@dataclass
class ErrorRow:
    line: int
    reason: str
    raw: dict[str, str]


@dataclass
class PreviewResult:
    headers: list[str]
    signature: str
    bank_display: str
    saved_mapping: FieldMapping | None
    suggested_mapping: FieldMapping | None
    sample_rows: list[dict[str, str]]
    row_count: int


@dataclass
class ImportResult:
    imported: int
    skipped: int
    errors: int
    skipped_rows: list[SkippedRow] = field(default_factory=list)
    error_rows: list[ErrorRow] = field(default_factory=list)
    imported_preview: list[NormalizedRow] = field(default_factory=list)
    source_file_id: int | None = None
    signature: str | None = None
    mapping_saved: bool = False
    sign_warning: str | None = None  # see sign_check()
    warnings: list = field(default_factory=list)  # checks.Check — "looks mapped wrong"


def file_checks(account: Account, adapter, headers, rows, mapping, parsed, sign_warning):
    """Run the "does this look mapped wrong?" checks (app/ingest/checks.py)."""
    from app.ingest.checks import mapping_checks

    return mapping_checks(
        account_kind=account.kind,
        account_bank=account.bank,
        account_last4=account.last4,
        default_style=adapter.default_amount_style,
        headers=headers,
        rows=rows,
        mapping=mapping,
        parsed=parsed,
        sign_warning=sign_warning,
    )


# ─── Sign sanity check ─────────────────────────────────────────────────────────

# A credit-card statement is mostly charges (money out) with a few payments and
# refunds (money in). If most rows land as money IN, the file almost certainly
# writes charges as positive and the amount style is wrong — which would make
# every charge look like a reimbursement. Not applied to the central (bank)
# account, where deposits legitimately dominate.
_SIGN_CHECK_MIN_ROWS = 4


def sign_check(account: Account, amounts: list[int]) -> str | None:
    """A plain-language warning when a card file's signs look reversed, else None."""
    if account.kind != "credit_card" or len(amounts) < _SIGN_CHECK_MIN_ROWS:
        return None
    money_in = sum(1 for a in amounts if a > 0)
    if money_in * 2 <= len(amounts):
        return None
    return (
        f"{money_in} of {len(amounts)} rows are money IN. On a credit card most rows "
        "should be charges (money out), so this file probably writes charges as "
        'positive numbers. Check "Amount style" — try "Money out is positive".'
    )


# ─── CSV parsing ───────────────────────────────────────────────────────────────


_ZIP_MAGIC = "PK\x03\x04"


def _looks_binary(text: str) -> bool:
    """True when the content is clearly not a text CSV — an Office/zip file
    (``.xlsx`` / ``.docx``), a legacy binary Office file, or otherwise binary.
    Someone dropping a spreadsheet into the CSV import used to have its raw bytes
    parsed into a garbage "column"; this lets us reject it with a clear message
    instead. Conservative: it only fires on unmistakable binary signals, never on
    a real CSV (which has no NUL bytes, no zip header, and decodes cleanly)."""
    head = text[:64]
    if head.startswith(_ZIP_MAGIC) or "[Content_Types].xml" in text[:4000]:
        return True  # .xlsx / .docx — a zip container
    probe = text[:4096]
    if "\x00" in probe:
        return True  # a NUL byte → binary (e.g. a legacy .xls)
    # A high density of Unicode replacement chars means binary bytes were decoded
    # as text (what the browser's File.text() does to a non-UTF-8 file).
    if probe and probe.count("�") / len(probe) > 0.1:
        return True
    return False


def parse_csv(content: str) -> tuple[list[str], list[dict[str, str]]]:
    """Return (headers, rows). Robust to a leading BOM, blank lines, rows that
    are shorter/longer than the header (padded/truncated to fit), and any line
    ending — LF, CRLF, or bare CR (old-Mac / some bank exports). The ``newline=''``
    hands newline handling to the csv module, which recognizes all three and still
    honors newlines embedded inside quoted fields; without it a bare-CR file trips
    "new-line character seen in unquoted field".

    Raises ``ValueError`` if handed a non-CSV binary file (e.g. an ``.xlsx``), so
    the caller can tell the operator to export it as CSV instead of showing them a
    row of parsed garbage."""
    text = content.lstrip("﻿")
    if _looks_binary(text):
        raise ValueError(
            "This doesn't look like a CSV file. If it's an Excel file (.xlsx or .xls), "
            "open it and use File → Save As (or Export) to save a .csv, then upload that."
        )
    raw_rows = [r for r in csv.reader(io.StringIO(text, newline="")) if any(c.strip() for c in r)]
    if not raw_rows:
        return [], []
    headers, data = _split_header(raw_rows)
    width = len(headers)
    rows: list[dict[str, str]] = []
    for r in data:
        cells = (list(r) + [""] * width)[:width]
        rows.append(dict(zip(headers, cells, strict=True)))
    return headers, rows


def _looks_like_date(cell: str) -> bool:
    try:
        parse_date(cell)
        return True
    except ValueError:
        return False


def _split_header(raw_rows: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Find the header row (decision 2026-11-18, issuer templates).

    - Normally it's the first row — unchanged for every file that already imported.
    - Some downloads start with summary lines (Barclays' account banner, a raw
      Bank of America checking export's balance summary). If the first row has
      no column named like a date, the first later row (within the top 15) with
      at least 3 filled cells, one of them containing "date", is the header.
    - Some have no header at all (Wells Fargo: the first row is already a
      transaction). Then the columns are named — after the issuer's layout when
      the column count matches one (templates.positional_headers), else
      "Column 1", "Column 2", … — and every row is data."""
    from app.ingest import templates

    def is_header(r: list[str]) -> bool:
        # A header names a date column but holds no actual date (a transaction
        # row always does — so "ACCOUNT UPDATE FEE" can't pass for a header).
        filled = [c.strip() for c in r if c.strip()]
        return (
            len(filled) >= 3
            and any("date" in c.lower() for c in filled)
            and not any(_looks_like_date(c) for c in filled)
        )

    first = raw_rows[0]
    if not is_header(first):
        for i, r in enumerate(raw_rows[1:15], start=1):
            if is_header(r):
                return [h.strip() for h in r], raw_rows[i + 1 :]
        if first and _looks_like_date(first[0]):
            t = templates.positional_template(first)
            names = list(t.positional_headers) if t else [f"Column {i}" for i in range(1, len(first) + 1)]
            return names, raw_rows
    return [h.strip() for h in first], raw_rows[1:]


def xlsx_to_csv_text(content_b64: str) -> str:
    """Convert an uploaded ``.xlsx`` (base64) into CSV text, so the entire CSV
    import path — column mapping, live preview, normalize, dedupe, insert —
    handles a spreadsheet unchanged. Uses the workbook's **first sheet** (an
    operator's bank statement is single-sheet), reusing the same openpyxl reader
    as the Historical tab. Raises ``ValueError`` (``WorkbookError`` is a subclass)
    on a file that isn't a readable workbook, so the caller returns a clean 422."""
    from app.ingest.excel import decode_workbook, read_sheets

    sheets = read_sheets(decode_workbook(content_b64), include_rows=True)
    if not sheets:
        raise ValueError("The Excel file has no sheets.")
    sd = sheets[0]
    if not sd.headers:
        raise ValueError("The first sheet of the Excel file has no header row.")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(sd.headers)
    for row in sd.rows:
        writer.writerow([row.get(h, "") for h in sd.headers])
    return buf.getvalue()


# ─── Mapping helpers ───────────────────────────────────────────────────────────


def _description_columns(mapping: FieldMapping) -> list[str]:
    desc = mapping.get("description")
    if isinstance(desc, str):
        return [desc]
    if isinstance(desc, list):
        return [c for c in desc if c]
    return []


def validate_mapping(
    mapping: FieldMapping, headers: list[str], default_style: str = "signed"
) -> None:
    """Raise ValueError if the mapping is missing a required field, names an
    unknown amount style, or points at a column that isn't in the header row.
    `default_style` is the adapter's style for mappings saved without one."""
    header_set = set(headers)
    for fld in REQUIRED_FIELDS:
        if not mapping.get(fld):
            raise ValueError(f"Mapping is missing required field: {fld}")
    _, amount_cols = amount_columns(mapping, default_style)
    cols = [
        mapping["transaction_date"],
        mapping.get("posted_date") or mapping["transaction_date"],
        *amount_cols,
        *_description_columns(mapping),
    ]
    ref = mapping.get("reference")
    if ref:
        cols.append(ref)
    notes_col = mapping.get("notes")
    if notes_col:
        cols.append(notes_col)
    for col in cols:
        if col not in header_set:
            raise ValueError(f"Mapped column not found in file: {col!r}")
    if not _description_columns(mapping):
        raise ValueError("Mapping is missing required field: description")


def _normalize_row(
    adapter, mapping: FieldMapping, account_id: int, raw: dict[str, str]
) -> NormalizedRow:
    tx_date = parse_date(raw[mapping["transaction_date"]])
    posted_col = mapping.get("posted_date") or mapping["transaction_date"]
    posted = parse_date(raw[posted_col])
    amount_cents = adapter.row_amount_cents(mapping, raw)

    desc_cols = _description_columns(mapping)
    parts = [raw.get(c, "").strip() for c in desc_cols]
    description_raw = " ".join(p for p in parts if p).strip()
    if not description_raw:
        raise ValueError("Row has an empty description")

    description_normalized = normalize_description(description_raw)
    merchant = best_effort_merchant(parts[0] if parts and parts[0] else description_raw)
    ref_col = mapping.get("reference")
    reference = raw.get(ref_col, "").strip() if isinstance(ref_col, str) and ref_col else ""
    notes_col = mapping.get("notes")
    notes = raw.get(notes_col, "").strip() or None if isinstance(notes_col, str) and notes_col else None
    city, state = parse_location(description_raw, merchant)
    return NormalizedRow(
        posted_date=posted,
        transaction_date=tx_date,
        amount_cents=amount_cents,
        description_raw=description_raw,
        description_normalized=description_normalized,
        merchant=merchant,
        reference=reference,
        location_city=city,
        location_state=state,
        notes=notes,
    )


# ─── Preview ───────────────────────────────────────────────────────────────────


def build_preview(s: Session, account: Account, content: str) -> PreviewResult:
    """Analyze an uploaded CSV without writing anything.

    Drives the column-mapping UI: returns the headers, a few sample rows, the
    saved mapping for this header signature (if the operator mapped this layout
    before), and the adapter's suggested mapping for a first-time layout.
    """
    adapter = get_adapter(account.bank)
    headers, rows = parse_csv(content)
    sig = header_signature(headers)

    saved = (
        s.query(CsvColumnMapping)
        .filter_by(account_id=account.id, mapping_signature=sig)
        .first()
    )
    saved_mapping = _load_mapping(saved) if saved else None

    return PreviewResult(
        headers=headers,
        signature=sig,
        bank_display=adapter.bank_display,
        saved_mapping=saved_mapping,
        suggested_mapping=adapter.suggest_mapping(
            headers, card_templates=account.kind == "credit_card"
        ),
        sample_rows=rows[:5],
        row_count=len(rows),
    )


@dataclass
class PreviewRow:
    nr: NormalizedRow
    category_name: str  # the category this row would be tagged with (from the cascade)
    cost_center_name: str  # likewise the cost center


@dataclass
class NormalizedPreview:
    rows: list[PreviewRow]
    row_errors: list[ErrorRow]
    mapping_error: str | None = None
    sign_warning: str | None = None  # computed over the whole file, not just `rows`
    warnings: list = field(default_factory=list)  # checks.Check, over the whole file
    # The recognised issuer layout + its mapping in this file's spelling, so the
    # form can offer "Use the <issuer> layout".
    template_key: str | None = None
    template_display: str | None = None
    template_mapping: FieldMapping | None = None


def preview_normalized_rows(
    s: Session, account: Account, content: str, mapping: FieldMapping, *, limit: int = 10
) -> NormalizedPreview:
    """Dry-run: normalize the first `limit` rows under a candidate mapping and run
    the cascade over each — no dedupe, no writes, no AI (the network layer is a
    separate opt-in post-step). Powers the live import preview, so what the
    operator sees (signed amount, parsed dates, merchant, location, notes, and the
    category / cost center each row would get) matches what import produces. A
    mapping-level problem (missing required field, or a column not in the file)
    comes back as `mapping_error` instead of raising, so the UI can show it inline
    while the operator is still choosing columns."""
    adapter = get_adapter(account.bank)
    try:
        headers, rows = parse_csv(content)
        validate_mapping(mapping, headers, adapter.default_amount_style)
    except ValueError as e:
        return NormalizedPreview(rows=[], row_errors=[], mapping_error=str(e))

    # The sign check looks at every row's amount (cheap — no cascade), so a file
    # whose first rows happen to be payments doesn't mislead it.
    amounts: list[int] = []
    for raw in rows:
        try:
            amounts.append(adapter.row_amount_cents(mapping, raw))
        except (ValueError, KeyError):
            continue

    rules = categorizer.load_rules(s)
    learned = categorizer.load_learned_map(s)
    geo = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    cat_names = {c.id: c.name for c in s.query(Category).all()}
    cc_names = {c.id: c.name for c in s.query(CostCenter).all()}

    out_rows: list[PreviewRow] = []
    errors: list[ErrorRow] = []
    for idx, raw in enumerate(rows[:limit]):
        try:
            nr = _normalize_row(adapter, mapping, account.id, raw)
        except (ValueError, KeyError) as e:
            errors.append(ErrorRow(line=idx + 2, reason=str(e), raw=raw))
            continue
        facts = categorizer.TxnFacts(
            merchant=nr.merchant,
            description_raw=nr.description_raw,
            description_normalized=nr.description_normalized,
            amount_cents=nr.amount_cents,
            account_id=account.id,
            default_cost_center_id=account.default_cost_center_id,
            location_city=nr.location_city,
            location_state=nr.location_state,
        )
        r = categorizer.categorize(facts, rules, learned, sentinels, geo)
        out_rows.append(
            PreviewRow(nr, cat_names.get(r.category_id, "?"), cc_names.get(r.cost_center_id, "?"))
        )
    sign_warning = sign_check(account, amounts)
    # The "looks mapped wrong" checks read the whole file, not just the preview rows.
    parsed, _ = normalize_rows(adapter, mapping, account.id, rows)
    warnings, tmpl = file_checks(
        account, adapter, headers, rows, mapping, [nr for _, nr in parsed], sign_warning
    )
    from app.ingest import templates

    return NormalizedPreview(
        rows=out_rows,
        row_errors=errors,
        sign_warning=sign_warning,
        warnings=warnings,
        template_key=tmpl.key if tmpl else None,
        template_display=tmpl.display if tmpl else None,
        template_mapping=templates.resolve(tmpl, headers) if tmpl else None,
    )


# ─── Ingest ────────────────────────────────────────────────────────────────────


def _load_mapping(row: CsvColumnMapping) -> FieldMapping:
    import json

    return json.loads(row.mapping_json)


def build_card_classifier(s: Session, account: Account) -> RowClassifier:
    """The credit-card cascade as a per-row classifier (rules → learned map →
    geography → card default → sentinels), with the lookups loaded once."""
    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)

    def classify(nr: NormalizedRow) -> categorizer.CategorizationResult:
        return categorizer.categorize(
            categorizer.TxnFacts(
                merchant=nr.merchant,
                description_raw=nr.description_raw,
                description_normalized=nr.description_normalized,
                amount_cents=nr.amount_cents,
                account_id=account.id,
                default_cost_center_id=account.default_cost_center_id,
                location_city=nr.location_city,
                location_state=nr.location_state,
            ),
            rules,
            learned_map,
            sentinels,
            geo_rules,
        )

    return classify


def normalize_rows(
    adapter, mapping: FieldMapping, account_id: int, rows: list[dict[str, str]]
) -> tuple[list[tuple[int, NormalizedRow]], list[ErrorRow]]:
    """Normalize every row of a file and assign its dedupe key. Returns the
    parsed rows as ``(row index, row)`` plus the rows that couldn't be read.

    The dedupe key's discriminator is the bank reference when present, else the
    occurrence index among identical rows within this file — so legitimate repeat
    charges (e.g. two same-fare subway rides) import as distinct while
    re-importing the file still dedupes. Shared by import and re-map, so a
    re-read file gets exactly the keys a fresh import would."""
    normalized: list[tuple[int, NormalizedRow]] = []
    errors: list[ErrorRow] = []
    occurrence: dict[tuple[date, int, str], int] = defaultdict(int)
    for idx, raw in enumerate(rows):
        try:
            nr = _normalize_row(adapter, mapping, account_id, raw)
        except (ValueError, KeyError) as e:
            errors.append(ErrorRow(line=idx + 2, reason=str(e), raw=raw))  # +2: header + 1-index
            continue
        base = (nr.posted_date, nr.amount_cents, nr.description_normalized)
        if nr.reference:
            discriminator = nr.reference
        else:
            discriminator = f"#{occurrence[base]}"
            occurrence[base] += 1
        nr.dedupe_key = compute_dedupe_key(
            account_id, nr.posted_date, nr.amount_cents, nr.description_normalized, discriminator
        )
        normalized.append((idx, nr))
    return normalized, errors


def forced_key(base_key: str, source_file_id: int, idx: int) -> str:
    """The salted key of a force-imported duplicate (unique, and still tied to
    its file row so a re-map can find it)."""
    return f"{base_key}:forced:{source_file_id}:{idx}"


def insert_row(
    s: Session,
    account: Account,
    nr: NormalizedRow,
    key: str,
    result: categorizer.CategorizationResult,
    *,
    source: str,
    source_file_id: int,
) -> Transaction:
    """Write one normalized row as a transaction, plus its cascade audit events."""
    import json

    txn = Transaction(
        account_id=account.id,
        posted_date=nr.posted_date,
        transaction_date=nr.transaction_date,
        amount_cents=nr.amount_cents,
        currency="USD",
        description_raw=nr.description_raw,
        description_normalized=nr.description_normalized,
        merchant=nr.merchant,
        location_city=nr.location_city,
        location_state=nr.location_state,
        notes=nr.notes,
        category_id=result.category_id,
        cost_center_id=result.cost_center_id,
        category_flag=result.category_flag,
        entity_flag=result.entity_flag,
        categorizer_source=result.categorizer_source,
        categorizer_ref_id=result.categorizer_ref_id,
        categorizer_confidence=result.categorizer_confidence,
        categorizer_explanation=result.categorizer_explanation,
        entity_source=result.entity_source,
        entity_ref_id=result.entity_ref_id,
        entity_confidence=result.entity_confidence,
        entity_explanation=result.entity_explanation,
        source=source,
        source_file_id=source_file_id,
        dedupe_key=key,
    )
    s.add(txn)
    if result.events:
        s.flush()  # need txn.id for the audit events
        for kind, payload in result.events:
            s.add(
                TransactionEvent(transaction_id=txn.id, kind=kind, payload_json=json.dumps(payload))
            )
    return txn


def save_account_mapping(s: Session, account_id: int, sig: str, mapping: FieldMapping) -> bool:
    """Remember `mapping` for this account + header layout. True if it changed."""
    import json

    existing = (
        s.query(CsvColumnMapping).filter_by(account_id=account_id, mapping_signature=sig).first()
    )
    if existing is None:
        s.add(
            CsvColumnMapping(
                account_id=account_id, mapping_signature=sig, mapping_json=json.dumps(mapping)
            )
        )
        return True
    if existing.mapping_json != json.dumps(mapping):
        existing.mapping_json = json.dumps(mapping)
        return True
    return False


def run_ingest(
    s: Session,
    account: Account,
    filename: str,
    content: str,
    mapping: FieldMapping,
    *,
    save_mapping: bool = False,
    force_keys: list[str] | None = None,
    classify: "RowClassifier | None" = None,
    source: str = "csv_credit_card",
    post_classify: "PostClassifier | None" = None,
) -> ImportResult:
    import json

    adapter = get_adapter(account.bank)
    headers, rows = parse_csv(content)
    validate_mapping(mapping, headers, adapter.default_amount_style)
    sig = header_signature(headers)
    force = set(force_keys or [])

    # Row classification is injectable so non-credit-card sources (Phase 2's
    # central reimbursement account) can run their own attribution while reusing
    # this parse / dedupe / source-file scaffolding. The default is the existing
    # credit-card cascade + the opt-in Claude fallback — behavior unchanged.
    classifier = None
    if classify is None:
        classify = build_card_classifier(s, account)

        # Claude fallback (slice 1A.9) only runs at ingest when the operator has
        # both set a key and turned on "auto-classify with AI" — a paid network
        # call, so it's opt-in. Built once per batch; None when off or no key.
        from app.models import SETTING_CLAUDE_AUTO_CLASSIFY, Setting

        auto = s.get(Setting, SETTING_CLAUDE_AUTO_CLASSIFY)
        if post_classify is None and auto is not None and auto.value == "true":
            from app import claude_classify

            classifier = claude_classify.build_classifier(s)
            if classifier is not None:

                def post_classify(session: Session, txn: Transaction) -> None:
                    classifier.classify_txn(session, txn)

    # Pre-load existing dedupe keys for this account in one query.
    existing_keys: set[str] = {
        k
        for (k,) in s.query(Transaction.dedupe_key)
        .filter(Transaction.account_id == account.id)
        .all()
    }

    # First pass: normalize + assign each row's dedupe key, and compute coverage
    # from every successfully-parsed row.
    normalized, errors = normalize_rows(adapter, mapping, account.id, rows)

    coverage = [nr.posted_date for _, nr in normalized]
    coverage_start = min(coverage) if coverage else None
    coverage_end = max(coverage) if coverage else None

    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    source_file = SourceFile(
        account_id=account.id,
        filename=filename,
        sha256=sha,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        row_count=len(normalized),
        # Kept so the mapping can be fixed after import (ingest/remap.py).
        content_text=content,
        mapping_json=json.dumps(mapping),
    )
    s.add(source_file)
    s.flush()  # need source_file.id for forced-key salting + FK

    seen: set[str] = set(existing_keys)
    imported_preview: list[NormalizedRow] = []
    skipped_rows: list[SkippedRow] = []
    imported = 0

    for idx, nr in normalized:
        is_dup = nr.dedupe_key in seen
        if is_dup and nr.dedupe_key not in force:
            skipped_rows.append(
                SkippedRow(
                    dedupe_key=nr.dedupe_key,
                    posted_date=nr.posted_date,
                    description_raw=nr.description_raw,
                    amount_cents=nr.amount_cents,
                )
            )
            continue

        # Forced duplicate → salt the key so the UNIQUE constraint holds while
        # still writing the row the operator explicitly asked to keep.
        key = forced_key(nr.dedupe_key, source_file.id, idx) if is_dup else nr.dedupe_key

        txn = insert_row(
            s, account, nr, key, classify(nr), source=source, source_file_id=source_file.id
        )
        # AI fallback: only for rows that fell through to a sentinel (opt-in).
        if post_classify is not None:
            post_classify(s, txn)
        seen.add(key)
        imported += 1
        if len(imported_preview) < 100:
            imported_preview.append(nr)

    mapping_saved = save_account_mapping(s, account.id, sig, mapping) if save_mapping else False

    s.flush()

    sign_warning = sign_check(account, [nr.amount_cents for _, nr in normalized])
    warnings, _ = file_checks(
        account, adapter, headers, rows, mapping, [nr for _, nr in normalized], sign_warning
    )
    return ImportResult(
        imported=imported,
        skipped=len(skipped_rows),
        errors=len(errors),
        skipped_rows=skipped_rows,
        error_rows=errors[:50],
        imported_preview=imported_preview,
        source_file_id=source_file.id,
        signature=sig,
        mapping_saved=mapping_saved,
        sign_warning=sign_warning,
        warnings=warnings,
    )
