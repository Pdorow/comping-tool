"""Listing words weighed against a photo rating (fix 1) and the no-photo subject (fix 2)."""
from comping.condition_fallback import listing_check


def test_distress_words_pull_an_average_rating_down():
    c, note = listing_check("C4", "inferred_strong",
                            "This diamond in the rough is ready for your ideas, updates, and TLC.")
    assert c == "C5" and "diamond in the rough" in note and "C4" in note
    assert listing_check("C3", "photos", "Sold as-is. Needs work.")[0] == "C4"


def test_major_repair_words_cap_at_c5():
    assert listing_check("C3", "photos", "Fixer upper with fire damage, cash only")[0] == "C5"


def test_negations_and_fluff_do_not_count():
    for t in ("No TLC needed here, move-in ready!", "This is not a fixer.",
              "Great for investors or owner occupants alike.",
              "Nothing to do but move in; no work needed"):
        assert listing_check("C4", "photos", t) == ("C4", None), t


def test_renovation_words_lift_only_when_photos_were_thin():
    t = "Completely remodeled top to bottom with a new kitchen and baths."
    assert listing_check("C4", "photos", t) == ("C4", None)          # full photos said C4
    c, note = listing_check("C4", "inferred_strong", t)
    assert c == "C3" and "remodeled" in note
    assert listing_check("C3", "inferred_weak", t) == ("C3", None)   # already better than average


def test_mixed_signals_change_nothing():
    t = "Fully renovated kitchen; basement needs work."
    assert listing_check("C4", "inferred_weak", t) == ("C4", None)


def test_check_applies_to_auto_rated_comps_only():
    from comping.models import Characteristics, Comp
    from comping.pipeline.run import check_listing_words
    from datetime import date
    mk = lambda st: Comp(comp_id="x", sale_price=1, closing_date=date(2026, 5, 1),
                         characteristics=Characteristics(), condition="C4",
                         condition_confidence="photos", rating_status=st,
                         remarks="Handyman special, sold as-is", remarks_date="2026-03-01")
    a, h = mk("auto"), mk("human_review")
    notes = check_listing_words([a, h])
    assert a.condition == "C5" and a.condition_note and h.condition == "C4" and len(notes) == 1
    old = mk("auto")
    old.remarks_date = "2024-01-01"            # a listing from another sale: not used
    check_listing_words([old])
    assert old.condition == "C4"


def test_subject_without_photos_gets_condition_from_its_listing_words():
    from comping.backtest.pilot import subject_condition_from_words
    det = {"details": "Beautifully maintained ranch, move-in ready, new roof, new carpet. Listed at $399,900",
           "mlsListingDate": 1785000000000}            # 2026-07-25
    ans = {"sold": "2026-09-15"}
    subj = {"characteristics": {"year_built": 1967}}
    c = subject_condition_from_words({"condition": None, "status": "no qualifying photo set"},
                                     det, ans, subj, {})
    assert c["condition"] == "C3" and c["confidence"] == "inferred_weak"
    assert "399" not in c["note"]
    # a photo rating is checked against the words instead
    det2 = {"details": "Diamond in the rough, needs TLC", "mlsListingDate": 1785000000000}
    c2 = subject_condition_from_words({"condition": "C4", "confidence": "photos"}, det2, ans, subj, {})
    assert c2["condition"] == "C5" and c2["photo_condition"] == "C4"


def test_fact_conflicts_prefer_believable_and_listing_values():
    from comping.propstream.mapper import fact_conflicts
    out = dict((k, (v, why)) for k, v, why in fact_conflicts(
        {"lot_acres": 0.041, "beds": 5, "baths_full": 1, "year_built": 1960},
        {"lot_acres": 0.31, "beds": 3, "baths_full": 1, "year_built": 1962},
        {"mlsBedrooms": 3}, {}))
    assert out["lot_acres"][0] == 0.31 and "not believable" in out["lot_acres"][1]
    assert out["beds"][0] == 3 and "matches the listing" in out["beds"][1]
    assert "baths_full" not in out and "year_built" not in out
    # both believable, far apart: the record stays, flagged
    (k, v, why), = fact_conflicts({"lot_acres": 1.2}, {"lot_acres": 0.3}, {}, {})
    assert v == 1.2 and "disagree" in why


def test_implausible_lot_never_reaches_the_lot_line():
    from comping.compute.rates import lot_factor
    assert lot_factor(0.041, 0.25) is None and lot_factor(0.25, 0.03) is None
    assert lot_factor(0.5, 0.2) is not None
