"""Comp finished basements when the records do not show them: listing text,
stated sizes, photo reads, the estimate, its weight and range effect, the
owner's correction, and the provisional rule per premise."""
import copy

import pytest

from _synth import FakeRater, arv_deal, mult_deal
from comping.compute.reconcile import weights
from comping.models import Characteristics, Comp
from comping.pipeline.basement import infer, read_listing, stated_sqft
from comping.pipeline.run import run_deal
from comping.store import Store
from comping.vision.rater import RATING_SCHEMA, validate_basement, validate_rating
from test_owner_rating import _deal_app, _wait
from test_pipeline import _text_rated


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


# ------------------------------------------------------------ listing text

@pytest.mark.parametrize("text,kind", [
    ("Finished lower level with rec room and wet bar.", "finished"),
    ("Basement is fully finished with a 4th bedroom.", "finished"),
    ("Family room in the basement plus storage.", "finished"),
    ("Expansive lower level rec./family room with new flooring.", "finished"),
    ("New LVP upstairs and new carpet in the lower level!", "finished"),
    ("Basement bedroom with egress window.", "finished"),
    ("Partially finished basement offers a playroom.", "partly_finished"),
    ("Lower level partially finished.", "partly_finished"),
    ("Huge unfinished basement for storage.", "unfinished"),
    ("Full basement ready to finish.", "unfinished"),
    ("Basement is ready for you to finish? no: ready to be finished.", "unfinished"),
    ("Ranch on a slab, no stairs.", "none"),
    ("No basement, but a large utility room.", "none"),
    ("Crawl space under the addition.", "none"),
])
def test_listing_patterns(text, kind):
    assert read_listing(text)["kind"] == kind


@pytest.mark.parametrize("text", [
    "Granite slab counters and new cabinets.",
    "Crawl space under the addition and a full basement below the main house.",
    "1/2 bath in the lower level is just a toilet.",
    "",
    None,
])
def test_listing_says_nothing(text):
    assert read_listing(text) is None


def test_finished_wins_over_unfinished_storage():
    r = read_listing("Finished lower level family room; unfinished storage area.")
    assert r["kind"] == "finished"


@pytest.mark.parametrize("text,gla,sf", [
    ("Finished lower level adds 650 sq ft of living space.", 1200, 650),
    ("Enjoy 720 sq. ft. of finished basement space.", 1200, 720),
    ("1,000 square feet finished in the lower level!", 1400, 1000),
    ("Total finished living area 2,050 sq ft with the finished basement.", 1400, 650),
    ("Unfinished basement of 1,200 sq ft.", 1200, None),       # not finished space
    ("Finished basement. Lot is 9,000 sq ft.", 1200, None),    # the lot, not the basement
])
def test_stated_size(text, gla, sf):
    assert stated_sqft(text, gla)[0] == sf


# ------------------------------------------------------------ the estimate

def _comp(remarks=None, bsmt=None, gla=1200.0, style=None, total=None, photos=()):
    return Comp(comp_id="x1", address="1 A St, Town, WI", remarks=remarks,
                photo_paths=list(photos),
                characteristics=Characteristics(gla_sf=gla, bsmt_finished_sf=bsmt,
                                                bsmt_total_sf=total, style=style))


def test_finished_with_no_size_is_60_percent_of_the_footprint():
    c = _comp("Finished lower level with rec room.")
    s = infer(c)
    assert s["basis"] == "estimate" and c.characteristics.bsmt_finished_sf == 700  # 0.6*1200
    assert s["note"] == ("Finished basement about 700 sq ft, estimated from the listing "
                         "description")
    two = _comp("Finished lower level with rec room.", gla=2000, style="2 Story")
    assert infer(two)["sf"] == 600                     # footprint 1,000


def test_photo_share_overrides_the_typical_share():
    photos = {"basement": {"status": "finished", "finished_share": 0.9}}
    c = _comp("Finished lower level.")
    assert infer(c, photos=photos)["sf"] == 1100       # 0.9*1200 to the nearest 50
    p = _comp(None)
    s = infer(p, photos={"basement": {"status": "partly_finished", "finished_share": None}})
    assert s["basis"] == "estimate" and s["sf"] == 400 and "listing photos" in s["note"]
    u = _comp(None)
    assert infer(u, photos={"basement": {"status": "unfinished", "finished_share": None}}) \
        == {"basis": "photos", "sf": 0.0, "note": "No finished basement, per the listing photos"}
    n = _comp(None)
    assert infer(n, photos={"basement": {"status": "not_shown", "finished_share": None}})[
        "basis"] == "unknown" and n.characteristics.bsmt_finished_sf is None


def test_stated_size_and_listing_zero_are_not_estimates():
    c = _comp("Finished basement with 500 sq ft of extra living space.")
    assert infer(c)["basis"] == "stated" and c.characteristics.bsmt_finished_sf == 500
    u = _comp("Unfinished basement with laundry.")
    assert infer(u)["basis"] == "listing" and u.characteristics.bsmt_finished_sf == 0


def test_record_wins_unless_listing_contradicts_a_zero():
    assert infer(_comp("Finished lower level.", bsmt=450))["basis"] == "record"
    z = _comp("Unfinished basement.", bsmt=0)
    assert infer(z)["basis"] == "record" and z.characteristics.bsmt_finished_sf == 0
    stale = _comp("Finished lower level with rec room.", bsmt=0)
    s = infer(stale)
    assert s["basis"] == "estimate" and s["record_said"] == 0 and "out of date" in s["note"]
    photos_only = _comp(None, bsmt=0)       # photos never overturn a card's 0 on their own
    assert infer(photos_only, photos={"basement": {"status": "finished",
                                                   "finished_share": 0.6}})["sf"] == 0


def test_owner_wins_and_strict_mode_does_not_infer():
    c = _comp("Finished lower level.", bsmt=0)
    s = infer(c, owner_sf=350)
    assert s["basis"] == "owner" and c.characteristics.bsmt_finished_sf == 350
    strict = _comp("Finished lower level.")
    assert infer(strict, best_effort=False)["basis"] == "unknown"
    assert strict.characteristics.bsmt_finished_sf is None
    assert infer(_comp("x", bsmt=None), owner_sf=0, best_effort=False)["sf"] == 0


# ------------------------------------------------------------ rater schema

def test_rater_schema_has_a_basement_read_and_old_ratings_stay_valid():
    assert "basement" in RATING_SCHEMA["required"]
    b = RATING_SCHEMA["properties"]["basement"]
    assert b["additionalProperties"] is False and set(b["required"]) == set(b["properties"])
    old = {"condition_rating": "C3", "finish_tier": None, "quality_q": None,
           "coverage": {"kitchen": True, "baths_shown": 1, "living": True, "basement": False,
                        "exterior": True},
           "condition_confidence": "photos", "rationale": [], "data_checks": []}
    assert "basement" not in validate_rating(old)           # saved before the field existed
    new = validate_rating({**old, "basement": {"status": "unfinished", "finished_share": 0.5}})
    assert new["basement"] == {"status": "unfinished", "finished_share": None}
    assert validate_basement({"status": "finished", "finished_share": 1.7})["finished_share"] is None
    with pytest.raises(ValueError):
        validate_basement({"status": "lots"})


# ------------------------------------------------------------ in a run

def _be(deal):
    deal["best_effort"] = True
    return deal


def _stale_deal():
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["bsmt_finished_sf"] = 400
    c = deal["candidates"][0]
    c["characteristics"]["bsmt_finished_sf"] = 0
    c["remarks"] = "Updated ranch. Finished lower level with rec room and wet bar."
    return deal, c["comp_id"]


def test_estimated_basement_gets_less_weight_and_a_wider_range(store, tmp_path):
    deal, cid = _stale_deal()
    out = run_deal(_be(copy.deepcopy(deal)), store, rater=FakeRater(),
                   basement_reader=lambda p: 1 / 0)
    a = out["arv"]
    row = {c["comp_id"]: c for c in a["comps"]}[cid]
    est = row["bsmt_finished_sf"]
    assert row["bsmt_source"]["basis"] == "estimate"
    assert "x0.8 finished basement estimated" in row["weight_reason"]
    line = next(l for l in row["lines"] if l["line"] == "bsmt_finish")
    assert "estimated from the listing description" in line["note"]
    assert any("estimated finished basement" in g for g in a["grade_reasons"])

    # the same figure from the owner: full weight, no basement uncertainty
    s2 = Store(tmp_path / "d2")
    s2.set_comp_fact(cid, "bsmt_finished_sf", est)
    own = run_deal(_be(copy.deepcopy(deal)), s2, rater=FakeRater())
    s2.close()
    orow = {c["comp_id"]: c for c in own["arv"]["comps"]}[cid]
    assert orow["bsmt_source"]["basis"] == "owner" and orow["bsmt_finished_sf"] == est
    assert "x0.8" not in (orow["weight_reason"] or "")
    assert (a["high"] - a["low"]) >= (own["arv"]["high"] - own["arv"]["low"])


def test_owner_figure_applies_in_strict_mode_too(store):
    deal, cid = _stale_deal()
    store.set_comp_fact(cid, "bsmt_finished_sf", 250)
    out = run_deal(copy.deepcopy(deal), store, rater=FakeRater())
    rows = {c["comp_id"]: c for c in (out["arv"] or {}).get("comps", [])}
    if cid in rows:
        assert rows[cid]["bsmt_finished_sf"] == 250
    assert out["comp_basements"][cid]["basis"] == "owner"


def test_photo_reads_only_for_used_comps_that_lack_one_and_are_saved(store):
    deal = arv_deal()
    for c in deal["candidates"]:
        c["characteristics"]["bsmt_finished_sf"] = None
        c["remarks"] = None
    calls = []

    def reader(paths):
        calls.append(paths[0])
        return {"basement": {"status": "unfinished", "finished_share": None},
                "model": "claude-sonnet-5-5", "n_photos": len(paths),
                "usage": {"input_tokens": 10000, "output_tokens": 200}}
    out = run_deal(_be(copy.deepcopy(deal)), store, rater=FakeRater(), basement_reader=reader)
    used = {c["comp_id"] for b in ("arv", "market_as_is") for c in (out.get(b) or {}).get("comps", [])}
    assert calls and len(calls) <= len(used) < len(deal["candidates"])
    assert out["basement_reads"]["calls"] == len(calls)
    assert out["basement_reads"]["cost_usd"] == pytest.approx(len(calls) * 0.022, abs=1e-3)
    assert all(out["comp_basements"][cid]["basis"] == "photos"
               for cid in used if cid in out["comp_basements"])
    n = len(calls)
    run_deal(_be(copy.deepcopy(deal)), store, rater=FakeRater(), basement_reader=reader)
    assert len(calls) == n                       # saved: never paid for twice


def test_unknown_with_no_evidence_is_assumed_typical_and_flagged(store):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["bsmt_finished_sf"] = 400
    for c in deal["candidates"]:
        c["characteristics"]["bsmt_finished_sf"] = None
        c["remarks"] = None
    out = run_deal(_be(deal), store, rater=FakeRater(), rate=False)
    assert {s["basis"] for s in out["comp_basements"].values()} == {"assumed"}
    assert not any("not adjusted because a record does not show it: bsmt_finish" in f
                   for f in out["flags"])
    assert any(f.startswith("Not on record, so assumed typical for the area") and
               "no finished basement" in f for f in out["flags"])
    b = out["arv"] or out["market_as_is"]
    line = next(ln for ln in b["comps"][0]["lines"] if ln["line"] == "bsmt_finish")
    assert line["amount"] > 0                    # this house's 400 sq ft is credited


# ------------------------------------------------------------ the override control

def test_basement_endpoint_stores_and_reruns_and_clears(tmp_path):
    app, calls, slug = _deal_app(tmp_path)
    res = app.basement(slug, {"comp_id": "c01", "sqft": "600"})
    assert res["sqft"] == 600
    _wait(app.jobs[slug])
    assert [c[3] for c in calls] == ["run"]               # saved data only
    assert app.get_deal(slug)["ratings"]["c01"]["basement_mine"] == 600
    from comping.web.server import BadRequest
    with pytest.raises(BadRequest):
        app.basement(slug, {"comp_id": "nope", "sqft": 100})
    with pytest.raises(BadRequest):
        app.basement(slug, {"comp_id": "c01", "sqft": 99999})
    with pytest.raises(BadRequest):
        app.basement(slug, {"comp_id": "c02", "sqft": None})   # nothing of theirs to remove
    app.basement(slug, {"comp_id": "c01", "sqft": ""})
    _wait(app.jobs[slug])
    assert app.get_deal(slug)["ratings"]["c01"]["basement_mine"] is None


def test_report_grid_says_where_a_comp_basement_came_from():
    from comping.web.report import _bsmt
    assert _bsmt({}, {"bsmt_source": {"basis": "estimate", "sf": 400.0,
                                      "note": "Finished basement about 400 sq ft, estimated "
                                              "from listing photos"}}) == \
        "About 400 sq ft (estimated from photos)"
    assert _bsmt({}, {"bsmt_source": {"basis": "stated", "sf": 650.0}}) == \
        "650 sq ft (per listing)"
    assert _bsmt({}, {"bsmt_source": {"basis": "record", "sf": 0.0}}) == "None"
    assert _bsmt({"bsmt_finished_sf": 500}, {}) == "500 sq ft"


# ------------------------------------------------------------ provisional per premise

def test_guessed_rating_on_a_comp_ranked_out_does_not_make_it_provisional(store):
    deal = mult_deal()
    base = run_deal(copy.deepcopy(deal), store, rate=False)
    out_ranked = [c["comp_id"] for c in base["candidates"]
                  if c["status"] == "support_only" and "ranked below" in (c["reason"] or "")]
    assert out_ranked, "fixture needs a comp ranked below the picks"
    cid = out_ranked[0]
    deal2 = copy.deepcopy(deal)
    for c in deal2["candidates"]:
        if c["comp_id"] == cid:
            cond = c.get("condition")
            c.update(condition=None, condition_confidence="none", photo_paths=[],
                     rating_status="auto")
            deal2["condition_fallbacks"] = {cid: {"condition": cond or "C4",
                                                  "source": "listing_text"}}
    out = run_deal(deal2, store, rate=False)
    st = {c["comp_id"]: c["status"] for c in out["candidates"]}
    assert st[cid] != "used"
    assert "provisional" not in out
    assert out["arv"]["point"] == base["arv"]["point"]
