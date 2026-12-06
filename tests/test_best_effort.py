"""Best-effort mode: always give a value when any comp qualifies, with the
assumptions flagged and the confidence lowered, instead of stopping to ask.
Strict mode (the default for run_deal) is covered by test_pipeline.py."""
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
