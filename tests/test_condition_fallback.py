"""No-photo condition fallback (listing text, permits, age, assessor prior)."""
import pytest

from comping.condition_fallback import (assessor_prior, listing_speaks_for_sale,
                                        rate_condition, says_multi_unit)

SALE = "2026-08-24"
LIST = "2026-07-20"


@pytest.mark.parametrize("text,want", [
    ("Completely remodeled ranch with new kitchen and new bath.", "C2"),
    ("New kitchen with quartz counters and a remodeled bathroom.", "C2"),
    ("Newly remodeled full bathroom and modern updates throughout.", "C3"),
    ("Well maintained ranch, newer counter tops, move-in ready.", "C3"),
    ("Sold as-is. Needs work. Great for a handyman.", "C4"),
    ("Charming home with plenty of potential to make it your own.", "C4"),
    ("Fixer upper, cash only, major repairs needed.", "C5"),
])
def test_text_rules(text, want):
    r = rate_condition(text, listing_date=LIST, sale_date=SALE, year_built=1960)
    assert r["condition"] == want and r["source"] == "listing_text"
    assert r["confidence"] == "low" and r["evidence"]


def test_potential_alone_is_not_negative():
    r = rate_condition("Bonus room with potential 4th bedroom; quartz kitchen, move-in ready.",
                       listing_date=LIST, sale_date=SALE, year_built=2007)
    assert r["condition"] == "C3"


def test_no_phrases_falls_back_to_prior():
    rec = {"kitchen_condition": "Average", "bath_condition": "Average"}
    r = rate_condition("One Party Listing-For Comp Purposes Only", listing_date=LIST,
                       sale_date=SALE, year_built=2008, assessor=rec)
    assert r["source"] == "assessor_prior" and r["condition"] == "C4"


def test_old_listing_text_is_ignored():
    r = rate_condition("Completely remodeled!", listing_date="2019-01-01", sale_date=SALE,
                       year_built=1960)
    assert r["source"] == "assessor_prior"
    assert any("not within a year" in e for e in r["evidence"])
    assert listing_speaks_for_sale("2026-09-10", SALE)          # 17 days after: date lag
    assert not listing_speaks_for_sale(None, SALE)


def test_permits_and_age():
    rec = {"permits": [{"date": "2025-03-01", "details": "Kitchen remodel"},
                       {"date": "2010-01-01", "details": "Bath remodel"}]}
    r = rate_condition("Well kept home with new LVP flooring.", listing_date=LIST,
                       sale_date=SALE, year_built=1970, assessor=rec)
    assert r["condition"] == "C3" and any("permit 2025-03-01" in e for e in r["evidence"])
    assert not any("2010" in e for e in r["evidence"])
    assert rate_condition("Move-in ready.", listing_date=LIST, sale_date=SALE,
                          year_built=2023)["condition"] == "C2"


def test_prior_shifts():
    assert assessor_prior(SALE, 1960, {"kitchen_condition": "Good", "bath_condition": "Very Good"})[0] == "C3"
    assert assessor_prior(SALE, 1960, {"kitchen_condition": "Fair", "bath_condition": "Average"})[0] == "C5"
    assert assessor_prior(SALE, None, None)[0] is None


def test_multi_unit():
    assert says_multi_unit("This well-maintained side-by-side duplex") == "side-by-side"
    assert says_multi_unit("Ranch with a 2 car garage") is None
