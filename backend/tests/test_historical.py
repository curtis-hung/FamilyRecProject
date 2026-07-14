"""Historical Excel import tests (slice 1B.1).

Builds real .xlsx workbooks in memory with openpyxl, base64-encodes them (the
transport the frontend uses), and exercises the reader + import service + the
API conversion layer against an in-memory SQLite DB (same harness as
test_ingest.py — no SQLCipher needed for the schema-level behavior).
"""

from __future__ import annotations

import base64
from io import BytesIO

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.historical_api import (
    HistoricalImportBody,
    MappingIn,
    MergeDecisionIn,
    ReviewApplyBody,
    RuleSeedApplyBody,
    RuleSeedSelectionIn,
    SheetPlanIn,
    apply_category_review_endpoint,
    apply_rule_seeds_endpoint,
    get_category_review,
    get_rule_seeds,
    import_historical,
)
from app.ingest.excel import read_sheets
from app.ingest.historical import (
    SYNTHETIC_HISTORICAL_BANK,
    HistoricalMapping,
    MergeDecision,
    RuleSeedSelection,
    SheetPlan,
    apply_category_review,
    apply_rule_seeds,
    build_category_review,
    build_historical_preview,
    build_rule_seeds,
    run_historical_import,
    suggest_historical_mapping,
)
from app.models import (
    Account,
    Base,
    Category,
    CostCenter,
    LearnedVendorMap,
    SourceFile,
    Transaction,
)


def _wb_b64(sheets: dict[str, list[list]]) -> str:
    """Build an .xlsx from {sheet_name: [row, ...]} and return base64 text."""
    wb = openpyxl.Workbook()
    default = wb.active
    for i, (name, rows) in enumerate(sheets.items()):
        ws = default if i == 0 else wb.create_sheet(name)
        ws.title = name
        for row in rows:
            ws.append(row)
    bio = BytesIO()
    wb.save(bio)
    return base64.b64encode(bio.getvalue()).decode()


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", is_active=True, sort_order=10))
    s.add(
        CostCenter(
            name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True
        )
    )
    s.commit()
    return s


# ─── Reader ──────────────────────────────────────────────────────────────────


def test_reader_returns_headers_rows_and_coerces_types():
    from datetime import date

    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Ref"],
                [date(2024, 3, 1), "WHOLE FOODS", -82.34, 1001],
                ["2024-03-02", "PAYMENT", 500.0, 1002],
            ]
        }
    )
    sheets = read_sheets(base64.b64decode(b64), include_rows=True)
    assert len(sheets) == 1
    sd = sheets[0]
    assert sd.name == "2024"
    assert sd.headers == ["Date", "Description", "Amount", "Ref"]
    assert sd.row_count == 2
    # Date → ISO; integer-valued floats lose the ".0"; real decimals kept.
    assert sd.rows[0] == {"Date": "2024-03-01", "Description": "WHOLE FOODS", "Amount": "-82.34", "Ref": "1001"}
    assert sd.rows[1]["Amount"] == "500"
    assert sd.rows[1]["Ref"] == "1002"


def test_reader_dedupes_blank_and_duplicate_headers():
    b64 = _wb_b64({"S": [["Amount", None, "Amount"], [1, 2, 3]]})
    sd = read_sheets(base64.b64decode(b64), include_rows=True)[0]
    assert sd.headers == ["Amount", "Column 2", "Amount (2)"]
    assert sd.rows[0] == {"Amount": "1", "Column 2": "2", "Amount (2)": "3"}


def test_suggest_mapping_picks_obvious_columns():
    m = suggest_historical_mapping(["Trans Date", "Payee", "Category", "Amount", "City"])
    assert m["transaction_date"] == "Trans Date"
    assert m["amount"] == "Amount"
    assert m["description"] == ["Payee"]
    assert m["category"] == "Category"
    assert m["location"] == "City"


# ─── Import ──────────────────────────────────────────────────────────────────

MAP = HistoricalMapping(
    transaction_date="Date", amount="Amount", description=["Description"], category="Category"
)


def _import(session, b64, *, sheet="2024", account_id=None, flip_sign=False, mapping=MAP, action="import"):
    return run_historical_import(
        session,
        "history.xlsx",
        b64,
        [SheetPlan(sheet_name=sheet, action=action, account_id=account_id, flip_sign=flip_sign, mapping=mapping)],
    )


def test_import_creates_excel_historical_txns_and_overlays_category(session):
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Category"],
                ["2024-03-01", "WHOLE FOODS MKT", -82.34, "Groceries"],  # existing active → green
                ["2024-03-02", "CORNER DELI", -12.00, "Groc"],  # new → inactive proposal, yellow
            ]
        }
    )
    res = _import(session, b64)
    assert (res.imported, res.skipped, res.errors) == (2, 0, 0)
    assert res.created_categories == ["Groc"]

    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    assert all(t.source == "excel_historical" for t in txns)
    assert all(t.categorizer_source == "historical_seed" for t in txns)
    assert [t.amount_cents for t in txns] == [-8234, -1200]

    groceries = session.query(Category).filter_by(slug="groceries").one()
    assert txns[0].category_id == groceries.id and txns[0].category_flag == "green"

    groc = session.query(Category).filter_by(slug="groc").one()
    assert groc.is_active is False and groc.proposed_by == "historical_seed"
    assert txns[1].category_id == groc.id and txns[1].category_flag == "yellow"

    # No card/rule → entity falls to the personal sentinel (yellow to-do).
    assert all(t.entity_source == "sentinel" for t in txns)


def test_consolidated_import_autocreates_inactive_synthetic_account(session):
    b64 = _wb_b64({"2024": [["Date", "Description", "Amount", "Category"], ["2024-01-01", "X", -5.0, "Misc"]]})
    _import(session, b64)
    acct = session.query(Account).filter_by(bank=SYNTHETIC_HISTORICAL_BANK).one()
    assert acct.is_active is False
    sf = session.query(SourceFile).one()
    assert sf.account_id == acct.id and sf.filename == "history.xlsx — 2024"
    assert sf.row_count == 1


def test_flip_sign_inverts_amounts(session):
    b64 = _wb_b64({"2024": [["Date", "Description", "Amount", "Category"], ["2024-03-01", "STORE", 82.34, "Shopping"]]})
    res = _import(session, b64, flip_sign=True)
    assert res.imported == 1
    assert session.query(Transaction).one().amount_cents == -8234


def test_reimport_is_a_noop(session):
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Category"],
                ["2024-03-01", "WHOLE FOODS", -82.34, "Groceries"],
                ["2024-03-02", "DELI", -12.00, "Groceries"],
            ]
        }
    )
    first = _import(session, b64)
    assert (first.imported, first.skipped) == (2, 0)
    again = _import(session, b64)
    assert (again.imported, again.skipped) == (0, 2)
    assert session.query(Transaction).count() == 2


def test_skip_disposition_imports_nothing(session):
    b64 = _wb_b64({"2024": [["Date", "Description", "Amount", "Category"], ["2024-03-01", "X", -1.0, "Y"]]})
    res = _import(session, b64, action="skip")
    assert res.imported == 0
    assert res.sheets[0].status == "skipped"
    assert session.query(Transaction).count() == 0


def test_unparseable_row_becomes_error_not_a_crash(session):
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Category"],
                ["not-a-date", "X", -1.0, "Y"],
                ["2024-03-01", "GOOD", -2.0, "Groceries"],
            ]
        }
    )
    res = _import(session, b64)
    assert res.imported == 1
    assert res.errors == 1
    assert res.sheets[0].error_samples  # carries a row-level reason


def test_no_category_column_falls_through_to_cascade(session):
    # No category mapped → rows keep the cascade result (sentinel here), not historical_seed.
    b64 = _wb_b64({"2024": [["Date", "Description", "Amount"], ["2024-03-01", "MYSTERY LLC", -9.0]]})
    mapping = HistoricalMapping(transaction_date="Date", amount="Amount", description=["Description"])
    res = _import(session, b64, mapping=mapping)
    assert res.imported == 1
    t = session.query(Transaction).one()
    assert t.categorizer_source == "sentinel" and t.category_flag == "red"


# ─── API layer (pydantic → dataclass conversion) ──────────────────────────────


def test_preview_endpoint_lists_sheets():
    b64 = _wb_b64(
        {
            "Amex": [["Date", "Amount", "Description"], ["2024-01-01", -1.0, "A"]],
            "Visa": [["Date", "Amount", "Description"], ["2024-02-01", -2.0, "B"]],
        }
    )
    sheets = build_historical_preview(b64)
    assert [s.name for s in sheets] == ["Amex", "Visa"]
    assert sheets[0].row_count == 1
    assert sheets[0].suggested_mapping["amount"] == "Amount"


def test_import_endpoint_converts_and_runs(session):
    b64 = _wb_b64({"2024": [["Date", "Description", "Amount", "Category"], ["2024-03-01", "WHOLE FOODS", -82.34, "Groceries"]]})
    body = HistoricalImportBody(
        filename="history.xlsx",
        content_b64=b64,
        sheets=[
            SheetPlanIn(
                sheet_name="2024",
                mapping=MappingIn(
                    transaction_date="Date", amount="Amount", description=["Description"], category="Category"
                ),
            )
        ],
    )
    out = import_historical(body, session)
    assert out.imported == 1
    assert out.sheets[0].account_display_name == "Historical (consolidated)"
    assert session.query(Transaction).count() == 1


# ─── Part 2: category review (variant grouping + apply) ────────────────────────


def _seed_proposal(session, name: str, n: int = 1, start_day: int = 1):
    """Import n rows whose historical category label is `name`, creating the
    proposal + n transactions tagged to it."""
    rows = [["Date", "Description", "Amount", "Category"]]
    for i in range(n):
        rows.append([f"2022-04-{start_day + i:02d}", f"VENDOR {name} {i}", -10.0 - i, name])
    _import(session, _wb_b64({f"s-{name}-{start_day}": rows}), sheet=f"s-{name}-{start_day}")
    return session.query(Category).filter_by(slug=name.strip().lower()).one()


def test_review_suggests_merge_into_active_category(session):
    # "Groc" is close to the existing active "Groceries" → suggest merge.
    _seed_proposal(session, "Groc")
    review = build_category_review(session)
    p = next(x for x in review.proposals if x.name == "Groc")
    assert p.suggested_action == "merge"
    assert p.suggested_target_name == "Groceries"


def test_review_suggests_activate_when_no_match(session):
    _seed_proposal(session, "Gasoline")
    review = build_category_review(session)
    p = next(x for x in review.proposals if x.name == "Gasoline")
    assert p.suggested_action == "activate"
    assert p.suggested_target_id is None


def test_review_groups_sibling_proposals_into_bigger(session):
    # Neither matches an active category; the smaller variant merges into the bigger.
    _seed_proposal(session, "Vet", n=1, start_day=1)
    _seed_proposal(session, "Veterinary", n=2, start_day=10)
    review = build_category_review(session)
    vet = next(x for x in review.proposals if x.name == "Vet")
    veterinary = next(x for x in review.proposals if x.name == "Veterinary")
    assert vet.suggested_action == "merge" and vet.suggested_target_name == "Veterinary"
    assert veterinary.suggested_action == "activate"


def test_apply_activate_promotes_to_canonical(session):
    p = _seed_proposal(session, "Gasoline")
    res = apply_category_review(session, [MergeDecision(p.id, "activate")])
    assert res.activated == 1
    session.refresh(p)
    assert p.is_active is True and p.proposed_by is None and p.sort_order > 0


def test_apply_merge_reassigns_txns_repoints_learned_and_deletes(session):
    groc = _seed_proposal(session, "Groc", n=2)
    groceries = session.query(Category).filter_by(slug="groceries").one()
    # A learned-map entry pointing at the proposal should be re-pointed on merge.
    session.add(LearnedVendorMap(merchant_normalized="corner deli", category_id=groc.id, occurrence_count=2))
    session.commit()

    res = apply_category_review(session, [MergeDecision(groc.id, "merge", groceries.id)])
    assert res.merged == 1 and res.reassigned_transactions == 2
    assert session.query(Category).filter_by(slug="groc").first() is None  # proposal deleted
    assert session.query(Transaction).filter_by(category_id=groc.id).count() == 0
    assert session.query(Transaction).filter_by(category_id=groceries.id).count() == 2
    assert session.query(LearnedVendorMap).one().category_id == groceries.id


def test_apply_merge_autoactivates_inactive_target(session):
    small = _seed_proposal(session, "Vet", n=1, start_day=1)
    big = _seed_proposal(session, "Veterinary", n=2, start_day=10)  # still an inactive proposal
    res = apply_category_review(session, [MergeDecision(small.id, "merge", big.id)])
    assert res.merged == 1
    session.refresh(big)
    assert big.is_active is True and big.proposed_by is None
    assert session.query(Transaction).filter_by(category_id=big.id).count() == 3


def test_apply_skip_is_a_noop(session):
    p = _seed_proposal(session, "Gasoline")
    res = apply_category_review(session, [MergeDecision(p.id, "skip")])
    assert res.skipped == 1
    session.refresh(p)
    assert p.is_active is False and p.proposed_by == "historical_seed"


def test_apply_rejects_non_proposal(session):
    groceries = session.query(Category).filter_by(slug="groceries").one()  # active, not a proposal
    with pytest.raises(ValueError):
        apply_category_review(session, [MergeDecision(groceries.id, "activate")])


def test_review_endpoints_roundtrip(session):
    _seed_proposal(session, "Groc")
    review = get_category_review(session)
    p = next(x for x in review.proposals if x.name == "Groc")
    groceries = session.query(Category).filter_by(slug="groceries").one()
    out = apply_category_review_endpoint(
        ReviewApplyBody(decisions=[MergeDecisionIn(proposal_id=p.id, action="merge", target_id=groceries.id)]),
        session,
    )
    assert out.merged == 1
    assert session.query(Category).filter_by(slug="groc").first() is None


# ─── Part 3: seed-rule generation ──────────────────────────────────────────────


def _seed_history(session, merchant: str, category: str, n: int, start_day: int, amount0: float):
    """Import n distinct historical rows for one merchant tagged to `category`."""
    rows = [["Date", "Description", "Amount", "Category"]]
    for i in range(n):
        rows.append([f"2022-06-{start_day + i:02d}", merchant, amount0 - i, category])
    name = f"h-{merchant}-{category}-{start_day}".replace(" ", "_")
    _import(session, _wb_b64({name: rows}), sheet=name)


def test_build_rule_seeds_proposes_dominant_pair(session):
    _seed_history(session, "WHOLE FOODS", "Groceries", 3, 1, -10.0)  # Groceries is active in fixture
    seeds = build_rule_seeds(session, min_count=3)
    s = next(x for x in seeds if x.merchant == "whole foods")
    assert s.category_name == "Groceries" and s.count == 3
    assert s.confidence >= 0.9 and s.distinct_categories == 1


def test_build_rule_seeds_respects_min_count(session):
    _seed_history(session, "WHOLE FOODS", "Groceries", 2, 1, -10.0)
    assert build_rule_seeds(session, min_count=3) == []
    assert any(x.merchant == "whole foods" for x in build_rule_seeds(session, min_count=2))


def test_build_rule_seeds_picks_dominant_and_flags_ambiguous(session):
    _seed_history(session, "AMAZON", "Groceries", 3, 1, -10.0)  # active
    _seed_history(session, "AMAZON", "Misc", 2, 10, -20.0)  # Misc → inactive proposal
    s = next(x for x in build_rule_seeds(session, min_count=3) if x.merchant == "amazon")
    assert s.category_name == "Groceries" and s.count == 3 and s.distinct_categories == 2


def test_build_rule_seeds_skips_already_mapped_merchant(session):
    _seed_history(session, "WHOLE FOODS", "Groceries", 3, 1, -10.0)
    groceries = session.query(Category).filter_by(slug="groceries").one()
    session.add(LearnedVendorMap(merchant_normalized="whole foods", category_id=groceries.id, occurrence_count=1))
    session.commit()
    assert all(x.merchant != "whole foods" for x in build_rule_seeds(session, min_count=3))


def test_build_rule_seeds_skips_inactive_dominant_category(session):
    # "Misc" is only ever a proposal (inactive) → no seed even with many rows.
    _seed_history(session, "ETSY", "Misc", 4, 1, -10.0)
    assert all(x.merchant != "etsy" for x in build_rule_seeds(session, min_count=3))


def test_apply_rule_seeds_creates_entries_with_real_count(session):
    _seed_history(session, "WHOLE FOODS", "Groceries", 4, 1, -10.0)
    groceries = session.query(Category).filter_by(slug="groceries").one()
    res = apply_rule_seeds(session, [RuleSeedSelection("whole foods", groceries.id)])
    assert res.created == 1
    e = session.query(LearnedVendorMap).filter_by(merchant_normalized="whole foods").one()
    assert e.category_id == groceries.id and e.occurrence_count == 4
    # re-apply → already mapped, skipped.
    res2 = apply_rule_seeds(session, [RuleSeedSelection("whole foods", groceries.id)])
    assert res2.created == 0 and res2.skipped == 1


def test_rule_seed_endpoints_roundtrip(session):
    _seed_history(session, "WHOLE FOODS", "Groceries", 3, 1, -10.0)
    out = get_rule_seeds(min_count=3, s=session)
    assert out.min_count == 3 and any(x.merchant == "whole foods" for x in out.seeds)
    seed = next(x for x in out.seeds if x.merchant == "whole foods")
    applied = apply_rule_seeds_endpoint(
        RuleSeedApplyBody(selections=[RuleSeedSelectionIn(merchant=seed.merchant, category_id=seed.category_id)]),
        session,
    )
    assert applied.created == 1
    assert session.query(LearnedVendorMap).filter_by(merchant_normalized="whole foods").count() == 1


# ─── Part 4: seed.db slim (the encrypted export itself is HTTP-smoke-tested) ────


def test_seed_export_slim_strips_history_keeps_intelligence(tmp_path):
    import sqlite3
    from datetime import date

    from sqlalchemy import create_engine

    from app.models import DockSnooze, Secret, Setting, TransactionEvent
    from app.seed_export import _slim_connection

    dbfile = tmp_path / "working.db"
    engine = create_engine(f"sqlite:///{dbfile}", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)

    cat = Category(name="Groceries", slug="groceries", is_active=True, sort_order=10)
    cc = CostCenter(name="Francis", slug="francis", kind="personal")
    normal = Account(kind="credit_card", display_name="Chase", bank="chase")
    synth = Account(
        kind="credit_card", display_name="Historical (consolidated)", bank="historical", is_active=False
    )
    s.add_all([cat, cc, normal, synth])
    s.flush()
    s.add(LearnedVendorMap(merchant_normalized="whole foods", category_id=cat.id, occurrence_count=3))
    s.add(Secret(key="anthropic_api_key", value="sk-test"))
    s.add(Setting(key="setup_completed", value="true"))
    sf = SourceFile(account_id=normal.id, filename="stmt.csv", sha256="x")
    s.add(sf)
    s.flush()
    txn = Transaction(
        account_id=normal.id, posted_date=date(2024, 1, 1), transaction_date=date(2024, 1, 1),
        amount_cents=-100, currency="USD", description_raw="X", description_normalized="x",
        category_id=cat.id, cost_center_id=cc.id, category_flag="green", entity_flag="green",
        categorizer_source="manual_user", entity_source="manual_user", source="csv_credit_card",
        source_file_id=sf.id, dedupe_key="k1",
    )
    s.add(txn)
    s.flush()
    s.add(TransactionEvent(transaction_id=txn.id, kind="manual_override", payload_json="{}"))
    s.add(DockSnooze(entry_key="recurring:1", snoozed_until=date(2024, 2, 1)))
    s.commit()
    engine.dispose()

    conn = sqlite3.connect(str(dbfile), isolation_level=None)
    deleted = _slim_connection(conn)
    conn.close()
    assert deleted["transactions"] == 1 and deleted["transaction_events"] == 1
    assert deleted["source_files"] == 1 and deleted["dock_snoozes"] == 1
    assert deleted["synthetic_historical_account"] == 1

    check = sqlite3.connect(str(dbfile))
    q = lambda t: check.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: E731
    assert q("transactions") == 0 and q("transaction_events") == 0
    assert q("source_files") == 0 and q("dock_snoozes") == 0
    assert q("accounts") == 1  # synthetic stripped, the real card kept
    assert check.execute("SELECT count(*) FROM accounts WHERE bank='historical'").fetchone()[0] == 0
    assert q("categories") == 1 and q("learned_vendor_map") == 1
    assert q("secrets") == 1 and q("settings") == 1
    check.close()


# ─── Notes column import + live preview (dry-run) ───────────────────────────────


def test_suggest_mapping_picks_notes_column():
    m = suggest_historical_mapping(["Trans Date", "Payee", "Amount", "Notes"])
    assert m["notes"] == "Notes"


def test_import_maps_notes_column(session):
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Notes"],
                ["2024-03-01", "WHOLE FOODS", -82.34, "gift for mom"],
                ["2024-03-02", "SHELL", -40.00, None],  # empty cell → NULL
            ]
        }
    )
    mapping = HistoricalMapping(
        transaction_date="Date", amount="Amount", description=["Description"], notes="Notes"
    )
    res = _import(session, b64, mapping=mapping)
    assert res.imported == 2
    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    assert txns[0].notes == "gift for mom"
    assert txns[1].notes is None


def test_preview_historical_rows_normalizes_flips_and_reports_errors(session):
    from app.ingest.historical import preview_historical_rows

    b64 = _wb_b64(
        {"2024": [["Date", "Description", "Amount", "Notes"], ["2024-03-01", "WHOLE FOODS", 82.34, "gift"]]}
    )
    m = HistoricalMapping(
        transaction_date="Date", amount="Amount", description=["Description"], notes="Notes"
    )
    # flip_sign turns the file's positive charge into our internal negative.
    prev = preview_historical_rows(session, b64, "2024", m, flip_sign=True)
    assert prev.mapping_error is None
    assert prev.rows[0].amount_cents == -8234
    assert prev.rows[0].notes == "gift"
    # No rules → the cascade resolves to the sentinels; the preview shows them.
    assert prev.rows[0].category_name == "Uncategorized"
    assert prev.rows[0].cost_center_name == "Unassigned-Personal"

    # A mapping missing a required field reports gracefully instead of raising.
    bad = HistoricalMapping(transaction_date="Date", amount="", description=["Description"])
    prev2 = preview_historical_rows(session, b64, "2024", bad, flip_sign=False)
    assert prev2.mapping_error is not None and prev2.rows == []


def test_import_overlays_cost_center_column(session):
    session.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    session.commit()
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Who"],
                ["2024-03-01", "WHOLE FOODS", -82.34, "Curtis"],  # matches → attributed green
                ["2024-03-02", "SHELL", -40.00, "Nobody"],  # no match → left to the cascade
            ]
        }
    )
    mapping = HistoricalMapping(
        transaction_date="Date", amount="Amount", description=["Description"], cost_center="Who"
    )
    res = _import(session, b64, mapping=mapping)
    assert res.imported == 2
    txns = session.query(Transaction).order_by(Transaction.posted_date).all()
    curtis = session.query(CostCenter).filter_by(slug="curtis").one()
    assert txns[0].cost_center_id == curtis.id
    assert txns[0].entity_source == "historical_seed" and txns[0].entity_flag == "green"
    # Unknown label is never auto-created; the row falls to the personal sentinel.
    unassigned = session.query(CostCenter).filter_by(slug="unassigned-personal").one()
    assert txns[1].cost_center_id == unassigned.id
    assert session.query(CostCenter).filter_by(slug="nobody").first() is None


def test_preview_shows_category_and_cost_center_overlays_without_creating(session):
    from app.ingest.historical import preview_historical_rows

    session.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    session.commit()
    b64 = _wb_b64(
        {
            "2024": [
                ["Date", "Description", "Amount", "Cat", "Who"],
                ["2024-03-01", "WHOLE FOODS", -82.34, "Groceries", "Curtis"],  # existing cat + matching cc
                ["2024-03-02", "SHELL", -40.00, "Fuel", "Nobody"],  # new cat + no-match cc
            ]
        }
    )
    m = HistoricalMapping(
        transaction_date="Date", amount="Amount", description=["Description"], category="Cat", cost_center="Who"
    )
    prev = preview_historical_rows(session, b64, "2024", m, flip_sign=False)
    assert (prev.rows[0].category_name, prev.rows[0].cost_center_name) == ("Groceries", "Curtis")
    assert prev.rows[1].category_name == "Fuel (new category)"
    assert prev.rows[1].cost_center_name == "Nobody (no match)"
    # The preview must not create the unknown category / cost center.
    assert session.query(Category).filter_by(slug="fuel").first() is None
    assert session.query(CostCenter).filter_by(slug="nobody").first() is None
