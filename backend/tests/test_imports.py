"""Import management tests (slice 1A.6): coverage merge/gaps + delete-cascade."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingest.service import run_ingest
from app.ingest_api import _gaps, _merge_spans, coverage, delete_import
from app.models import (
    Account,
    Base,
    Category,
    CostCenter,
    SourceFile,
    Transaction,
)

MAPPING = {
    "transaction_date": "Posted Date",
    "posted_date": "Posted Date",
    "amount": "Amount",
    "description": ["Payee", "Address"],
    "reference": "Reference Number",
}


def _csv(rows: list[tuple[str, str, str, str]]) -> str:
    head = "Posted Date,Reference Number,Payee,Address,Amount\n"
    return head + "".join(f"{d},{r},{p},NY US,{a}\n" for d, r, p, a in rows)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(Account(kind="credit_card", display_name="BofA", bank="bofa", last4="1234"))
    s.commit()
    return s


def _account(s):
    return s.query(Account).first()


# ─── Coverage helpers (pure) ────────────────────────────────────────────────────


def test_merge_spans_unions_overlapping_and_adjacent():
    spans = [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 15)),  # adjacent (Jan31 +1 = Feb1) → merge
        (date(2026, 2, 10), date(2026, 2, 28)),  # overlaps → merge
    ]
    assert _merge_spans(spans) == [(date(2026, 1, 1), date(2026, 2, 28))]


def test_gaps_between_merged_spans():
    merged = [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 3, 1), date(2026, 3, 31)),  # February is missing
    ]
    assert _gaps(merged) == [(date(2026, 2, 1), date(2026, 2, 28))]


def test_no_gap_when_contiguous():
    merged = [(date(2026, 1, 1), date(2026, 2, 28))]
    assert _gaps(merged) == []


# ─── Coverage endpoint ──────────────────────────────────────────────────────────


def test_coverage_endpoint_reports_span_and_gap(session: Session):
    acct = _account(session)
    # Two non-adjacent imports → one gap between them.
    run_ingest(session, acct, "jan.csv", _csv([("01/05/2026", "R1", "STORE A", "-10.00")]), MAPPING)
    run_ingest(session, acct, "mar.csv", _csv([("03/20/2026", "R2", "STORE B", "-20.00")]), MAPPING)
    cov = coverage(s=session)
    assert cov.min_date == date(2026, 1, 5) and cov.max_date == date(2026, 3, 20)
    a = cov.accounts[0]
    assert len(a.covered) == 2  # two separate single-day spans
    assert len(a.gaps) == 1
    assert a.gaps[0].start == date(2026, 1, 6) and a.gaps[0].end == date(2026, 3, 19)


# ─── Delete import (cascade + frees dedupe) ─────────────────────────────────────


def test_delete_import_removes_its_transactions_and_frees_dedupe(session: Session):
    acct = _account(session)
    csv = _csv([("01/05/2026", "R1", "STORE A", "-10.00"), ("01/06/2026", "R2", "STORE B", "-20.00")])
    res = run_ingest(session, acct, "stmt.csv", csv, MAPPING)
    assert res.imported == 2
    sf = session.query(SourceFile).first()

    out = delete_import(sf.id, session)
    assert out.deleted_transactions == 2
    assert session.query(Transaction).count() == 0
    assert session.query(SourceFile).count() == 0

    # Re-import the same file → dedupe slots freed, so the rows come back.
    again = run_ingest(session, acct, "stmt.csv", csv, MAPPING)
    assert again.imported == 2
