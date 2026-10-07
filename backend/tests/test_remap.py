"""Fix the mapping after import — re-map (decision 2026-10-06).

An import keeps its file + mapping; a re-map re-reads the stored files under a
corrected mapping and updates the same rows in place, keeping hand-set tags.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest.normalize import header_signature
from app.ingest.remap import account_layouts, remap_account
from app.ingest.service import parse_csv, run_ingest
from app.models import (
    Account,
    Base,
    Category,
    CostCenter,
    CsvColumnMapping,
    SourceFile,
    Transaction,
    TransactionEvent,
)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", sort_order=10))
    for name, slug, kind in [
        ("Unassigned-Personal", "unassigned-personal", "personal"),
        ("Unassigned-Business", "unassigned-business", "business"),
        ("Needs-Review", "needs-review", "personal"),
    ]:
        s.add(CostCenter(name=name, slug=slug, kind=kind, is_sentinel=True))
    s.add(Account(kind="credit_card", display_name="Card", bank="generic"))
    s.commit()
    return s


def _card(s: Session) -> Account:
    return s.query(Account).filter_by(kind="credit_card").one()


def _sig(csv: str) -> str:
    return header_signature(parse_csv(csv)[0])


def _amounts(s: Session) -> list[int]:
    return [t.amount_cents for t in s.query(Transaction).order_by(Transaction.id)]


# A card export that writes charges as POSITIVE (and the payment negative).
POSITIVE_OUT_CSV = """Date,Description,Amount
04/01/2026,STARBUCKS,5.25
04/02/2026,WHOLE FOODS,82.34
04/03/2026,SHELL OIL,40.00
04/04/2026,DELTA AIR LINES,345.10
04/05/2026,PAYMENT THANK YOU,-500.00
"""
ONE_COL = {"transaction_date": "Date", "description": ["Description"], "amount": "Amount"}
WRONG = {**ONE_COL, "amount_style": "signed"}
RIGHT = {**ONE_COL, "amount_style": "positive_out"}


def test_import_keeps_the_file_and_the_mapping(session: Session):
    run_ingest(session, _card(session), "s.csv", POSITIVE_OUT_CSV, WRONG)
    sf = session.query(SourceFile).one()
    assert sf.content_text == POSITIVE_OUT_CSV
    assert json.loads(sf.mapping_json or "") == WRONG


def test_fixing_the_amount_style_flips_signs_in_place(session: Session):
    card = _card(session)
    run_ingest(session, card, "s.csv", POSITIVE_OUT_CSV, WRONG, save_mapping=True)
    ids_before = [t.id for t in session.query(Transaction).order_by(Transaction.id)]
    assert _amounts(session) == [525, 8234, 4000, 34510, -50000]  # charges wrongly money in

    r = remap_account(session, card, _sig(POSITIVE_OUT_CSV), RIGHT)

    assert r.problems == []
    assert (r.rows_matched, r.updated, r.sign_flips, r.added) == (5, 5, 5, 0)
    assert _amounts(session) == [-525, -8234, -4000, -34510, 50000]
    # Same rows (ids), not deleted and re-created.
    assert [t.id for t in session.query(Transaction).order_by(Transaction.id)] == ids_before
    assert session.query(TransactionEvent).filter_by(kind="remapped").count() == 5
    # Future imports, and the file itself, now read with the corrected mapping.
    assert json.loads(session.query(CsvColumnMapping).one().mapping_json) == RIGHT
    assert json.loads(session.query(SourceFile).one().mapping_json or "") == RIGHT
    assert r.sign_warning is None


def test_hand_set_tags_and_notes_survive(session: Session):
    card = _card(session)
    run_ingest(session, card, "s.csv", POSITIVE_OUT_CSV, WRONG)
    groceries = session.query(Category).filter_by(slug="groceries").one()
    t = session.query(Transaction).filter_by(description_raw="WHOLE FOODS").one()
    t.category_id, t.category_flag, t.categorizer_source = groceries.id, "green", "manual_user"
    t.notes = "weekly shop"
    session.flush()

    r = remap_account(session, card, _sig(POSITIVE_OUT_CSV), RIGHT)

    session.refresh(t)
    assert (t.category_id, t.categorizer_source, t.notes) == (groceries.id, "manual_user", "weekly shop")
    assert t.amount_cents == -8234
    assert r.kept_manual == 1


def test_wrong_description_column_is_fixed_and_retagged(session: Session):
    csv = "Date,Description,Memo,Amount\n04/01/2026,STARBUCKS,card purchase,-5.25\n"
    card = _card(session)
    wrong = {"transaction_date": "Date", "description": ["Memo"], "amount": "Amount"}
    right = {**wrong, "description": ["Description"]}
    run_ingest(session, card, "s.csv", csv, wrong)

    r = remap_account(session, card, _sig(csv), right)

    t = session.query(Transaction).one()
    assert t.description_raw == "STARBUCKS"
    assert (r.updated, r.sign_flips) == (1, 0)


def test_lines_that_failed_before_import_after_the_fix(session: Session):
    # Mapping the date to the half-empty "Posted" column made line 3 unreadable.
    csv = "Date,Posted,Description,Amount\n04/01/2026,04/02/2026,A,-1.00\n04/03/2026,,B,-2.00\n"
    card = _card(session)
    wrong = {"transaction_date": "Posted", "description": ["Description"], "amount": "Amount"}
    first = run_ingest(session, card, "s.csv", csv, wrong)
    assert (first.imported, first.errors) == (1, 1)

    r = remap_account(session, card, _sig(csv), {**wrong, "transaction_date": "Date"})

    assert (r.updated, r.added) == (1, 1)
    assert sorted(t.description_raw for t in session.query(Transaction)) == ["A", "B"]


def test_a_mapping_that_breaks_a_row_changes_nothing(session: Session):
    card = _card(session)
    run_ingest(session, card, "s.csv", POSITIVE_OUT_CSV, WRONG)
    bad = {**WRONG, "amount": "Description"}  # text in the amount column

    r = remap_account(session, card, _sig(POSITIVE_OUT_CSV), bad)

    assert r.unreadable == 5 and len(r.problems) == 5  # each reason quotes its own cell
    assert _amounts(session) == [525, 8234, 4000, 34510, -50000]
    assert session.query(TransactionEvent).filter_by(kind="remapped").count() == 0


def test_debit_credit_file_read_as_one_column_is_blocked_with_a_hint(session: Session):
    # The trainer's real case: payments sit in Credit, so reading only Debit
    # leaves them without an amount. Grouped into one problem that says what to do.
    csv = (
        "Date,Description,Debit,Credit\n"
        "01/24/2025,CITY OF RICHLAND HILLS,2202.79,\n"
        "01/28/2025,CAPITAL ONE AUTOPAY PYMT,,11159.83\n"
        "02/28/2025,CAPITAL ONE AUTOPAY PYMT,,33091.79\n"
    )
    card = _card(session)
    two_cols = {"transaction_date": "Date", "description": ["Description"],
                "amount_style": "debit_credit", "debit": "Debit", "credit": "Credit"}
    run_ingest(session, card, "cap1.csv", csv, two_cols)
    one_col = {"transaction_date": "Date", "description": ["Description"],
               "amount_style": "positive_out", "amount": "Debit"}

    r = remap_account(session, card, _sig(csv), one_col, dry_run=True)

    assert (r.unreadable, r.rows_matched) == (2, 3)
    assert len(r.problems) == 1
    assert 'The "Debit" column is empty' in r.problems[0]
    assert "(line 3, 4)" in r.problems[0]
    assert "Two columns" in r.problems[0]


def test_force_imported_duplicate_is_followed_not_doubled(session: Session):
    card = _card(session)
    run_ingest(session, card, "a.csv", POSITIVE_OUT_CSV, WRONG)
    # Same file again: every row is a duplicate; force one in as a genuine repeat.
    again = run_ingest(session, card, "b.csv", POSITIVE_OUT_CSV, WRONG)
    key = again.skipped_rows[0].dedupe_key
    run_ingest(session, card, "b.csv", POSITIVE_OUT_CSV, WRONG, force_keys=[key])
    assert session.query(Transaction).count() == 6

    r = remap_account(session, card, _sig(POSITIVE_OUT_CSV), RIGHT)

    assert r.problems == []
    assert session.query(Transaction).count() == 6  # nothing doubled
    assert r.added == 0
    assert all(t.amount_cents == -525 for t in session.query(Transaction).filter_by(description_raw="STARBUCKS"))


def test_dry_run_writes_nothing_and_matches_apply(session: Session):
    # The review step must not write: the app's SQLCipher connection autocommits,
    # so it can't rely on a rollback to undo a trial run.
    card = _card(session)
    run_ingest(session, card, "s.csv", POSITIVE_OUT_CSV, WRONG, save_mapping=True)
    keys_before = sorted(t.dedupe_key for t in session.query(Transaction))

    preview = remap_account(session, card, _sig(POSITIVE_OUT_CSV), RIGHT, dry_run=True)

    assert not session.dirty and not session.new  # nothing pending to write
    assert _amounts(session) == [525, 8234, 4000, 34510, -50000]
    assert sorted(t.dedupe_key for t in session.query(Transaction)) == keys_before
    assert json.loads(session.query(CsvColumnMapping).one().mapping_json) == WRONG

    applied = remap_account(session, card, _sig(POSITIVE_OUT_CSV), RIGHT)
    assert (preview.updated, preview.sign_flips, preview.retagged, preview.added) == (
        applied.updated,
        applied.sign_flips,
        applied.retagged,
        applied.added,
    )
    assert len(preview.samples) == len(applied.samples) == 5


def test_older_imports_without_a_stored_file_are_listed_separately(session: Session):
    card = _card(session)
    run_ingest(session, card, "new.csv", POSITIVE_OUT_CSV, WRONG)
    session.add(SourceFile(account_id=card.id, filename="old.csv", sha256="x"))
    session.flush()

    layouts, legacy = account_layouts(session, card)

    assert [f.filename for f in legacy] == ["old.csv"]
    assert len(layouts) == 1 and [f.filename for f in layouts[0].files] == ["new.csv"]
    assert layouts[0].mapping == WRONG
