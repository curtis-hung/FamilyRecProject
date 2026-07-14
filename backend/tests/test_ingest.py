"""Ingest service tests: CSV parsing, sentinel tagging, and dedupe visibility.

Uses a plain in-memory SQLite engine (not SQLCipher) with the models' metadata,
which is enough to exercise the dedupe key's UNIQUE constraint and the
sentinel-tagging path without the encrypted-DB machinery.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest.service import parse_csv, run_ingest
from app.models import (
    Account,
    Base,
    Category,
    CostCenter,
    Transaction,
)

SAMPLE = """Posted Date,Reference Number,Payee,Address,Amount
04/12/2026,2455012345,WHOLE FOODS MKT,SAN FRANCISCO CA US,-82.34
04/13/2026,2455012346,PAYMENT - THANK YOU,,500.00
04/14/2026,2455012347,DELTA AIR LINES,ATLANTA GA US,-345.10
"""

MAPPING = {
    "transaction_date": "Posted Date",
    "posted_date": "Posted Date",
    "amount": "Amount",
    "description": ["Payee", "Address"],
}


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    # Minimal seed: the two sentinels the categorizer assigns, plus an account.
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(Account(kind="credit_card", display_name="BofA Test", bank="bofa"))
    s.commit()
    return s


def _account(s: Session) -> Account:
    return s.query(Account).first()


def test_parse_csv_handles_blank_and_ragged_rows():
    headers, rows = parse_csv("a,b,c\n1,2\n\n4,5,6,7\n")
    assert headers == ["a", "b", "c"]
    assert rows == [{"a": "1", "b": "2", "c": ""}, {"a": "4", "b": "5", "c": "6"}]


def test_parse_csv_handles_all_line_endings():
    """A bare-CR file (old-Mac / some bank exports) used to raise "new-line
    character seen in unquoted field"; every convention must parse the same."""
    expected = (["a", "b"], [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}])
    assert parse_csv("a,b\n1,2\n3,4\n") == expected  # LF
    assert parse_csv("a,b\r\n1,2\r\n3,4\r\n") == expected  # CRLF
    assert parse_csv("a,b\r1,2\r3,4\r") == expected  # bare CR (the reported bug)
    assert parse_csv("a,b\r\n1,2\r3,4\n") == expected  # mixed


def test_parse_csv_rejects_a_non_csv_binary_file():
    """An .xlsx (or other binary) dropped into the CSV import used to be parsed
    into a garbage "column"; now it's rejected with a clear message."""
    # What the browser's File.text() yields for an .xlsx (a zip container).
    xlsx_like = "PK\x03\x04\x14\x00\x06\x00" + "�" * 40 + "[Content_Types].xml" + "�" * 200
    with pytest.raises(ValueError, match="doesn't look like a CSV"):
        parse_csv(xlsx_like)
    # A NUL byte (e.g. a legacy .xls) is binary too.
    with pytest.raises(ValueError):
        parse_csv("Date,Amount\x00\x00\x00binary junk")
    # A normal CSV is unaffected (no false positive).
    assert parse_csv("Date,Amount\n2026-01-01,-5\n")[0] == ["Date", "Amount"]


def test_import_accepts_an_xlsx_via_content_b64(session: Session):
    """An .xlsx uploaded as base64 is converted to CSV server-side and flows
    through the whole import path (preview + import land normalized rows)."""
    import base64
    import io as _io

    import openpyxl

    from app.ingest_api import ImportBody, MappingIn, UploadBody, preview_import, run_import

    wb = openpyxl.Workbook()
    ws = wb.active
    for row in [
        ["Posted Date", "Payee", "Amount"],
        ["2026-04-12", "WHOLE FOODS", -82.34],
        ["2026-04-13", "SHELL", -40.00],
    ]:
        ws.append(row)
    bio = _io.BytesIO()
    wb.save(bio)
    b64 = base64.b64encode(bio.getvalue()).decode()

    prev = preview_import(1, UploadBody(filename="stmt.xlsx", content_b64=b64), session)
    assert prev.headers == ["Posted Date", "Payee", "Amount"]

    res = run_import(
        1,
        ImportBody(
            filename="stmt.xlsx",
            content_b64=b64,
            mapping=MappingIn(
                transaction_date="Posted Date", posted_date="Posted Date",
                amount="Amount", description=["Payee"],
            ),
        ),
        session,
    )
    assert res.imported == 2
    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    assert [t.amount_cents for t in txns] == [-8234, -4000]  # signs correct through the round-trip


def test_ingest_tags_sentinels_and_signs(session: Session):
    result = run_ingest(session, _account(session), "stmt.csv", SAMPLE, MAPPING)
    assert (result.imported, result.skipped, result.errors) == (3, 0, 0)

    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    assert [t.amount_cents for t in txns] == [-8234, 50000, -34510]
    for t in txns:
        # Uncategorized → red; Unassigned-Personal → yellow (to-do). Effective is
        # red overall until categorized.
        assert t.category_flag == "red" and t.entity_flag == "yellow"
        assert t.categorizer_source == "sentinel" and t.entity_source == "sentinel"
        assert t.source == "csv_credit_card"
    # Address preserved inside description_raw for the later location parser.
    assert "SAN FRANCISCO CA US" in txns[0].description_raw


def test_reimport_is_a_noop_and_lists_skipped(session: Session):
    run_ingest(session, _account(session), "stmt.csv", SAMPLE, MAPPING)
    again = run_ingest(session, _account(session), "stmt.csv", SAMPLE, MAPPING)
    assert (again.imported, again.skipped) == (0, 3)
    assert len(again.skipped_rows) == 3
    assert session.query(Transaction).count() == 3  # nothing new written


def test_force_import_writes_a_duplicate(session: Session):
    run_ingest(session, _account(session), "stmt.csv", SAMPLE, MAPPING)
    first = run_ingest(session, _account(session), "stmt.csv", SAMPLE, MAPPING)
    forced_key = first.skipped_rows[0].dedupe_key

    forced = run_ingest(
        session, _account(session), "stmt.csv", SAMPLE, MAPPING, force_keys=[forced_key]
    )
    assert forced.imported == 1
    assert forced.skipped == 2
    assert session.query(Transaction).count() == 4  # the forced duplicate landed


def test_in_file_identical_rows_import_as_distinct(session: Session):
    # Two identical lines in one file (no reference mapped) are two real charges
    # — e.g. two same-fare subway rides — so BOTH import...
    doubled = SAMPLE + "04/12/2026,2455012345,WHOLE FOODS MKT,SAN FRANCISCO CA US,-82.34\n"
    result = run_ingest(session, _account(session), "stmt.csv", doubled, MAPPING)
    assert result.imported == 4
    assert result.skipped == 0
    # ...but re-importing that same file is still a no-op.
    again = run_ingest(session, _account(session), "stmt.csv", doubled, MAPPING)
    assert (again.imported, again.skipped) == (0, 4)


def test_reference_number_disambiguates_duplicates(session: Session):
    # Same date / amount / merchant, but distinct bank reference numbers → two
    # genuinely distinct charges. With the reference mapped, both import and
    # re-importing dedupes on the reference.
    csv = (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "04/12/2026,REF-A,SUBWAY MTA,NEW YORK NY US,-2.90\n"
        "04/12/2026,REF-B,SUBWAY MTA,NEW YORK NY US,-2.90\n"
    )
    mapping = {**MAPPING, "reference": "Reference Number"}
    first = run_ingest(session, _account(session), "subway.csv", csv, mapping)
    assert (first.imported, first.skipped) == (2, 0)
    again = run_ingest(session, _account(session), "subway.csv", csv, mapping)
    assert (again.imported, again.skipped) == (0, 2)


def test_unparseable_rows_become_errors_not_silent_drops(session: Session):
    junk = SAMPLE + "Total,,,,not-a-number\n"
    result = run_ingest(session, _account(session), "stmt.csv", junk, MAPPING)
    assert result.imported == 3
    assert result.errors == 1
    assert result.error_rows[0].line  # has a 1-based line number


# ─── Notes column import + live preview (dry-run) ───────────────────────────────

NOTES_SAMPLE = (
    "Posted Date,Payee,Amount,Notes\n"
    "04/12/2026,WHOLE FOODS MKT,-82.34,gift for mom\n"
    "04/13/2026,SHELL OIL,-40.00,\n"
)
NOTES_MAPPING = {
    "transaction_date": "Posted Date",
    "posted_date": "Posted Date",
    "amount": "Amount",
    "description": ["Payee"],
    "notes": "Notes",
}


def test_ingest_maps_notes_column(session: Session):
    run_ingest(session, _account(session), "stmt.csv", NOTES_SAMPLE, NOTES_MAPPING)
    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    assert txns[0].notes == "gift for mom"
    assert txns[1].notes is None  # an empty cell becomes NULL, not ""


def test_base_adapter_suggests_notes_but_not_memo():
    from app.ingest.adapters.base import IngestAdapter

    m = IngestAdapter().suggest_mapping(["Date", "Payee", "Amount", "Notes"])
    assert m["notes"] == "Notes"
    # 'memo' stays a description column, never notes.
    m2 = IngestAdapter().suggest_mapping(["Date", "Memo", "Amount"])
    assert "notes" not in m2 and m2["description"] == ["Memo"]


def test_preview_normalized_rows_matches_import(session: Session):
    from app.ingest.service import preview_normalized_rows

    prev = preview_normalized_rows(session, _account(session), NOTES_SAMPLE, NOTES_MAPPING)
    assert prev.mapping_error is None
    assert [r.nr.amount_cents for r in prev.rows] == [-8234, -4000]  # signed, parsed
    assert prev.rows[0].nr.notes == "gift for mom"
    assert prev.rows[0].nr.posted_date.isoformat() == "2026-04-12"  # date parsed
    # No rules seeded → the cascade resolves to the sentinels; the preview shows them.
    assert prev.rows[0].category_name == "Uncategorized"
    assert prev.rows[0].cost_center_name == "Unassigned-Personal"
    assert session.query(Transaction).count() == 0  # dry run — no writes


def test_preview_shows_the_category_a_rule_would_assign(session: Session):
    from app.ingest.service import preview_normalized_rows
    from app.models import CategorizationObject

    session.add(Category(name="Groceries", slug="groceries", is_active=True, sort_order=10))
    session.flush()
    gid = session.query(Category).filter_by(slug="groceries").one().id
    session.add(
        CategorizationObject(
            kind="one_off_rule", name="WF", category_id=gid,
            vendor_mode="substring", vendor_pattern="WHOLE FOODS", is_active=True,
        )
    )
    session.commit()
    prev = preview_normalized_rows(session, _account(session), NOTES_SAMPLE, NOTES_MAPPING)
    assert prev.rows[0].category_name == "Groceries"  # WHOLE FOODS row → the rule's category


def test_preview_normalized_rows_reports_mapping_error(session: Session):
    from app.ingest.service import preview_normalized_rows

    bad = {"transaction_date": "Posted Date", "amount": "", "description": ["Payee"]}
    prev = preview_normalized_rows(session, _account(session), NOTES_SAMPLE, bad)
    assert prev.mapping_error is not None  # missing amount → friendly message, no raise
    assert prev.rows == []


def test_preview_normalized_rows_reports_row_error(session: Session):
    from app.ingest.service import preview_normalized_rows

    sample = "Posted Date,Payee,Amount\nnot-a-date,SHELL,-40.00\n"
    mapping = {
        "transaction_date": "Posted Date",
        "posted_date": "Posted Date",
        "amount": "Amount",
        "description": ["Payee"],
    }
    prev = preview_normalized_rows(session, _account(session), sample, mapping)
    assert prev.mapping_error is None
    assert len(prev.row_errors) == 1 and prev.row_errors[0].line == 2
