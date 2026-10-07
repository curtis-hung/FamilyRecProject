"""Fix an account's column mapping after import (decision 2026-10-06).

Every import keeps its file (as CSV text) and the mapping it was read with on
``source_files`` (migration 0018). A re-map re-reads those stored files under a
corrected mapping and updates the account's existing rows **in place**:

1. **Find each row's file line.** The old mapping is re-applied to the stored
   file to rebuild the dedupe keys import gave each line; a transaction's
   ``dedupe_key`` then says which line it came from. (Force-imported duplicates
   carry the line in their salted key.)
2. **Re-read the line under the new mapping** and overwrite the row's dates,
   amount, description, merchant and location. Notes from the file are replaced
   only if the operator hasn't edited them since.
3. **Re-tag only when the facts the tagging depends on changed**, and only the
   axes the operator didn't set by hand (same rule as "Re-run rules"). A
   sign-only fix therefore keeps every card row's tags, AI ones included.
4. **Lines that couldn't be read before but can now** are imported as new rows
   (unless they duplicate a row already on the account).

It is all-or-nothing: if any existing row can't be read under the new mapping,
or would collide with another transaction, nothing is changed and the problems
are listed. Split deposits are left as they are (the split owns them now).

The same function powers the "Review changes" step (``dry_run=True``): it runs
the identical plan and counts, but writes nothing, so the review shows exactly
what Apply will do.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from app.ingest.adapters import get_adapter
from app.ingest.adapters.base import FieldMapping
from app.ingest.normalize import header_signature
from app.ingest.service import (
    NormalizedRow,
    build_card_classifier,
    forced_key,
    insert_row,
    normalize_rows,
    parse_csv,
    save_account_mapping,
    sign_check,
    validate_mapping,
)
from app.models import Account, CsvColumnMapping, SourceFile, Transaction, TransactionEvent

_FORCED = ":forced:"
_SPLIT = ":split:"
_MAX_SAMPLES = 25


# ─── Listing what can be re-mapped ─────────────────────────────────────────────


@dataclass
class RemapLayout:
    """One header layout on the account and the stored files that use it."""

    signature: str
    headers: list[str]
    mapping: FieldMapping  # what the account currently reads this layout with
    files: list[SourceFile]
    sample_content: str  # newest file's text — drives the form's live preview


def account_layouts(s: Session, account: Account) -> tuple[list[RemapLayout], list[SourceFile]]:
    """The account's re-mappable layouts, plus imports made before files were
    kept (those need a delete + re-import once to become fixable)."""
    files = (
        s.query(SourceFile)
        .filter_by(account_id=account.id)
        .order_by(SourceFile.uploaded_at.desc(), SourceFile.id.desc())
        .all()
    )
    legacy = [f for f in files if f.content_text is None or f.mapping_json is None]
    groups: dict[str, list[SourceFile]] = defaultdict(list)
    headers_by_sig: dict[str, list[str]] = {}
    for f in files:
        if f in legacy:
            continue
        headers, _ = parse_csv(f.content_text or "")
        sig = header_signature(headers)
        groups[sig].append(f)
        headers_by_sig.setdefault(sig, headers)

    layouts = []
    for sig, group in groups.items():
        saved = (
            s.query(CsvColumnMapping).filter_by(account_id=account.id, mapping_signature=sig).first()
        )
        newest = group[0]  # files are newest first
        mapping = json.loads(saved.mapping_json if saved else newest.mapping_json or "{}")
        layouts.append(
            RemapLayout(
                signature=sig,
                headers=headers_by_sig[sig],
                mapping=mapping,
                files=group,
                sample_content=newest.content_text or "",
            )
        )
    return layouts, legacy


# ─── The re-map ────────────────────────────────────────────────────────────────


@dataclass
class RemapSample:
    """One changed row, before and after, for the review screen."""

    filename: str
    line: int
    before_date: date
    before_amount_cents: int
    before_description: str
    after_date: date
    after_amount_cents: int
    after_description: str


@dataclass
class RemapResult:
    files: int = 0
    rows_matched: int = 0  # existing rows found in the stored files
    unreadable: int = 0  # existing rows the new mapping can't read (blocks the re-map)
    updated: int = 0  # rows whose date / amount / description changed
    sign_flips: int = 0  # rows that switched money in ↔ money out
    retagged: int = 0  # rows whose category / cost center changed as a result
    kept_manual: int = 0  # updated rows with a hand-set tag that was kept
    added: int = 0  # file lines that couldn't be read before and now import
    skipped_duplicates: int = 0  # newly readable lines that duplicate an existing row
    left_as_is: int = 0  # split deposits, or rows the old mapping can't place
    problems: list[str] = field(default_factory=list)  # non-empty → nothing applied
    samples: list[RemapSample] = field(default_factory=list)
    sign_warning: str | None = None


def _line_index(key: str, file_id: int, old_key_to_idx: dict[str, int]) -> int | None:
    """Which line of the stored file a transaction came from, from its key."""
    if _FORCED in key:
        base, _, rest = key.partition(_FORCED)
        sf_id, _, idx = rest.partition(":")
        if sf_id == str(file_id) and idx.isdigit():
            return int(idx)
        return old_key_to_idx.get(base)
    return old_key_to_idx.get(key.split(_SPLIT)[0])


def _tag_facts(account: Account, merchant, desc_norm, city, state, amount_cents: int) -> tuple:
    """What tagging looks at. The card cascade matches amount by magnitude; the
    central account's deposit attribution also depends on the sign."""
    amount = amount_cents if account.kind == "central" else abs(amount_cents)
    return (merchant, desc_norm, city, state, amount)


def remap_account(
    s: Session, account: Account, signature: str, mapping: FieldMapping, *, dry_run: bool = False
) -> RemapResult:
    """Re-read every stored file of one layout under `mapping` and update the
    account's rows in place. Raises ValueError if the mapping itself is invalid.
    Writes nothing when `problems` is non-empty, or with `dry_run` (the "Review
    changes" step), which reports exactly what applying would do.

    The dry run computes instead of write-then-rollback on purpose: it never
    touches the database, so it can't leave anything behind (when this was
    written the connection autocommitted and a rollback undid nothing; real
    transactions arrived later the same week — decision 2026-10-07)."""
    adapter = get_adapter(account.bank)
    files = [
        f
        for f in s.query(SourceFile).filter_by(account_id=account.id).order_by(SourceFile.id).all()
        if f.content_text is not None
        and f.mapping_json is not None
        and header_signature(parse_csv(f.content_text)[0]) == signature
    ]
    if not files:
        raise ValueError("No stored files for this layout. Re-import the statement first.")
    validate_mapping(mapping, parse_csv(files[0].content_text or "")[0], adapter.default_amount_style)

    result = RemapResult(files=len(files))
    txns_by_file: dict[int, list[Transaction]] = defaultdict(list)
    for t in s.query(Transaction).filter(Transaction.source_file_id.in_([f.id for f in files])):
        txns_by_file[t.source_file_id].append(t)

    # Plan first, change nothing until we know the whole re-map is clean.
    # updates: (file, line idx, txn, row under the old mapping, row under the new, new key)
    updates: list[tuple[SourceFile, int, Transaction, NormalizedRow, NormalizedRow, str]] = []
    candidates: list[tuple[SourceFile, NormalizedRow]] = []
    new_rows_by_file: dict[int, list[NormalizedRow]] = {}
    # Existing rows the new mapping can't read, grouped by (file, reason) → lines.
    unreadable: dict[tuple[str, str], list[int]] = defaultdict(list)
    for f in files:
        _, rows = parse_csv(f.content_text or "")
        old_ok, _ = normalize_rows(adapter, json.loads(f.mapping_json or "{}"), account.id, rows)
        old_by_idx = dict(old_ok)
        old_key_to_idx = {nr.dedupe_key: idx for idx, nr in old_ok}
        new_ok, new_errors = normalize_rows(adapter, mapping, account.id, rows)
        new_by_idx = dict(new_ok)
        new_err_by_idx = {e.line - 2: e for e in new_errors}
        new_rows_by_file[f.id] = [nr for _, nr in new_ok]

        taken: set[int] = set()  # lines that already have a transaction
        for t in txns_by_file[f.id]:
            idx = _line_index(t.dedupe_key, f.id, old_key_to_idx)
            if idx is not None:
                taken.add(idx)
            if idx is None or t.deposit_split_id is not None or idx not in old_by_idx:
                result.left_as_is += 1
                continue
            if idx in new_err_by_idx:
                unreadable[(f.filename, new_err_by_idx[idx].reason)].append(idx + 2)
                continue
            nr = new_by_idx[idx]
            key = forced_key(nr.dedupe_key, f.id, idx) if _FORCED in t.dedupe_key else nr.dedupe_key
            updates.append((f, idx, t, old_by_idx[idx], nr, key))
        candidates.extend((f, nr) for idx, nr in new_ok if idx not in taken)
    result.unreadable = sum(len(lines) for lines in unreadable.values())
    result.rows_matched = len(updates) + result.unreadable
    one_column = (mapping.get("amount_style") or adapter.default_amount_style) != "debit_credit"
    for (filename, reason), lines in unreadable.items():
        shown = ", ".join(str(n) for n in lines[:12]) + (", …" if len(lines) > 12 else "")
        msg = f"{filename}: {len(lines)} row(s) — {reason} (line {shown})."
        if one_column and "column is empty" in reason:
            msg += (
                " These rows keep their amount in a different column (payments often sit in a"
                ' separate Credit column). If the file has separate Debit and Credit columns,'
                ' choose the "Two columns — Debit (money out) and Credit (money in)" amount style.'
            )
        result.problems.append(msg)

    # Duplicate check against every other row on the account, then among
    # ourselves. Updated rows claim their keys first; a newly readable line that
    # duplicates any of them is skipped, just as import would skip it.
    updating = {t.id for _, _, t, _, _, _ in updates}
    seen = {
        k
        for tid, k in s.query(Transaction.id, Transaction.dedupe_key).filter_by(
            account_id=account.id
        )
        if tid not in updating
    }
    for f, idx, _, _, nr, key in updates:
        if key in seen:
            result.problems.append(
                f"{f.filename} line {idx + 2} would duplicate another transaction "
                f"({nr.posted_date}, {nr.description_raw}, {nr.amount_cents / 100:.2f})."
            )
        seen.add(key)
    adds: list[tuple[SourceFile, NormalizedRow]] = []
    for f, nr in candidates:
        if nr.dedupe_key in seen:
            result.skipped_duplicates += 1
        else:
            seen.add(nr.dedupe_key)
            adds.append((f, nr))

    if result.problems:
        return result

    # ── Apply (or, with dry_run, only count) ──
    if account.kind == "central":
        from app.ingest.central import CENTRAL_ACCOUNT_SOURCE, build_central_classifier

        classify, source = build_central_classifier(s), CENTRAL_ACCOUNT_SOURCE
    else:
        classify, source = build_card_classifier(s, account), "csv_credit_card"
    from app.transactions_api import apply_result

    if not dry_run:
        # Keys can trade places between rows (A takes B's old key), so park every
        # key on a unique placeholder before writing the real ones.
        for _, _, t, _, _, _ in updates:
            t.dedupe_key = f"remap-pending:{t.id}"
        s.flush()

    for f, idx, t, old_nr, nr, key in updates:
        new_values = {
            "posted_date": nr.posted_date,
            "transaction_date": nr.transaction_date,
            "amount_cents": nr.amount_cents,
            "description_raw": nr.description_raw,
            "description_normalized": nr.description_normalized,
            "merchant": nr.merchant,
            "location_city": nr.location_city,
            "location_state": nr.location_state,
        }
        # Notes came from the file; keep the operator's version if they edited it.
        if t.notes == old_nr.notes:
            new_values["notes"] = nr.notes
        changes = {
            k: [str(getattr(t, k)), str(v)] for k, v in new_values.items() if getattr(t, k) != v
        }
        if not changes:
            if not dry_run:
                t.dedupe_key = key
            continue

        result.updated += 1
        if (t.amount_cents < 0) != (nr.amount_cents < 0) and t.amount_cents and nr.amount_cents:
            result.sign_flips += 1
        if "manual_user" in (t.categorizer_source, t.entity_source):
            result.kept_manual += 1
        if len(result.samples) < _MAX_SAMPLES:
            result.samples.append(
                RemapSample(
                    filename=f.filename,
                    line=idx + 2,
                    before_date=t.posted_date,
                    before_amount_cents=t.amount_cents,
                    before_description=t.description_raw,
                    after_date=nr.posted_date,
                    after_amount_cents=nr.amount_cents,
                    after_description=nr.description_raw,
                )
            )
        # Re-tag only if what tagging looks at changed (so a sign-only fix on a
        # card keeps every tag, AI-assigned ones included).
        facts_changed = _tag_facts(
            account, t.merchant, t.description_normalized, t.location_city, t.location_state,
            t.amount_cents,
        ) != _tag_facts(
            account, nr.merchant, nr.description_normalized, nr.location_city, nr.location_state,
            nr.amount_cents,
        )
        if dry_run:
            if facts_changed and apply_result(t, classify(nr), dry_run=True):
                result.retagged += 1
            continue

        for k, v in new_values.items():
            setattr(t, k, v)
        t.dedupe_key = key
        s.add(
            TransactionEvent(
                transaction_id=t.id,
                kind="remapped",
                payload_json=json.dumps({"file": f.filename, "line": idx + 2, "changes": changes}),
            )
        )
        if facts_changed and apply_result(t, classify(nr)):
            result.retagged += 1

    result.added = len(adds)
    all_amounts = [nr.amount_cents for f in files for nr in new_rows_by_file[f.id]]
    result.sign_warning = sign_check(account, all_amounts)
    if dry_run:
        return result

    for f, nr in adds:
        insert_row(s, account, nr, nr.dedupe_key, classify(nr), source=source, source_file_id=f.id)

    # The files now read with the new mapping, and so do future imports.
    for f in files:
        dates = [nr.posted_date for nr in new_rows_by_file[f.id]]
        f.mapping_json = json.dumps(mapping)
        f.coverage_start = min(dates) if dates else None
        f.coverage_end = max(dates) if dates else None
        f.row_count = len(dates)
    save_account_mapping(s, account.id, signature, mapping)
    s.flush()
    return result
