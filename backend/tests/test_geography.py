"""Geography cascade + rules-API tests (slice 1A.8).

Covers the entity-cascade layer 3 (docs/architecture.md §3.2 / §3.3): location
parsing → variant match → precedence (rule > geography > card default), the
category-conditioned override (NYC + Travel → Joint), and the slice DoD ingest
cases (BROOKLYN NY / NEW YORK NY both resolve to the home person; a Travel NYC
charge resolves to Joint via the override).
"""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import categorizer
from app.ingest.service import run_ingest
from app.models import Account, Base, Category, CostCenter, GeographyRule, Transaction
from app.transactions_api import recategorize

MAPPING = {
    "transaction_date": "Posted Date",
    "posted_date": "Posted Date",
    "amount": "Amount",
    "description": ["Payee", "Address"],
    "reference": "Reference Number",
}


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    s = Session(engine, future=True)
    s.add(Category(name="Uncategorized", slug="uncategorized", is_sentinel=True, sort_order=0))
    s.add(Category(name="Groceries", slug="groceries", sort_order=10))
    s.add(Category(name="Travel", slug="travel", sort_order=20))
    s.add(CostCenter(name="Unassigned-Personal", slug="unassigned-personal", kind="personal", is_sentinel=True))
    s.add(CostCenter(name="Curtis", slug="curtis", kind="personal"))
    s.add(CostCenter(name="Joint", slug="joint", kind="personal"))
    s.add(Account(kind="credit_card", display_name="BofA", bank="bofa", last4="1234"))
    s.commit()
    return s


def _cat(s, slug):
    return s.query(Category).filter_by(slug=slug).first().id


def _cc(s, slug):
    return s.query(CostCenter).filter_by(slug=slug).first().id


def _acct(s, last4):
    return s.query(Account).filter_by(last4=last4).first().id


def add_geo(s, **kw) -> GeographyRule:
    variants = kw.pop("variants", None)
    if variants is not None:
        kw["match_city_variants"] = json.dumps(variants)
    g = GeographyRule(**kw)
    s.add(g)
    s.flush()
    return g


def facts(s, **kw):
    base = dict(
        merchant="Duane Reade",
        description_raw="Duane Reade BROOKLYN NY",
        description_normalized="duane reade brooklyn ny",
        amount_cents=-2200,
        account_id=_acct(s, "1234"),
        location_city="BROOKLYN",
        location_state="NY",
    )
    base.update(kw)
    return categorizer.TxnFacts(**base)


def run(s, f):
    return categorizer.categorize(
        f,
        categorizer.load_rules(s),
        categorizer.load_learned_map(s),
        categorizer.load_sentinels(s),
        categorizer.load_geography_rules(s),
    )


# ─── Matching ──────────────────────────────────────────────────────────────────


def test_geography_fills_entity_yellow_via_variant(session):
    add_geo(
        session,
        name="Curtis home",
        match_city="New York",
        variants=["NYC", "Brooklyn", "Manhattan", "Queens", "Bronx"],
        match_state="NY",
        cost_center_id=_cc(session, "curtis"),
        priority=1,
    )
    res = run(session, facts(session))  # parsed city "BROOKLYN" matches the variant
    assert res.entity_source == "geography_rule"
    assert res.cost_center_id == _cc(session, "curtis")
    assert res.entity_flag == "yellow"  # location inference is always reviewable


def test_canonical_city_also_matches(session):
    add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    f = facts(session, location_city="NEW YORK", description_raw="Duane Reade NEW YORK NY")
    assert run(session, f).cost_center_id == _cc(session, "curtis")


def test_state_mismatch_does_not_fire(session):
    add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    f = facts(session, location_state="CA")  # Brooklyn CA — state guards it
    res = run(session, f)
    assert res.entity_source == "sentinel"


def test_no_location_skips_geography(session):
    add_geo(session, match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    f = facts(session, location_city=None, location_state=None)
    assert run(session, f).entity_source == "sentinel"


# ─── Precedence (§3.5) ─────────────────────────────────────────────────────────


def test_geography_beats_card_default(session):
    add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    f = facts(session, default_cost_center_id=_cc(session, "joint"))
    res = run(session, f)
    assert res.entity_source == "geography_rule"
    assert res.cost_center_id == _cc(session, "curtis")  # geography > card default


def test_one_off_rule_beats_geography(session):
    from app.models import CategorizationObject

    add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    session.add(
        CategorizationObject(
            kind="one_off_rule", name="duane", vendor_mode="substring",
            vendor_pattern="duane reade", cost_center_id=_cc(session, "joint"),
        )
    )
    session.flush()
    res = run(session, facts(session))
    assert res.entity_source == "one_off_rule"  # explicit rule > geography
    assert res.cost_center_id == _cc(session, "joint")


def test_category_override_beats_base_location_rule(session):
    # Base: anything in NYC → Curtis (priority 1). Override: NYC + Travel → Joint
    # (priority 2, more specific because it also conditions on the category).
    add_geo(session, name="base", match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    add_geo(session, name="override", match_city="New York", variants=["Brooklyn"], match_state="NY", match_category_id=_cat(session, "travel"), cost_center_id=_cc(session, "joint"), priority=2)

    # A Travel-categorized charge → the override wins (Joint).
    f = facts(session, location_city="BROOKLYN")
    res = categorizer.categorize(
        f, categorizer.load_rules(session), categorizer.load_learned_map(session),
        categorizer.load_sentinels(session), categorizer.load_geography_rules(session),
    )
    # The base fires here because the category cascade resolved to the sentinel
    # (no category rule), so the Travel-conditioned override can't match yet.
    assert res.cost_center_id == _cc(session, "curtis")

    # But once the category is Travel, the override beats the base.
    from app.categorizer import _match_geography
    geo = _match_geography(categorizer.load_geography_rules(session), f, _cat(session, "travel"))
    assert geo.cost_center_id == _cc(session, "joint")


# ─── Ingest + recategorize (slice DoD) ─────────────────────────────────────────


def test_ingest_resolves_brooklyn_and_new_york_to_home_person(session):
    add_geo(session, name="Curtis home", match_city="New York", variants=["NYC", "Brooklyn", "Manhattan", "Queens", "Bronx"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    session.commit()
    acct = session.query(Account).filter_by(last4="1234").first()
    csv = (
        "Posted Date,Reference Number,Payee,Address,Amount\n"
        "04/12/2026,R1,DUANE READE,BROOKLYN NY,-22.00\n"
        "04/13/2026,R2,DUANE READE,NEW YORK NY,-15.00\n"
    )
    run_ingest(session, acct, "s.csv", csv, MAPPING)
    for t in session.query(Transaction).all():
        assert t.location_state == "NY"
        assert t.entity_source == "geography_rule"
        assert t.cost_center_id == _cc(session, "curtis")
        assert t.entity_flag == "yellow"


def test_ingest_single_column_mixed_case_city_is_tagged(session):
    # Real-data reproduction: one description column holding
    # "<ALLCAPS MERCHANT> <Title-case City> <ST>" (so best_effort_merchant is the
    # whole string). Location must still parse, and a City/State rule must fire.
    add_geo(
        session, name="Hobbs", match_city="Hobbs", match_state="NM",
        cost_center_id=_cc(session, "curtis"), priority=1,
    )
    session.commit()
    acct = session.query(Account).filter_by(last4="1234").first()
    csv = (
        "Posted Date,Amount,Description\n"
        "04/12/2026,-500.00,BAYOU ROOFING LLC Hobbs NM Hobbs NM\n"
    )
    mapping = {
        "transaction_date": "Posted Date", "posted_date": "Posted Date",
        "amount": "Amount", "description": ["Description"],
    }
    run_ingest(session, acct, "s.csv", csv, mapping)
    t = session.query(Transaction).one()
    assert (t.location_city, t.location_state) == ("Hobbs", "NM")
    assert t.entity_source == "geography_rule"
    assert t.cost_center_id == _cc(session, "curtis")
    assert t.entity_flag == "yellow"


def test_backfill_location_on_recategorize(session):
    # Import BEFORE any geography rule exists → entity falls to sentinel, but the
    # location is parsed and stored at ingest.
    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "s.csv", "Posted Date,Reference Number,Payee,Address,Amount\n04/12/2026,R1,DUANE READE,BROOKLYN NY,-22.00\n", MAPPING)
    t = session.query(Transaction).first()
    assert (t.location_city, t.location_state) == ("BROOKLYN", "NY")
    assert t.entity_source == "sentinel"

    # Add the rule, re-run → the existing row picks up geography.
    add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    recategorize(session)
    refreshed = session.get(Transaction, t.id)
    assert refreshed.entity_source == "geography_rule"
    assert refreshed.cost_center_id == _cc(session, "curtis")


# ─── Geography rules API ───────────────────────────────────────────────────────


def test_api_normalizes_state_and_rejects_bad_state(session):
    from app.geography_api import GeoRuleCreate, create_geography_rule

    out = create_geography_rule(
        GeoRuleCreate(match_city="New York", match_city_variants=["NYC"], match_state="New York", cost_center_id=_cc(session, "curtis")),
        session,
    )
    assert out.match_state == "NY"  # full name normalized to a 2-letter code
    assert out.priority == 1  # location-only → one condition

    with pytest.raises(HTTPException) as e:
        create_geography_rule(GeoRuleCreate(match_state="Nowhere", cost_center_id=_cc(session, "curtis")), session)
    assert e.value.status_code == 400


def test_api_requires_city_or_state(session):
    from pydantic import ValidationError

    from app.geography_api import GeoRuleCreate

    with pytest.raises(ValidationError):
        GeoRuleCreate(cost_center_id=_cc(session, "curtis"))


def test_api_rejects_sentinel_cost_center(session):
    from app.geography_api import GeoRuleCreate, create_geography_rule

    with pytest.raises(HTTPException) as e:
        create_geography_rule(
            GeoRuleCreate(match_state="NY", cost_center_id=_cc(session, "unassigned-personal")),
            session,
        )
    assert e.value.status_code == 400


def test_api_delete_detaches_tagged_rows(session):
    from app.geography_api import delete_geography_rule

    g = add_geo(session, match_city="New York", variants=["Brooklyn"], match_state="NY", cost_center_id=_cc(session, "curtis"), priority=1)
    acct = session.query(Account).filter_by(last4="1234").first()
    run_ingest(session, acct, "s.csv", "Posted Date,Reference Number,Payee,Address,Amount\n04/12/2026,R1,DUANE READE,BROOKLYN NY,-22.00\n", MAPPING)
    t = session.query(Transaction).first()
    assert t.entity_ref_id == g.id

    delete_geography_rule(g.id, session)
    session.expire_all()  # the detach UPDATE ran with synchronize_session=False
    refreshed = session.get(Transaction, t.id)
    assert refreshed.entity_ref_id is None  # detached, no dangling ref
    assert session.query(GeographyRule).count() == 0
