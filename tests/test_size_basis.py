"""Sizes on one basis, basement and garage never skipped, and the softer
10-20% sanity warning (the 3457 Whytecliff fixes).

Fix 1: an MLS size that counts the finished lower level is a total; it is
compared only with a total (subject above ground + finished basement), its
basement line is not adjusted again, it gets a little less weight and a flag,
and the size rate is fit on above-ground sizes only.
Fix 2: a comp with no basement or garage on record (and nothing in the listing
or photos) is taken as typical for the area, with less weight and a note.
Fix 5: 10-20% from a check is a warning line, with no grade cap."""
import copy

import pytest

from _synth import FakeRater, arv_deal
from comping import sizes
from comping.models import Characteristics, Comp
from comping.pipeline import basement
from comping.pipeline.run import run_deal, sanity_checks
from comping.propstream import mapper
from comping.propstream import runner as R
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _be(deal):
    deal["best_effort"] = True
    return deal


# ------------------------------------------------------------ the size helpers

def test_pair_compares_like_with_like():
    subj = Characteristics(gla_sf=1900, bsmt_finished_sf=800, gla_basis="above_grade")
    above = Characteristics(gla_sf=1850, gla_basis="above_grade")
    tot = Characteristics(gla_sf=2783, gla_basis="total")
    both = Characteristics(gla_sf=1950, total_finished_sf=2900, gla_basis="above_grade")
    assert sizes.pair(subj, above) == (1900, 1850, "above_grade")
    assert sizes.pair(subj, tot) == (2700, 2783, "total")
    assert sizes.pair(subj, both) == (1900, 1950, "above_grade")       # above wins
    assert sizes.pair(Characteristics(gla_sf=1900), tot)[2] is None    # no subject basement
    assert sizes.describe(tot) == "2,783 sq ft including finished lower level"
    assert sizes.describe(above) == "1,850 sq ft above ground"


def test_evidence_from_sales_or_from_the_subject():
    many = [(1500, 1500)] * 7 + [(1500, 2300)] * 3
    assert sizes.mls_totals_evidence(many)[0] is True               # 30% over
    assert sizes.mls_totals_evidence([(1500, 1500)] * 9 + [(1500, 2300)])[0] is False
    assert sizes.mls_totals_evidence([(1500, 2300)] * 5)[0] is False   # too few sales
    hit, why = sizes.mls_totals_evidence([], (1900, 800, 2756))
    assert hit and "1,900 above ground plus 800" in why
    assert sizes.mls_totals_evidence([], (1900, 800, 1900))[0] is False


def test_mapper_marks_the_basis():
    ch = mapper.characteristics_from({"livingSquareFeet": 1900, "squareFeet": 2756}, {})
    assert (ch.gla_sf, ch.gla_basis, ch.total_finished_sf) == (1900, "above_grade", 2756)
    ch = mapper.characteristics_from({"livingSquareFeet": 1900, "squareFeet": 1910}, {})
    assert ch.total_finished_sf is None
    ch = mapper.characteristics_from({"squareFeet": 2783}, {})
    assert (ch.gla_sf, ch.gla_basis) == (2783, "mls")


def test_settle_size_basis_turns_mls_sizes_into_totals():
    deal = {"subject": {"characteristics": {"gla_sf": 1900, "bsmt_finished_sf": 800}},
            "candidates": [{"characteristics": {"gla_sf": 2783, "gla_basis": "mls"}}],
            "reserve_candidates": [], "area_sales": [{"gla_sf": 2995, "gla_basis": "mls"},
                                                     {"gla_sf": 1700, "gla_basis": "above_grade"}]}
    mapper.settle_size_basis(deal, {"comparables": []}, {"squareFeet": 2756},
                             {"gla_sf": 1900, "bsmt_finished_sf": 800})
    assert deal["size_basis"]["mls_sizes_are_totals"] is True
    assert deal["candidates"][0]["characteristics"]["gla_basis"] == "total"
    assert [a["gla_basis"] for a in deal["area_sales"]] == ["total", "above_grade"]
    assert deal["subject"]["characteristics"]["gla_basis"] == "above_grade"
    # no evidence: an MLS size alone stays above-grade, as before
    deal["candidates"][0]["characteristics"]["gla_basis"] = "mls"
    mapper.settle_size_basis(deal, {"comparables": []}, {}, {})
    assert deal["candidates"][0]["characteristics"]["gla_basis"] == "above_grade"


def test_capture_band_uses_the_total_when_propstream_counts_the_lower_level():
    assert R.band_size(2756, 1900, 800) == (2700, "total")
    assert R.band_size(1900, 1900, 800) == (1900, "above_grade")
    assert R.band_size(2756, None, None) == (2756, "above_grade")
    rows = [{"id": "1", "type": "M", "squareFeet": 2783, "livingSquareFeet": None,
             "lastSaleAmount": 600000, "lastSaleDate": 1773162000000,
             "distanceFromSubject": 0.3}]
    tot = R.usable_sales(rows, {"id": "0", "gla": 2700, "size_basis": "total"}, 0.20)
    assert len(tot) == 1


# ------------------------------------------------------------ in a run

def _total_deal():
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["bsmt_finished_sf"] = 400
        deal["subject"][k]["gla_basis"] = "above_grade"
    c = deal["candidates"][0]["characteristics"]
    s = deal["subject"]["post_rehab"]
    c.update(gla_sf=s["gla_sf"] + 400 + 200, gla_basis="total")      # 200 sf more in total
    return deal


def test_a_total_is_compared_on_totals_with_no_basement_line(store):
    deal = _total_deal()
    cid = deal["candidates"][0]["comp_id"]
    out = run_deal(_be(deal), store, rater=FakeRater(), rate=False)
    b = out["arv"] or out["market_as_is"]
    row = next((c for c in b["comps"] if c["comp_id"] == cid), None)
    assert row is not None
    lines = {ln["line"]: ln for ln in row["lines"]}
    assert "bsmt_finish" not in lines
    assert "total finished (incl. lower level)" in lines["gla"]["note"]
    assert lines["gla"]["amount"] < 0                    # the comp's total is bigger
    assert "compared on total finished size" in (row.get("weight_reason") or "")
    assert any("compared on total finished size" in f for f in out["flags"])


def test_rates_are_fit_on_above_ground_sizes_only(store):
    deal = arv_deal()
    deal.pop("rates", None)
    base = run_deal(_be(copy.deepcopy(deal)), store, rater=FakeRater(), rate=False)
    for a in deal["area_sales"][:200]:
        a.update(gla_sf=a["gla_sf"] * 3, gla_basis="total")    # junk if it were fit on
    out = run_deal(_be(deal), store, rater=FakeRater(), rate=False)
    def gla_rate(o):
        return next((r["value"] for r in o["rates_used"] if r["line"] == "gla"), None)
    g0, g1 = gla_rate(base), gla_rate(out)
    assert g0 and g1 and abs(g1 - g0) / g0 < 0.25


# ------------------------------------------------------------ basement and garage

def test_typical_features_from_area_sales_or_the_default():
    sales = [{"bsmt_finished_sf": 0, "garage_stalls": 2}] * 4 + \
            [{"bsmt_finished_sf": 600, "garage_stalls": 3}] * 2
    t = basement.typical_features(sales, "detached")
    assert t["bsmt_sf"] == 0 and t["garage"] == 2
    t = basement.typical_features([], "detached")
    assert (t["bsmt_sf"], t["garage"]) == (0.0, 2)
    assert basement.typical_features([], "condo")["garage"] is None


def test_garage_assumed_only_when_not_on_record_and_only_best_effort():
    typ = {"garage": 2, "garage_why": "no area data; the usual default"}
    c = Comp(comp_id="x", characteristics=Characteristics(gla_sf=1500))
    s = basement.infer_garage(c, typ)
    assert s["basis"] == "assumed" and c.characteristics.garage_stalls == 2
    assert s["note"].startswith("Garage not on record; assumed 2-car")
    c2 = Comp(comp_id="y", characteristics=Characteristics(gla_sf=1500, garage_stalls=1))
    assert basement.infer_garage(c2, typ)["basis"] == "record"
    c3 = Comp(comp_id="z", characteristics=Characteristics(gla_sf=1500))
    assert basement.infer_garage(c3, typ, best_effort=False)["basis"] == "unknown"
    assert c3.characteristics.garage_stalls is None


def test_missing_garage_is_assumed_adjusted_and_weighted_down(store):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["garage_stalls"] = 3
    for c in deal["candidates"]:
        c["characteristics"]["garage_stalls"] = None
    out = run_deal(_be(deal), store, rater=FakeRater(), rate=False)
    b = out["arv"] or out["market_as_is"]
    row = b["comps"][0]
    gl = next(ln for ln in row["lines"] if ln["line"] == "garage_stall")
    assert gl["amount"] > 0                               # 3-car subject vs assumed fewer
    assert "garage not on record, assumed typical" in row["weight_reason"]
    assert any("Not on record, so assumed typical" in f and "-car garage" in f
               for f in out["flags"])


# ------------------------------------------------------------ the softer warning

def test_ten_to_twenty_percent_warns_without_a_cap(store):
    deal = arv_deal()
    deal["premise"] = "as_is"
    out0 = run_deal(_be(copy.deepcopy(deal)), store, rater=FakeRater(), rate=False)
    b0 = out0["market_as_is"] or out0["arv"]
    deal["subject_estimate"] = {"value": round(b0["point"] / 0.85)}     # 15% under
    out = run_deal(_be(deal), store, rater=FakeRater(), rate=False)
    est = next(c for c in out["sanity"] if c["name"] == "estimate")
    assert est["warned"] and not est["failed"]
    assert any(f.startswith("worth a second look:") for f in out["flags"])
    assert out["confidence"] == out0["confidence"]


def test_assessor_figure_near_the_mls_total_is_a_total():
    ch = mapper.characteristics_from({"livingSquareFeet": 2293, "squareFeet": 2718}, {})
    m, src = mapper.merge_facts(ch, {}, {}, {"found": True, "gla_sf": 2685})
    assert (m.gla_sf, m.gla_basis, m.total_finished_sf) == (2293, "above_grade", 2718)
    assert src["gla_sf"] != mapper.ASSESSOR_SOURCE
    # an assessor size near the living area stays the assessor's
    ch = mapper.characteristics_from({"livingSquareFeet": 1144, "squareFeet": 1144}, {})
    m, src = mapper.merge_facts(ch, {}, {}, {"found": True, "gla_sf": 1180})
    assert (m.gla_sf, m.gla_basis) == (1180, "above_grade")
    assert src["gla_sf"] == mapper.ASSESSOR_SOURCE


def test_mls_total_beside_the_living_area_gives_the_finished_lower_level():
    c = Comp(comp_id="x", characteristics=Characteristics(
        gla_sf=2293, total_finished_sf=2718, gla_basis="above_grade", bsmt_total_sf=1200))
    s = basement.infer(c)
    assert s["basis"] == "stated" and s["sf"] == 400
    assert "MLS total 2,718 sq ft less 2,293 above ground" in s["note"]
