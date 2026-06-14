"""Tests for the Claude payload scrubber (app/scrub.py, slice 1A.9).

The house-rules security contract is non-negotiable: family-member names, card
last4 patterns, and account identifiers must never reach the payload, and
personal cost-center identity is never sent on the entity call.
"""

from __future__ import annotations

from app.scrub import (
    ScrubContext,
    build_category_payload,
    build_entity_payload,
    scrub_description,
)

CTX = ScrubContext(
    family_names=["Francis", "Peggy", "Curtis", "Jarett", "Joint"],
    account_identifiers=["Chase Sapphire — Peggy"],
)


def test_strips_card_last4_masks():
    assert "1234" not in scrub_description("WHOLE FOODS XXXX1234", CTX)
    assert "5678" not in scrub_description("AMEX *5678 PAYMENT", CTX)
    assert "9012" not in scrub_description("CARD ····9012", CTX)


def test_strips_long_digit_runs():
    out = scrub_description("PAYMENT 4111111111111111 THANKS", CTX)
    assert "4111111111111111" not in out


def test_strips_family_names_case_insensitive():
    out = scrub_description("VENMO PAYMENT FROM curtis hung", CTX)
    assert "curtis" not in out.lower()


def test_strips_account_identifier_substring():
    out = scrub_description("Chase Sapphire — Peggy autopay", CTX)
    assert "peggy" not in out.lower()
    assert "chase sapphire" not in out.lower()


def test_collapses_whitespace_and_keeps_merchant_text():
    out = scrub_description("WHOLE   FOODS    MKT", CTX)
    assert out == "WHOLE FOODS MKT"


def test_short_names_do_not_shred_text():
    # A 1-char identifier must not strip every occurrence of that letter.
    ctx = ScrubContext(family_names=["A"], account_identifiers=[])
    assert scrub_description("BANANA REPUBLIC", ctx) == "BANANA REPUBLIC"


def test_category_payload_only_permitted_fields():
    p = build_category_payload(
        merchant="WHOLE FOODS MKT Curtis",
        description_raw="WHOLE FOODS MKT BROOKLYN NY XXXX1234",
        amount_cents=-8234,
        transaction_date="2026-04-12",
        currency="USD",
        location_city="BROOKLYN",
        location_state="NY",
        ctx=CTX,
    )
    assert set(p) <= {
        "merchant",
        "description",
        "amount_cents",
        "transaction_date",
        "currency",
        "location_city",
        "location_state",
    }
    assert "curtis" not in p["merchant"].lower()
    assert "1234" not in p["description"]
    assert p["location_state"] == "NY"


def test_entity_payload_never_names_a_person():
    cat = build_category_payload(
        merchant="UNKNOWN",
        description_raw="UNKNOWN VENDOR",
        amount_cents=-2000,
        transaction_date="2026-04-12",
        currency="USD",
        location_city=None,
        location_state=None,
        ctx=CTX,
    )
    p = build_entity_payload(
        category_payload=cat, resolved_category="Travel", business_slugs=["Building-1", "Building-2"]
    )
    # The only personal option is the literal string 'personal' — no names.
    assert p["cost_center_options"] == ["personal", "Building-1", "Building-2"]
    blob = str(p).lower()
    for name in ("francis", "peggy", "curtis", "jarett"):
        assert name not in blob
