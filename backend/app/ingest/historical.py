"""Historical Excel import (slice 1B.1, docs/architecture.md §8).

A dev/training tool — **not** part of the shipped operator experience. The
trainer uploads a consolidated historical workbook on Mac; each sheet is mapped
and imported into the same `transactions` table marked ``source =
'excel_historical'``. These rows power trend dashboards but are excluded from
running tallies by date (§8.2) and are stripped from the sealed ``seed.db``
(§8.4).

What this foundation chunk does, per sheet:
1. Normalize each row with the *same* helpers the live CSV import uses
   (parse_date / parse_amount_cents / normalize_description / parse_location)
   plus a per-sheet ``flip_sign`` toggle for the amount convention.
2. Run the full categorization cascade (mostly hitting sentinels — expected,
   since no rules exist yet for historical merchants).
3. **Overlay the historical category column** when one is mapped: resolve the
   raw label to a Category, *creating it as an inactive proposal*
   (``proposed_by='historical_seed'``) if it's new. The transaction's category
   source becomes ``'historical_seed'``; the flag is green when the label maps
   to an existing active category, yellow when it's a fresh proposal awaiting
   approval (§2.1 — proposals are approved before going live).
4. Dedupe account-scoped (same key as CSV) and record a `source_files` row per
   imported sheet so the import-history + coverage views include it.

Deferred to later chunks of this slice: canonical category variant review/merge
(§8.1 step 4), seed-rule generation into the learned vendor map (step 5), and the
``seed.db`` export (§8.4). Costco/Amazon item linking is out of scope entirely
(§2.4).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import categorizer
from app.ingest.excel import WorkbookError, decode_workbook, read_sheets
from app.ingest.location import parse_location
from app.ingest.normalize import (
    best_effort_merchant,
    compute_dedupe_key,
    normalize_description,
    parse_amount_cents,
    parse_date,
)
from app.models import (
    Account,
    CategorizationObject,
    Category,
    CostCenter,
    GeographyRule,
    LearnedVendorMap,
    SourceFile,
    Transaction,
    TransactionEvent,
)

# The synthetic account that holds "all-cards consolidated" historical rows when
# the trainer doesn't attribute a sheet to a specific card. Kept inactive so it
# never shows up in the operator's CSV-import card picker; referenced in the
# wizard via a null account_id rather than by name.
SYNTHETIC_HISTORICAL_BANK = "historical"
SYNTHETIC_HISTORICAL_NAME = "Historical (consolidated)"

CATEGORIZER_SOURCE = "historical_seed"
PROPOSED_BY = "historical_seed"
SOURCE = "excel_historical"


# ─── Plan / result shapes ───────────────────────────────────────────────────────


@dataclass
class HistoricalMapping:
    transaction_date: str
    amount: str
    description: list[str]
    posted_date: str | None = None
    merchant: str | None = None  # explicit merchant column (else best-effort from desc)
    category: str | None = None  # the historical "Category" column, overlaid on the cascade
    cost_center: str | None = None  # the historical cost-center/person column, overlaid on the cascade
    location: str | None = None  # explicit location column (else parsed from desc)
    reference: str | None = None  # per-row id; disambiguates real dup charges from re-imports
    notes: str | None = None  # optional free-text column → transaction.notes


@dataclass
class SheetPlan:
    sheet_name: str
    action: str = "import"  # 'import' | 'skip'
    account_id: int | None = None  # None → synthetic "Historical (consolidated)"
    flip_sign: bool = False
    mapping: HistoricalMapping | None = None


@dataclass
class SheetPreview:
    name: str
    headers: list[str]
    sample_rows: list[dict[str, str]]
    row_count: int
    suggested_mapping: dict


@dataclass
class SheetImportResult:
    sheet_name: str
    status: str  # 'imported' | 'skipped'
    account_display_name: str | None
    imported: int = 0
    skipped: int = 0
    errors: int = 0
    error_samples: list[str] = field(default_factory=list)


@dataclass
class HistoricalImportResult:
    sheets: list[SheetImportResult] = field(default_factory=list)
    imported: int = 0
    skipped: int = 0
    errors: int = 0
    created_categories: list[str] = field(default_factory=list)  # new inactive proposals


# ─── Mapping suggestion ─────────────────────────────────────────────────────────


def _find(headers: list[str], *needles: str) -> str | None:
    """First header whose lowercased name contains any needle (in needle order)."""
    lower = [(h.strip().lower(), h) for h in headers]
    for needle in needles:
        for low, orig in lower:
            if needle in low:
                return orig
    return None


def suggest_historical_mapping(headers: list[str]) -> dict:
    """Best-effort per-field pre-fill for the column-mapping form.

    More lenient than the CSV adapters' all-or-nothing `suggest_mapping`: each
    field is guessed independently so the trainer gets a partial pre-fill even
    for an odd layout, and can fix it before importing.
    """
    date_col = _find(headers, "date")
    amount_col = _find(headers, "amount", "amt", "debit", "charge", "total")
    desc_col = _find(headers, "description", "payee", "name", "memo", "detail", "merchant", "vendor")
    merchant_col = _find(headers, "merchant", "vendor", "payee")
    category_col = _find(headers, "category", "categ", "type", "class")
    cost_center_col = _find(headers, "cost center", "costcenter", "cost centre", "person", "entity", "building", "property")
    location_col = _find(headers, "location", "city", "address")
    reference_col = _find(headers, "reference", "transaction id", "trans id", "ref", "id")
    notes_col = _find(headers, "notes", "comment", "note")  # not "memo" (that's description)
    return {
        "transaction_date": date_col or "",
        "posted_date": "",
        "amount": amount_col or "",
        "description": [desc_col] if desc_col else [],
        "merchant": merchant_col,
        "category": category_col,
        "cost_center": cost_center_col,
        "location": location_col,
        "reference": reference_col,
        "notes": notes_col,
    }


def build_historical_preview(content_b64: str) -> list[SheetPreview]:
    """Read the workbook (no writes) and return per-sheet headers + samples."""
    data = decode_workbook(content_b64)
    sheets = read_sheets(data, sample=5, include_rows=False)
    return [
        SheetPreview(
            name=sd.name,
            headers=sd.headers,
            sample_rows=sd.sample_rows,
            row_count=sd.row_count,
            suggested_mapping=suggest_historical_mapping(sd.headers),
        )
        for sd in sheets
    ]


@dataclass
class PreviewRow:
    """One dry-run preview row: the normalized fields plus the category and cost
    center the row *would* be tagged with (cascade + any historical overlay),
    resolved read-only (no categories/cost-centers are created)."""

    transaction_date: date
    posted_date: date
    amount_cents: int
    description_raw: str
    merchant: str | None
    location_city: str | None
    location_state: str | None
    notes: str | None
    reference: str | None
    category_name: str
    cost_center_name: str


@dataclass
class HistoricalRowsPreview:
    rows: list["PreviewRow"]
    row_errors: list[tuple[int, str]]  # (line_number, reason)
    mapping_error: str | None = None


def preview_historical_rows(
    s: Session,
    content_b64: str,
    sheet_name: str,
    m: HistoricalMapping,
    flip_sign: bool,
    *,
    account_id: int | None = None,
    limit: int = 10,
) -> HistoricalRowsPreview:
    """Dry-run the first `limit` rows of one sheet under a candidate mapping +
    flip-sign — no writes, no dedupe. Reuses `_normalize_fields` and the real
    cascade, then applies the same category / cost-center overlays as import
    (read-only: an unknown category shows as "… (new category)", an unknown cost
    center as "… (no match)"; neither is created here). So the preview matches
    what import produces. A mapping-level problem comes back as `mapping_error`."""
    data = decode_workbook(content_b64)
    sheets = {sd.name: sd for sd in read_sheets(data, include_rows=True)}
    sd = sheets.get(sheet_name)
    if sd is None:
        raise WorkbookError(f"Sheet not found: {sheet_name}")
    try:
        _validate_mapping(m)
    except ValueError as e:
        return HistoricalRowsPreview(rows=[], row_errors=[], mapping_error=str(e))
    desc_cols = [c for c in m.description if c]
    posted_col = m.posted_date or m.transaction_date

    rules = categorizer.load_rules(s)
    learned = categorizer.load_learned_map(s)
    geo = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    cats = s.query(Category).all()
    cat_names = {c.id: c.name for c in cats}
    cats_by_slug = {c.slug: c.id for c in cats}
    cc_names = {c.id: c.name for c in s.query(CostCenter).all()}
    cc_resolver = _CostCenterResolver(s)

    default_cc_id: int | None = None
    facts_account_id = 0  # 0 = "no specific card" (consolidated); account-scoped rules won't match
    if account_id is not None:
        acct = s.get(Account, account_id)
        if acct is not None:
            facts_account_id = acct.id
            default_cc_id = acct.default_cost_center_id

    rows: list[PreviewRow] = []
    errors: list[tuple[int, str]] = []
    for idx, raw in enumerate(sd.rows[:limit]):
        try:
            f = _normalize_fields(raw, m, desc_cols, posted_col, flip_sign)
        except (ValueError, KeyError) as e:
            errors.append((idx + 2, str(e)))
            continue
        facts = categorizer.TxnFacts(
            merchant=f.merchant,
            description_raw=f.description_raw,
            description_normalized=f.description_normalized,
            amount_cents=f.amount_cents,
            account_id=facts_account_id,
            default_cost_center_id=default_cc_id,
            location_city=f.location_city,
            location_state=f.location_state,
        )
        r = categorizer.categorize(facts, rules, learned, sentinels, geo)

        cat_name = cat_names.get(r.category_id, "?")
        if m.category:
            label = raw.get(m.category, "").strip()
            if label:
                cid = cats_by_slug.get(_slugify(label))
                cat_name = cat_names[cid] if cid is not None else f"{label} (new category)"

        cc_name = cc_names.get(r.cost_center_id, "?")
        if m.cost_center:
            label = raw.get(m.cost_center, "").strip()
            if label:
                matched = cc_resolver.resolve(label)
                cc_name = cc_names[matched] if matched is not None else f"{label} (no match)"

        rows.append(
            PreviewRow(
                transaction_date=f.transaction_date,
                posted_date=f.posted_date,
                amount_cents=f.amount_cents,
                description_raw=f.description_raw,
                merchant=f.merchant,
                location_city=f.location_city,
                location_state=f.location_state,
                notes=f.notes,
                reference=(raw.get(m.reference, "").strip() or None) if m.reference else None,
                category_name=cat_name,
                cost_center_name=cc_name,
            )
        )
    return HistoricalRowsPreview(rows=rows, row_errors=errors)


# ─── Import ─────────────────────────────────────────────────────────────────────


def _slugify(name: str) -> str:
    """Mirror of categories_api._slugify (kept local so the service doesn't
    import the API layer / FastAPI just for a string helper)."""
    slug = (
        name.strip()
        .lower()
        .replace(" ", "-")
        .replace("/", "-")
        .replace("'", "")
        .replace(",", "")
    )
    return slug or "historical-category"


def _resolve_account(s: Session, account_id: int | None) -> Account:
    if account_id is not None:
        acct = s.get(Account, account_id)
        if acct is None:
            raise ValueError(f"Account not found: {account_id}")
        return acct
    acct = s.query(Account).filter_by(bank=SYNTHETIC_HISTORICAL_BANK).first()
    if acct is None:
        acct = Account(
            kind="credit_card",
            display_name=SYNTHETIC_HISTORICAL_NAME,
            bank=SYNTHETIC_HISTORICAL_BANK,
            is_active=False,  # keep out of the operator's CSV-import card picker
            sort_order=9000,
            notes="Auto-created to hold consolidated historical Excel rows.",
        )
        s.add(acct)
        s.flush()
    return acct


@dataclass
class _ResolvedCat:
    category_id: int
    is_active: bool


class _CategoryResolver:
    """Resolve a raw historical category label to a Category id + flag, creating
    new labels as inactive proposals. Caches within one import so each distinct
    variant is queried/created once."""

    def __init__(self, s: Session) -> None:
        self._s = s
        self._cache: dict[str, _ResolvedCat] = {}
        self.created: list[str] = []

    def resolve(self, raw: str) -> tuple[int, str]:
        key = raw.strip().lower()
        rc = self._cache.get(key)
        if rc is None:
            slug = _slugify(raw)
            cat = self._s.query(Category).filter(Category.slug == slug).first()
            if cat is None:
                cat = Category(
                    name=raw.strip()[:80],
                    slug=slug,
                    is_active=False,
                    proposed_by=PROPOSED_BY,
                    sort_order=900,
                )
                self._s.add(cat)
                self._s.flush()  # need the id for the FK
                self.created.append(cat.name)
            rc = _ResolvedCat(cat.id, cat.is_active)
            self._cache[key] = rc
        # Green only when the label already maps to a live category; a fresh
        # proposal is yellow ("worth a glance / pending approval").
        return rc.category_id, ("green" if rc.is_active else "yellow")


class _CostCenterResolver:
    """Resolve a raw historical cost-center label (a person or a building) to an
    existing cost center by name or slug, case-insensitively. **Match-only** — it
    never creates: cost centers are a controlled set defined in setup (people +
    buildings), so an unrecognized label is left to the cascade rather than
    silently minting a new entity. Unmatched labels are collected for reporting."""

    def __init__(self, s: Session) -> None:
        self._by_key: dict[str, int] = {}
        for cc in s.query(CostCenter).filter_by(is_active=True).all():
            if cc.is_sentinel:
                continue
            self._by_key[cc.name.strip().lower()] = cc.id
            self._by_key[cc.slug.strip().lower()] = cc.id
        self.unmatched: set[str] = set()

    def resolve(self, raw: str) -> int | None:
        cc_id = self._by_key.get(raw.strip().lower())
        if cc_id is None:
            self.unmatched.add(raw.strip())
        return cc_id


def _amount_to_cents(raw: str, flip_sign: bool) -> int:
    cents = parse_amount_cents(raw)
    return -cents if flip_sign else cents


def _validate_mapping(m: HistoricalMapping) -> None:
    if not m.transaction_date:
        raise ValueError("Mapping is missing required field: date")
    if not m.amount:
        raise ValueError("Mapping is missing required field: amount")
    if not [c for c in m.description if c]:
        raise ValueError("Mapping is missing required field: description")


def run_historical_import(
    s: Session, filename: str, content_b64: str, plans: list[SheetPlan]
) -> HistoricalImportResult:
    """Import the planned sheets. Each sheet is treated independently (its own
    mapping, account, sign convention, and `source_files` row), mirroring §8.3's
    "year-to-year variation is expected; map per sheet"."""
    data = decode_workbook(content_b64)
    file_sha = hashlib.sha256(data).hexdigest()
    sheets = {sd.name: sd for sd in read_sheets(data, include_rows=True)}

    rules = categorizer.load_rules(s)
    learned_map = categorizer.load_learned_map(s)
    geo_rules = categorizer.load_geography_rules(s)
    sentinels = categorizer.load_sentinels(s)
    resolver = _CategoryResolver(s)
    cc_resolver = _CostCenterResolver(s)

    # account_id → set of dedupe keys already taken (DB + this run), so multiple
    # sheets targeting the same account dedupe against each other too.
    seen_by_account: dict[int, set[str]] = {}

    out = HistoricalImportResult()
    for plan in plans:
        if plan.action != "import":
            out.sheets.append(SheetImportResult(plan.sheet_name, "skipped", None))
            continue
        sd = sheets.get(plan.sheet_name)
        if sd is None:
            out.sheets.append(
                SheetImportResult(
                    plan.sheet_name, "imported", None, errors=1,
                    error_samples=[f"Sheet '{plan.sheet_name}' not found in the workbook."],
                )
            )
            out.errors += 1
            continue
        if plan.mapping is None:
            raise ValueError(f"Sheet '{plan.sheet_name}' is set to import but has no column mapping.")
        _validate_mapping(plan.mapping)

        acct = _resolve_account(s, plan.account_id)
        res = _import_sheet(s, sd, plan, acct, rules, learned_map, geo_rules, sentinels, resolver,
                            cc_resolver, seen_by_account, filename, file_sha)
        out.sheets.append(res)
        out.imported += res.imported
        out.skipped += res.skipped
        out.errors += res.errors

    out.created_categories = resolver.created
    return out


def _import_sheet(
    s: Session,
    sd,
    plan: SheetPlan,
    acct: Account,
    rules,
    learned_map,
    geo_rules,
    sentinels,
    resolver: _CategoryResolver,
    cc_resolver: _CostCenterResolver,
    seen_by_account: dict[int, set[str]],
    filename: str,
    file_sha: str,
) -> SheetImportResult:
    m = plan.mapping
    assert m is not None
    desc_cols = [c for c in m.description if c]
    posted_col = m.posted_date or m.transaction_date

    if acct.id not in seen_by_account:
        seen_by_account[acct.id] = {
            k for (k,) in s.query(Transaction.dedupe_key).filter(Transaction.account_id == acct.id).all()
        }
    seen = seen_by_account[acct.id]

    result = SheetImportResult(plan.sheet_name, "imported", acct.display_name)

    # Source file per imported sheet → shows up in import-history + coverage.
    # Hash is workbook-bytes + sheet name, so a sheet's identity is stable across
    # re-imports without colliding with the workbook's other sheets.
    source_file = SourceFile(
        account_id=acct.id,
        filename=f"{filename} — {plan.sheet_name}",
        sha256=hashlib.sha256(f"{plan.sheet_name}|{file_sha}".encode()).hexdigest(),
        row_count=0,
    )
    s.add(source_file)
    s.flush()

    occurrence: dict[tuple[date, int, str], int] = defaultdict(int)
    coverage: list[date] = []
    imported = 0

    for idx, raw in enumerate(sd.rows):
        try:
            txn, events = _build_txn(
                raw, m, desc_cols, posted_col, plan.flip_sign, acct, rules, learned_map,
                geo_rules, sentinels, resolver, cc_resolver,
            )
        except (ValueError, KeyError) as e:
            result.errors += 1
            if len(result.error_samples) < 10:
                result.error_samples.append(f"Row {idx + 2}: {e}")
            continue

        # Dedupe discriminator: the per-row reference if mapped+present, else the
        # occurrence index among identical rows within this sheet (treated as a
        # "file" per §2's dedupe rule).
        base = (txn.posted_date, txn.amount_cents, txn.description_normalized)
        ref = raw.get(m.reference, "").strip() if m.reference else ""
        discriminator = ref or f"#{occurrence[base]}"
        if not ref:
            occurrence[base] += 1
        key = compute_dedupe_key(
            acct.id, txn.posted_date, txn.amount_cents, txn.description_normalized, discriminator
        )
        if key in seen:
            result.skipped += 1
            continue

        txn.dedupe_key = key
        txn.source_file_id = source_file.id
        s.add(txn)
        if events:
            s.flush()  # need txn.id before the audit-event rows
            for kind, payload in events:
                s.add(
                    TransactionEvent(
                        transaction_id=txn.id, kind=kind, payload_json=json.dumps(payload)
                    )
                )
        seen.add(key)
        coverage.append(txn.posted_date)
        imported += 1

    result.imported = imported
    source_file.row_count = imported
    source_file.coverage_start = min(coverage) if coverage else None
    source_file.coverage_end = max(coverage) if coverage else None
    s.flush()
    return result


@dataclass
class _NormFields:
    transaction_date: date
    posted_date: date
    amount_cents: int
    description_raw: str
    description_normalized: str
    merchant: str | None
    location_city: str | None
    location_state: str | None
    notes: str | None


def _normalize_fields(
    raw: dict[str, str],
    m: HistoricalMapping,
    desc_cols: list[str],
    posted_col: str,
    flip_sign: bool,
) -> _NormFields:
    """Normalize one historical row to the internal fields — shared by the real
    import (`_build_txn`) and the live dry-run preview, so the two never drift."""
    tx_date = parse_date(raw[m.transaction_date])
    posted = parse_date(raw[posted_col])
    amount_cents = _amount_to_cents(raw[m.amount], flip_sign)

    parts = [raw.get(c, "").strip() for c in desc_cols]
    description_raw = " ".join(p for p in parts if p).strip()
    if not description_raw:
        raise ValueError("Row has an empty description")
    description_normalized = normalize_description(description_raw)

    if m.merchant and raw.get(m.merchant, "").strip():
        merchant = best_effort_merchant(raw[m.merchant])
    else:
        merchant = best_effort_merchant(parts[0] if parts and parts[0] else description_raw)

    location_source = raw.get(m.location, "").strip() if m.location else ""
    city, state = parse_location(location_source or description_raw, merchant)

    notes = None
    if m.notes:
        notes = raw.get(m.notes, "").strip() or None

    return _NormFields(
        transaction_date=tx_date,
        posted_date=posted,
        amount_cents=amount_cents,
        description_raw=description_raw,
        description_normalized=description_normalized,
        merchant=merchant,
        location_city=city,
        location_state=state,
        notes=notes,
    )


def _build_txn(
    raw: dict[str, str],
    m: HistoricalMapping,
    desc_cols: list[str],
    posted_col: str,
    flip_sign: bool,
    acct: Account,
    rules,
    learned_map,
    geo_rules,
    sentinels,
    resolver: _CategoryResolver,
    cc_resolver: _CostCenterResolver,
) -> tuple[Transaction, list[tuple[str, dict]]]:
    f = _normalize_fields(raw, m, desc_cols, posted_col, flip_sign)

    facts = categorizer.TxnFacts(
        merchant=f.merchant,
        description_raw=f.description_raw,
        description_normalized=f.description_normalized,
        amount_cents=f.amount_cents,
        account_id=acct.id,
        default_cost_center_id=acct.default_cost_center_id,
        location_city=f.location_city,
        location_state=f.location_state,
    )
    r = categorizer.categorize(facts, rules, learned_map, sentinels, geo_rules)

    # Category axis: overlay the historical label when the sheet maps one and the
    # cell is non-empty; otherwise keep whatever the cascade resolved.
    cat_id = r.category_id
    cat_flag = r.category_flag
    cat_source = r.categorizer_source
    cat_ref = r.categorizer_ref_id
    cat_conf = r.categorizer_confidence
    cat_expl = r.categorizer_explanation
    if m.category:
        raw_cat = raw.get(m.category, "").strip()
        if raw_cat:
            cat_id, cat_flag = resolver.resolve(raw_cat)
            cat_source = CATEGORIZER_SOURCE
            cat_ref = None
            cat_conf = 1.0 if cat_flag == "green" else 0.7
            cat_expl = f"From historical data category '{raw_cat}'."

    # Entity axis: overlay the historical cost-center/person label when the sheet
    # maps one and it matches a known cost center; otherwise keep the cascade
    # result. Match-only — an unknown label is left to the cascade, never created.
    cc_id = r.cost_center_id
    ent_flag = r.entity_flag
    ent_source = r.entity_source
    ent_ref = r.entity_ref_id
    ent_conf = r.entity_confidence
    ent_expl = r.entity_explanation
    if m.cost_center:
        raw_cc = raw.get(m.cost_center, "").strip()
        if raw_cc:
            matched = cc_resolver.resolve(raw_cc)
            if matched is not None:
                cc_id = matched
                ent_flag = "green"
                ent_source = CATEGORIZER_SOURCE
                ent_ref = None
                ent_conf = 1.0
                ent_expl = f"From historical data cost center '{raw_cc}'."

    txn = Transaction(
        account_id=acct.id,
        posted_date=f.posted_date,
        transaction_date=f.transaction_date,
        amount_cents=f.amount_cents,
        currency="USD",
        description_raw=f.description_raw,
        description_normalized=f.description_normalized,
        merchant=f.merchant,
        location_city=f.location_city,
        location_state=f.location_state,
        notes=f.notes,
        category_id=cat_id,
        cost_center_id=cc_id,
        category_flag=cat_flag,
        entity_flag=ent_flag,
        categorizer_source=cat_source,
        categorizer_ref_id=cat_ref,
        categorizer_confidence=cat_conf,
        categorizer_explanation=cat_expl,
        entity_source=ent_source,
        entity_ref_id=ent_ref,
        entity_confidence=ent_conf,
        entity_explanation=ent_expl,
        source=SOURCE,
    )
    return txn, r.events


# ─── Part 2: canonical category derivation / variant review (§8.1 step 4) ───────
#
# The foundation import created one inactive proposal per distinct raw category
# label (proposed_by='historical_seed'). This step groups spelling variants,
# suggests merging each into an existing canonical category (or promoting it),
# and applies the trainer's approved decisions: activate / merge / skip.

_MERGE_THRESHOLD = 0.82


def _norm_cat(name: str) -> str:
    """Normalize a category label for fuzzy matching: lowercase, drop non-alnum,
    and singularize a trailing plural so 'Groceries'/'Grocery'/'Groc' converge."""
    s = re.sub(r"[^a-z0-9]+", "", name.strip().lower())
    if s.endswith("ies") and len(s) > 4:
        s = s[:-3] + "y"
    elif s.endswith("es") and len(s) > 4:
        s = s[:-2]
    elif s.endswith("s") and len(s) > 3:
        s = s[:-1]
    return s


def _similarity(a: str, b: str) -> float:
    """0..1 similarity of two category labels. Exact-normalized = 1.0; a prefix
    relationship (e.g. 'Groc' ⊂ 'Grocery') scores high; else a character ratio."""
    na, nb = _norm_cat(a), _norm_cat(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if min(len(na), len(nb)) >= 3 and (na.startswith(nb) or nb.startswith(na)):
        return 0.92
    return difflib.SequenceMatcher(None, na, nb).ratio()


@dataclass
class CategoryProposal:
    id: int
    name: str
    txn_count: int
    suggested_action: str  # 'merge' | 'activate'
    suggested_target_id: int | None
    suggested_target_name: str | None


@dataclass
class ReviewTarget:
    id: int
    name: str
    is_active: bool


@dataclass
class CategoryReview:
    proposals: list[CategoryProposal] = field(default_factory=list)
    targets: list[ReviewTarget] = field(default_factory=list)  # valid merge targets


def build_category_review(s: Session) -> CategoryReview:
    """Group the historical category proposals and suggest a disposition for each.

    Suggestion order: (1) merge into the best-matching existing *active* category
    if similar enough; (2) else merge into a bigger sibling proposal (so variants
    cluster onto one canonical, which the apply step activates); (3) else activate
    this label as a new canonical category.
    """
    proposals = (
        s.query(Category)
        .filter(Category.is_active.is_(False), Category.proposed_by == PROPOSED_BY)
        .order_by(Category.name)
        .all()
    )
    active = (
        s.query(Category)
        .filter(Category.is_active.is_(True), Category.is_sentinel.is_(False))
        .order_by(Category.name)
        .all()
    )
    counts = dict(
        s.query(Transaction.category_id, func.count(Transaction.id))
        .group_by(Transaction.category_id)
        .all()
    )
    cnt = lambda c: counts.get(c.id, 0)  # noqa: E731

    out: list[CategoryProposal] = []
    for p in proposals:
        best_active, best_active_score = None, 0.0
        for c in active:
            sc = _similarity(p.name, c.name)
            if sc > best_active_score:
                best_active_score, best_active = sc, c

        if best_active is not None and best_active_score >= _MERGE_THRESHOLD:
            out.append(CategoryProposal(p.id, p.name, cnt(p), "merge", best_active.id, best_active.name))
            continue

        best_sib, best_sib_score = None, 0.0
        for q in proposals:
            if q.id == p.id:
                continue
            sc = _similarity(p.name, q.name)
            if sc > best_sib_score:
                best_sib_score, best_sib = sc, q
        # Merge into a sibling only if it's the "bigger" one (more txns, id tiebreak),
        # so within a cluster exactly one proposal stays the activate-able canonical.
        if (
            best_sib is not None
            and best_sib_score >= _MERGE_THRESHOLD
            and (cnt(best_sib), best_sib.id) > (cnt(p), p.id)
        ):
            out.append(CategoryProposal(p.id, p.name, cnt(p), "merge", best_sib.id, best_sib.name))
        else:
            out.append(CategoryProposal(p.id, p.name, cnt(p), "activate", None, None))

    targets = [ReviewTarget(c.id, c.name, True) for c in active]
    targets += [ReviewTarget(p.id, p.name, False) for p in proposals]
    return CategoryReview(proposals=out, targets=targets)


@dataclass
class MergeDecision:
    proposal_id: int
    action: str  # 'activate' | 'merge' | 'skip'
    target_id: int | None = None


@dataclass
class ReviewApplyResult:
    activated: int = 0
    merged: int = 0
    skipped: int = 0
    reassigned_transactions: int = 0


def _activate(cat: Category, next_sort_order: int) -> None:
    cat.is_active = True
    cat.proposed_by = None  # now a canonical category, not a proposal
    cat.sort_order = next_sort_order


def apply_category_review(s: Session, decisions: list[MergeDecision]) -> ReviewApplyResult:
    """Apply the trainer's review decisions in two passes (activations, then
    merges) so a merge can target a just-activated proposal. A merge into a still-
    inactive target auto-activates it (it's clearly the chosen canonical)."""
    ids = [d.proposal_id for d in decisions]
    if len(set(ids)) != len(ids):
        raise ValueError("Each proposal may appear at most once in a review batch.")

    by_id = {c.id: c for c in s.query(Category).filter(Category.id.in_(ids)).all()}
    for d in decisions:
        p = by_id.get(d.proposal_id)
        if p is None:
            raise ValueError(f"Category not found: {d.proposal_id}")
        if p.is_active or p.proposed_by != PROPOSED_BY:
            raise ValueError(f"'{p.name}' is not a historical category proposal.")
        if d.action not in ("activate", "merge", "skip"):
            raise ValueError(f"Unknown action: {d.action}")

    result = ReviewApplyResult()
    max_so = (
        s.query(func.coalesce(func.max(Category.sort_order), 0))
        .filter(Category.is_sentinel.is_(False))
        .scalar()
    ) or 0

    # Pass 1 — activations.
    for d in decisions:
        if d.action == "activate":
            max_so += 10
            _activate(by_id[d.proposal_id], max_so)
            result.activated += 1
    s.flush()

    # Pass 2 — merges.
    for d in decisions:
        if d.action != "merge":
            continue
        p = by_id[d.proposal_id]
        if d.target_id is None:
            raise ValueError(f"Merge of '{p.name}' needs a target category.")
        target = s.get(Category, d.target_id)
        if target is None:
            raise ValueError(f"Merge target not found: {d.target_id}")
        if target.id == p.id:
            raise ValueError(f"Cannot merge '{p.name}' into itself.")
        if target.is_sentinel:
            raise ValueError("Cannot merge into a sentinel category.")
        if not target.is_active:
            max_so += 10
            _activate(target, max_so)

        # Re-point everything that references the proposal, then delete it.
        result.reassigned_transactions += (
            s.query(Transaction)
            .filter_by(category_id=p.id)
            .update({"category_id": target.id}, synchronize_session=False)
        )
        s.query(LearnedVendorMap).filter_by(category_id=p.id).update(
            {"category_id": target.id}, synchronize_session=False
        )
        s.query(CategorizationObject).filter_by(category_id=p.id).update(
            {"category_id": target.id}, synchronize_session=False
        )
        s.query(GeographyRule).filter_by(match_category_id=p.id).update(
            {"match_category_id": target.id}, synchronize_session=False
        )
        s.delete(p)
        result.merged += 1
    s.flush()

    result.skipped = sum(1 for d in decisions if d.action == "skip")
    return result


# ─── Part 3: seed-rule generation (§8.1 step 5) ────────────────────────────────
#
# Mine the imported historical rows for strong (merchant → category) signals and
# propose them as learned-vendor-map entries, so the operator's very first live
# statements categorize from history instead of from scratch.

_RULE_SEED_CAP = 50  # "review the top-50 proposals" (§8.1 step 5)


@dataclass
class RuleSeed:
    merchant: str  # merchant_normalized (the learned-map key)
    sample_merchant: str  # a representative original-cased merchant, for display
    category_id: int
    category_name: str
    count: int  # occurrences of this (merchant, category) pair in history
    confidence: float  # learned_confidence(count) — what the cascade would assign
    distinct_categories: int  # >1 ⇒ this merchant was historically ambiguous


def _historical_pair_counts(s: Session) -> tuple[dict[tuple[str, int], int], dict[str, str]]:
    """One pass over the historical rows → {(merchant_key, category_id): count}
    plus {merchant_key: a sample original merchant string for display}."""
    counts: dict[tuple[str, int], int] = defaultdict(int)
    display: dict[str, str] = {}
    for merchant, cat_id in (
        s.query(Transaction.merchant, Transaction.category_id)
        .filter(Transaction.source == SOURCE)
        .all()
    ):
        mkey = categorizer.merchant_key(merchant)
        if not mkey:
            continue
        counts[(mkey, cat_id)] += 1
        display.setdefault(mkey, merchant or mkey)
    return counts, display


def build_rule_seeds(s: Session, min_count: int = 3) -> list[RuleSeed]:
    """Propose learned-vendor-map seeds from history.

    For each merchant, take its **dominant** category (the learned map holds one
    category per merchant). Propose it when that pair occurs ≥ `min_count` times,
    the category is a live non-sentinel one, and the merchant isn't already in the
    map. Returns the top `_RULE_SEED_CAP` by count.
    """
    counts, display = _historical_pair_counts(s)
    cats = {c.id: c for c in s.query(Category).all()}
    existing = {m for (m,) in s.query(LearnedVendorMap.merchant_normalized).all()}

    by_merchant: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for (mkey, cat_id), n in counts.items():
        by_merchant[mkey].append((cat_id, n))

    seeds: list[RuleSeed] = []
    for mkey, pairs in by_merchant.items():
        if mkey in existing:
            continue
        pairs.sort(key=lambda x: (-x[1], x[0]))  # dominant category first
        cat_id, n = pairs[0]
        cat = cats.get(cat_id)
        if cat is None or cat.is_sentinel or not cat.is_active:
            continue
        if n < min_count:
            continue
        seeds.append(
            RuleSeed(
                merchant=mkey,
                sample_merchant=display.get(mkey, mkey),
                category_id=cat_id,
                category_name=cat.name,
                count=n,
                confidence=categorizer.learned_confidence(n),
                distinct_categories=len(pairs),
            )
        )
    seeds.sort(key=lambda s: (-s.count, s.merchant))
    return seeds[:_RULE_SEED_CAP]


@dataclass
class RuleSeedSelection:
    merchant: str  # merchant_normalized
    category_id: int


@dataclass
class RuleSeedApplyResult:
    created: int = 0
    skipped: int = 0


def apply_rule_seeds(s: Session, selections: list[RuleSeedSelection]) -> RuleSeedApplyResult:
    """Write the approved seeds into the learned vendor map (one category per
    merchant). Each entry's `occurrence_count` is the real historical count, so
    the cascade's confidence (yellow→green at 3) reflects the evidence. A merchant
    already in the map is skipped — never overwrite existing learning."""
    counts, _ = _historical_pair_counts(s)
    existing = {m for (m,) in s.query(LearnedVendorMap.merchant_normalized).all()}
    result = RuleSeedApplyResult()
    for sel in selections:
        mkey = (sel.merchant or "").strip().lower()
        n = counts.get((mkey, sel.category_id), 0)
        cat = s.get(Category, sel.category_id)
        if not mkey or n == 0 or mkey in existing or cat is None or cat.is_sentinel:
            result.skipped += 1
            continue
        s.add(
            LearnedVendorMap(merchant_normalized=mkey, category_id=sel.category_id, occurrence_count=n)
        )
        s.flush()
        existing.add(mkey)  # guard against duplicate selections within one batch
        result.created += 1
    return result
