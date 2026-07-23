"""Unit tests for the location parser (app/ingest/location.py, slice 1A.8).

Covers the DoD cases from docs/architecture.md §9A slice 1A.8 (BROOKLYN NY /
NEW YORK NY) plus state normalization and the conservative "miss, don't
mis-attribute" failure mode.
"""

from __future__ import annotations

from app.ingest.location import normalize_state, parse_location


def test_normalize_state_accepts_code_and_full_name():
    assert normalize_state("NY") == "NY"
    assert normalize_state("ny") == "NY"
    assert normalize_state("New York") == "NY"
    assert normalize_state("new york") == "NY"
    assert normalize_state("California") == "CA"
    assert normalize_state("DC") == "DC"
    assert normalize_state("District of Columbia") == "DC"
    assert normalize_state("Nowhere") is None
    assert normalize_state("") is None
    assert normalize_state(None) is None


def test_space_form_single_word_city():
    # The DoD case: a description containing "BROOKLYN NY".
    assert parse_location("TRADER JOES #520 BROOKLYN NY") == ("BROOKLYN", "NY")


def test_space_form_multiword_city():
    # The other DoD case: "NEW YORK NY" must resolve as a two-word city. Bare
    # (no merchant prefix) it already works because only the city + state remain.
    assert parse_location("NEW YORK NY") == ("NEW YORK", "NY")
    # And with a merchant prefix stripped (the real ingest path).
    assert parse_location("DUANE READE NEW YORK NY", merchant="Duane Reade") == (
        "NEW YORK",
        "NY",
    )


def test_trailing_zip_and_country_are_stripped():
    assert parse_location("SOME SHOP BROOKLYN NY 11201", merchant="Some Shop") == (
        "BROOKLYN",
        "NY",
    )
    assert parse_location(
        "SOME SHOP BROOKLYN NY 11201-1234 USA", merchant="Some Shop"
    ) == ("BROOKLYN", "NY")


def test_bare_allcaps_merchant_overcaptures_rather_than_misattributes():
    # Documented failure mode: with no merchant to strip and no separator, the
    # all-caps merchant bleeds into the city run. The result over-captures
    # ("...won't match a 'Brooklyn' variant") — a safe miss, never a wrong city.
    city, state = parse_location("SOME SHOP BROOKLYN NY")
    assert state == "NY"
    assert city == "SOME SHOP BROOKLYN"  # over-capture, so geography simply won't fire


def test_comma_form_with_full_state_name():
    assert parse_location("Blue Bottle Coffee, Brooklyn, New York") == ("Brooklyn", "NY")
    assert parse_location("Blue Bottle Coffee, Brooklyn, NY") == ("Brooklyn", "NY")


def test_merchant_prefix_is_stripped_so_city_is_clean():
    # Real BofA shape: description_raw = Payee + Address, merchant = Payee. The
    # all-caps merchant would otherwise bleed into the all-caps city run.
    assert parse_location(
        "WHOLE FOODS MKT SAN FRANCISCO CA US", merchant="WHOLE FOODS MKT"
    ) == ("SAN FRANCISCO", "CA")


def test_no_location_returns_none():
    assert parse_location("PAYMENT - THANK YOU") == (None, None)
    assert parse_location("STATEMENT CREDIT") == (None, None)
    assert parse_location("") == (None, None)
    assert parse_location(None) == (None, None)


def test_two_letter_word_that_is_not_a_state_does_not_match():
    # "GO" is not a state code, so no spurious location.
    assert parse_location("LET'S GO") == (None, None)


def test_title_case_city_is_parsed():
    # Mixed-case exports: the city is Title-case, not ALL-CAPS. These used to
    # return (None, None) because the space form only accepted an all-caps city.
    assert parse_location("Hobbs NM") == ("Hobbs", "NM")
    assert parse_location("Shreveport LA") == ("Shreveport", "LA")
    assert parse_location("New York NY") == ("New York", "NY")


def test_title_case_city_detaches_from_allcaps_merchant():
    # An ALL-CAPS merchant must not bleed into a Title-case city — the run stops
    # at the case boundary, so the city is just "Hobbs".
    assert parse_location("BAYOU ROOFING LLC Hobbs NM") == ("Hobbs", "NM")


def test_merchant_guess_of_whole_description_does_not_erase_location():
    # best_effort_merchant returns the primary column verbatim, so the "merchant"
    # can be the entire description. Stripping it must be non-destructive: when
    # nothing is left, fall back to parsing the full text (regression: this used
    # to return (None, None) and left location NULL, so geography never fired).
    whole = "BAYOU ROOFING LLC Hobbs NM Hobbs NM"
    assert parse_location(whole, merchant=whole) == ("Hobbs", "NM")
    # Two description columns → merchant is the first; the trailing dup still parses.
    assert parse_location(whole, merchant="BAYOU ROOFING LLC Hobbs NM") == ("Hobbs", "NM")
