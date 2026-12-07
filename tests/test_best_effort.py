"""Best-effort mode: always give a value when any comp qualifies, with the
assumptions flagged and the confidence lowered, instead of stopping to ask.
Strict mode (the default for run_deal) is covered by test_pipeline.py."""
import copy

import pytest

from _synth import TRUE_ARV, FakeRater, arv_deal
from comping.pipeline.run import DEFAULT_CONDITION_STEP_PCT, run_deal
from comping.store import Store
from test_pipeline import MULT_TRUE_ARV, _text_rated, mult_deal


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _be(deal):
    deal["best_effort"] = True
    return deal


def test_assessor_only_ratings_give_a_value_at_lower_weight(store):
    out = run_deal(_be(_text_rated(mult_deal(), source="assessor_prior")), store, rate=False)
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    assert out["status"] == "needs_review" and out["confidence"] in ("C", "D")
    assert a["point"] == pytest.approx(MULT_TRUE_ARV, rel=0.08)
    assert a["low"] <= a["point"] * 0.92 + 1000 and a["high"] >= a["point"] * 1.08 - 1000
    assert all("assessor record alone" in c["weight_reason"] for c in a["comps"])


def test_comps_with_no_condition_evidence_are_taken_as_typical(store):
    deal = _text_rated(mult_deal())
    deal["condition_fallbacks"] = {}
    out = run_deal(_be(deal), store, rate=False)
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    assert all(c["rating_status"] == "assumed_typical" and c["condition"] == "C4"
               for c in a["comps"])
    assert out["confidence"] == "D"
    assert a["low"] <= a["point"] * 0.9 + 1000
    assert any("taken as typical" in n for n in out["notes"])


def test_finish_level_gap_is_adjusted_with_the_built_in_step(store):
    base = run_deal(arv_deal(), store, rater=FakeRater())
    deal = arv_deal()
    tc = deal["subject"]["target_condition"]
    better = {"C3": "C2", "C4": "C3"}[tc]
    deal["subject"]["target_condition"] = better
    deal["rates"] = [r for r in (deal.get("rates") or [])
                     if not str(r.get("line", "")).startswith("cond:")] if deal.get("rates") else deal.get("rates")
    strict = run_deal(deal, store, rater=FakeRater())
    out = run_deal(_be(deal), store, rater=FakeRater())
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    if strict["arv"] is None:            # no measured step: the built-in one was used
        step = DEFAULT_CONDITION_STEP_PCT[f"cond:{tc}->{better}"] / 100
        assert a["point"] > base["arv"]["point"]
        assert a["point"] <= base["arv"]["point"] * (1 + 2.5 * step)
        assert out["confidence"] in ("C", "D")
        assert any("built-in typical step" in g for g in a["grade_reasons"])
        assert a["high"] - a["low"] >= a["point"] * step * 0.5


def test_no_written_plan_and_unknown_basement_do_not_stop(store):
    deal = arv_deal()
    deal["subject"]["rehab_scope"] = None
    for k in ("characteristics", "post_rehab"):
        if deal["subject"].get(k):
            deal["subject"][k]["bsmt_finished_sf"] = None
    out = run_deal(_be(deal), store, rater=FakeRater())
    assert out["arv"] is not None, out["escalation_reasons"]
    assert out["confidence"] == "D"
    assert out["arv"]["point"] == pytest.approx(TRUE_ARV, rel=0.10)
    assert any("not adjusted" in x for x in out["assumptions"])


def test_two_comps_still_give_a_low_confidence_value(store):
    deal = arv_deal()
    deal["candidates"] = deal["candidates"][:2]
    out = run_deal(_be(deal), store, rater=FakeRater())
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    assert a["n_comps"] == 2 and out["confidence"] == "D"
    assert a["low"] <= a["point"] * 0.88 + 1000


def test_unknown_size_still_stops(store):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        if deal["subject"].get(k):
            deal["subject"][k]["gla_sf"] = None
    out = run_deal(_be(deal), store, rater=FakeRater())
    assert out["arv"] is None and out["status"] == "needs_human"


def test_unknown_condition_today_does_not_stop_an_as_is_value(store):
    import random
    from _synth import asis_deal
    deal = asis_deal()
    deal["subject"]["condition"] = None
    deal["subject"]["condition_confidence"] = "none"
    strict = run_deal(asis_deal() | {"subject": deal["subject"]}, store, rate=False)
    assert strict["market_as_is"] is None and strict["status"] == "needs_human"
    out = run_deal(_be(deal), store, rate=False)
    a = out["market_as_is"]
    assert a is not None, out["escalation_reasons"]
    assert out["confidence"] in ("C", "D")
    assert any("condition today is not known" in x for x in out["assumptions"])
    assert any("taken as typical" in g for g in a["grade_reasons"])
    assert a["low"] <= a["point"] * 0.9 + 1000 and a["high"] >= a["point"] * 1.1 - 1000


def _two_close_and_one_small(gla_ratio):
    import random
    from _synth import ch, comp
    deal = arv_deal()
    rng = random.Random(7)
    small = comp(rng, 40, "C3", ch(1500 * gla_ratio, 2), 3, dist=0.2, rated=True)
    deal["candidates"] = deal["candidates"][:2] + [small]
    return deal, small["comp_id"]


def test_same_kind_sale_just_outside_the_size_band_is_used_with_a_size_adjustment(store):
    deal, cid = _two_close_and_one_small(0.70)          # 30% smaller
    strict = run_deal(arv_deal() | {"candidates": deal["candidates"]}, store, rater=FakeRater())
    assert strict["status"] == "needs_human"
    out = run_deal(_be(deal), store, rater=FakeRater())
    a = out["arv"]
    assert a is not None and a["n_comps"] == 3, out["escalation_reasons"]
    row = next(c for c in a["comps"] if c["comp_id"] == cid)
    assert any(l["line"] == "gla" and l["amount"] > 0 for l in row["lines"])
    assert any("in size by more than 25%" in f for f in out["flags"])
    assert any("outside the usual size band" in g for g in a["grade_reasons"])


def test_a_much_smaller_sale_still_stays_out(store):
    deal, cid = _two_close_and_one_small(0.55)          # 45% smaller
    out = run_deal(_be(deal), store, rater=FakeRater())
    assert all(c["comp_id"] != cid for c in (out["arv"] or {}).get("comps", []))


def test_finished_basement_is_adjusted_with_a_typical_figure_when_not_measurable(store):
    deal = mult_deal()
    for a in deal["area_sales"]:
        a.pop("bsmt_finished_sf", None)          # the market cannot measure the basement line
    deal["rates"] = [r for r in deal.get("rates") or [] if r.get("line") != "bsmt_finish"]
    for k in ("characteristics", "post_rehab"):
        if deal["subject"].get(k):
            deal["subject"][k]["bsmt_finished_sf"] = 600
    for c in deal["candidates"]:
        c["characteristics"]["bsmt_finished_sf"] = 0
    out = run_deal(_be(deal), store)
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    lines = [l for c in a["comps"] for l in c["lines"] if l["line"] == "bsmt_finish"]
    assert lines and all(l["amount"] > 0 for l in lines)
    rate = next(r for r in out["rates_used"] if r["line"] == "bsmt_finish")
    gla = next(r for r in out["rates_used"] if r["line"] == "gla")
    assert rate["source"] == "default" and rate["value"] == pytest.approx(gla["value"] * 0.5)
    assert out["confidence"] in ("C", "D")
    assert any("typical figures" in g and "bsmt_finish" in g for g in a["grade_reasons"])


def test_no_trend_data_does_not_stop_a_best_effort_run(store):
    deal = arv_deal()
    deal["area_sales"], deal["time_series"] = [], None
    out = run_deal(_be(deal), store, rater=FakeRater())
    assert out["arv"] is not None, out["escalation_reasons"]
    assert any("not adjusted for time" in f for f in out["flags"])


def test_stale_card_zero_basement_with_finished_listing_is_estimated_not_zero(store):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["bsmt_finished_sf"] = 400
    stale = deal["candidates"][0]
    stale["characteristics"]["bsmt_finished_sf"] = 0
    stale["remarks"] = "Updated ranch. Finished lower level with rec room and wet bar."
    plain_zero = deal["candidates"][1]
    plain_zero["characteristics"]["bsmt_finished_sf"] = 0
    plain_zero["remarks"] = "Full basement ready to be finished."
    strict = run_deal(copy.deepcopy(deal), store, rater=FakeRater())
    out = run_deal(_be(deal), store, rater=FakeRater(), basement_reader=lambda p: 1 / 0)
    a = out["arv"]
    assert a is not None, out["escalation_reasons"]
    rows = {c["comp_id"]: c for c in a["comps"]}
    assert stale["comp_id"] in rows and plain_zero["comp_id"] in rows
    src = rows[stale["comp_id"]]["bsmt_source"]
    ch = stale["characteristics"]
    fp = ch.get("bsmt_total_sf") or ch["gla_sf"]
    assert src["basis"] == "estimate" and src["record_said"] == 0
    assert rows[stale["comp_id"]]["bsmt_finished_sf"] == round(0.6 * fp / 50) * 50
    assert "estimated from the listing description" in src["note"]
    assert any(l["line"] == "bsmt_finish" and l["amount"] > 0
               for l in rows[plain_zero["comp_id"]]["lines"])
    assert rows[plain_zero["comp_id"]]["bsmt_source"]["basis"] == "record"
    assert any("finished basement, estimated" in n for n in out["notes"])
    srows = {c["comp_id"]: c for c in (strict["arv"] or {}).get("comps", [])}
    if stale["comp_id"] in srows:            # strict mode keeps the card's 0
        assert any(l["line"] == "bsmt_finish" for l in srows[stale["comp_id"]]["lines"])
