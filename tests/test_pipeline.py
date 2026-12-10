"""Pipeline tests on synthetic deals with a known true pricing function.

All prices and rates are synthetic test fixtures (tests/_synth.py).
"""
import copy
from datetime import date

import pytest
import yaml

from _synth import (EFF, TRUE_ARV, TRUE_ASIS, TRUE_RATE_ROWS, FakeRater, arv_deal,
                    asis_deal, ch)
from comping.compute import mao
from comping.models import Comp, MaoInputs, Subject
from comping.pipeline.rank import rank, select_used
from comping.pipeline.rates_gate import (DEFAULT_RATES_FILE, STARTER_LINES,
                                         build_rate_table, load_starter_sheet,
                                         missing_starter_lines, rates_from_rows)
from comping.pipeline.review import apply_review, export_review
from comping.pipeline.run import run_deal
from comping.pipeline.screen import screen
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _numbers(out):
    keep = {}
    for k in ("arv", "market_as_is"):
        b = out[k]
        keep[k] = None if b is None else {
            "point": b["point"], "low": b["low"], "high": b["high"], "grade": b["grade"],
            "weighted": b["weighted_value"], "weights": b["weights"],
            "adjusted": [(c["comp_id"], c["adjusted"], c["lines"]) for c in b["comps"]]}
    keep["mao"] = out["investor_mao"]
    keep["rates"] = out["rates_used"]
    keep["candidates"] = out["candidates"]
    return keep


# ------------------------------------------------------------------ end to end

def test_complete_arv_run_end_to_end(store):
    deal = arv_deal()
    rater = FakeRater()
    out = run_deal(deal, store, rater=rater)
    assert out["status"] == "needs_review"          # auto ratings await confirmation
    assert out["escalation_reasons"] == []
    arv = out["arv"]
    assert arv["point"] == pytest.approx(TRUE_ARV, rel=0.05)
    assert arv["low"] <= arv["point"] <= arv["high"]
    adj = [c["adjusted"] for c in arv["comps"]]
    assert min(adj) <= arv["point"] <= max(adj)
    assert 3 <= arv["n_comps"] <= 6
    assert sum(w["weight"] for w in arv["weights"]) == pytest.approx(1.0)
    # every used ARV comp is a C3 at the target tier
    assert all(c["condition"] == "C3" for c in arv["comps"])
    # as-is value from its own grid with as-is facts
    asis = out["market_as_is"]
    assert asis is not None and asis["point"] == pytest.approx(TRUE_ASIS, rel=0.05)
    assert all(c["condition"] in ("C4", "C5", "C6") for c in asis["comps"])
    # MAO from the ARV, computed by compute.mao
    expected = mao(arv["point"], MaoInputs.from_dict(deal["mao"]))
    assert out["investor_mao"]["flip"] == expected["flip"]
    assert out["investor_mao"]["wholesale"] == expected["wholesale"]
    # ratings were done by the injected rater and stored
    assert rater.calls > 0
    assert store.get_rating("c01", "default")["rating_status"] == "auto"
    # run row written
    run = store.get_run(out["run_id"])
    assert run["status"] == "needs_review"
    assert run["confidence"] == out["confidence"]
    assert run["grid"]["arv"] and run["rates_used"]["rates"]
    assert run["market_memo"]["n_area_sales"] == len(deal["area_sales"])
    # time and gla derived from area sales
    lines = {r["line"]: r for r in out["rates_used"]}
    assert lines["gla"]["source"] == "derived" and lines["gla"]["n"] >= 30
    assert lines["time"]["source"] == "derived"


def test_memo_wording_and_no_seller_names(store):
    deal = arv_deal()
    deal["rates"][1]["basis"] = "copied from an Appraisal report"
    out = run_deal(deal, store, rater=FakeRater())
    memo = out["memo_markdown"]
    assert memo.startswith("# Comp analysis")
    assert memo.lower().count("apprais") == 1
    assert "This is a comp analysis, not an appraisal." in memo
    assert "Privateowner" not in memo and "Jane" not in memo
    for section in ("## Value", "## Top reasons", "## Top risks", "## Comps used",
                    "## Rates used", "## Rejected and support-only candidates",
                    "## Cross-checks"):
        assert section in memo


def test_require_review_false_completes(store):
    deal = arv_deal()
    deal["require_review"] = False
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "complete"


def test_rerun_identical_numbers_and_comp_reuse(store):
    deal = arv_deal()
    r1 = FakeRater()
    a = run_deal(deal, store, rater=r1)
    r2 = FakeRater()
    b = run_deal(deal, store, rater=r2)
    assert a["run_id"] != b["run_id"]
    assert _numbers(a) == _numbers(b)
    assert r2.calls == 0                 # stored ratings reused, no new rating calls


# ------------------------------------------------------------------ stop rules

def test_r19_arv_without_scope_stops(store):
    deal = arv_deal()
    deal["subject"]["rehab_scope"] = None
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert any(r.startswith("R19") for r in out["escalation_reasons"])
    assert out["arv"] is None
    assert store.get_run(out["run_id"])["status"] == "needs_human"
    assert "R19" in out["memo_markdown"]


def test_r18_and_r2_rejects_logged(store):
    out = run_deal(arv_deal(), store, rater=FakeRater())
    cands = {c["comp_id"]: c for c in store.get_candidates(out["run_id"])}
    assert cands["c16"]["status"] == "rejected" and "R18" in cands["c16"]["reject_reason"]
    assert "R2 quit claim" in cands["c13"]["reject_reason"]
    assert "R2 related-party" in cands["c14"]["reject_reason"]
    assert "R2 multi-parcel" in cands["c15"]["reject_reason"]
    for c in cands.values():
        if c["status"] != "used":
            assert c["reject_reason"]              # every non-used candidate has a reason
    assert store.get_comp("c16") is None          # never stored without a source id


def test_screen_rules_direct():
    subj = Subject.from_dict(arv_deal(rated=True)["subject"])
    base = Comp.from_dict(arv_deal(rated=True)["candidates"][0])

    def one(**kw):
        c = copy.deepcopy(base)
        for k, v in kw.items():
            setattr(c, k, v)
        return screen([c], subj, "arv", EFF)[0][1:]

    assert one() == ("used", None)
    assert one(source_ids={"mls": " "})[0] == "rejected"
    assert one(deed_type="Sheriff's Deed")[1].startswith("R2 sheriff")
    assert one(fractional_interest=True)[1] == "R2 fractional interest"
    assert one(sale_type="other")[0] == "support_only"
    assert one(crosses_boundary=True)[1].startswith("R4")
    assert one(crosses_boundary=True, location_adj_usd=-5000.0)[0] == "used"
    assert one(condition=None)[0] == "rejected"
    assert one(condition_confidence="inferred_weak")[1].startswith("R23")
    assert one(contract_date=date(2025, 3, 1))[0] == "support_only"   # > 12 months
    assert one(contract_date=date(2024, 3, 1), closing_date=date(2024, 4, 1))[0] == "rejected"
    assert one(contract_date=date(2026, 7, 1), closing_date=date(2026, 8, 1))[0] == "rejected"
    big = copy.deepcopy(base.characteristics)
    big.gla_sf = 2100
    assert one(characteristics=big)[1].startswith("R5")
    # as-is: no condition -> support only, not rejected
    c = copy.deepcopy(base)
    c.condition = None
    assert screen([c], subj, "as_is", EFF)[0][1] == "support_only"


def test_fewer_than_three_comps_needs_human(store):
    deal = arv_deal()
    deal["candidates"] = deal["candidates"][:2]
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert any(r.startswith("R1") for r in out["escalation_reasons"])
    assert len(store.get_candidates(out["run_id"])) == 2


def _no_area_garage(deal):
    """Area sales without garage data: garage_stall cannot be derived per deal."""
    for s in deal["area_sales"]:
        s.pop("garage_stalls", None)
    return deal


def test_missing_starter_rate_needs_human_naming_line(store):
    deal = _no_area_garage(arv_deal())
    deal["subject"]["post_rehab"]["garage_stalls"] = 3      # every comp differs on garage
    deal["rates"] = [r for r in deal["rates"] if r["line"] != "garage_stall"]
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert any("missing rate 'garage_stall'" in r for r in out["escalation_reasons"])
    assert out["arv"] is None


def test_null_starter_value_is_absent(store):
    deal = _no_area_garage(arv_deal())
    deal["subject"]["post_rehab"]["garage_stalls"] = 3
    for r in deal["rates"]:
        if r["line"] == "garage_stall":
            r["value"] = None
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert any("garage_stall" in r for r in out["escalation_reasons"])


def test_no_time_data_needs_human(store):
    deal = arv_deal()
    deal["area_sales"] = []
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert any("missing rate 'time'" in r for r in out["escalation_reasons"])


def test_bad_inputs_never_raise(store):
    for mutate in (lambda d: d.update(premise="retail"),
                   lambda d: d.update(subject={}),
                   lambda d: d.update(effective_date="June 1"),
                   lambda d: d["subject"]["post_rehab"].update(gla_sf=None),
                   lambda d: d.update(interest="partial"),
                   lambda d: d.update(data_sources=[{"name": "x", "ai_use_permitted": "no"}])):
        deal = arv_deal()
        mutate(deal)
        out = run_deal(deal, store, rater=FakeRater())
        assert out["status"] == "needs_human", deal.get("premise")
        assert out["escalation_reasons"]
    deal = arv_deal()
    deal["candidates"].append("not a record")
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] in ("needs_review", "complete")
    assert any("unreadable" in (c["reject_reason"] or "")
               for c in store.get_candidates(out["run_id"]))


def test_rater_failure_leaves_condition_unknown(store):
    def broken(paths, remarks=None):
        raise RuntimeError("API down")
    out = run_deal(arv_deal(), store, rater=broken)
    assert out["status"] == "needs_human"           # no rated comps -> R1
    assert any("photo rating failed" in n for n in out["notes"])


def test_rate_false_skips_rating(store):
    out = run_deal(arv_deal(), store, rate=False)
    assert out["status"] == "needs_human"
    assert any("rating turned off" in n for n in out["notes"])


# ------------------------------------------------------------------ grades / caps

def test_grade_capped_when_starter_rates_used(store):
    out = run_deal(_no_area_garage(arv_deal()), store, rater=FakeRater())
    assert out["confidence"] != "A"
    assert any(g.startswith("R20") for g in out["grade_reasons"])
    used_fb = [r for r in out["rates_used"] if r["used"] and r["is_fallback"]]
    assert used_fb


def test_no_r20_without_fallback_rates(store):
    deal = arv_deal()
    for r in deal["rates"]:
        r.update(source="manual", is_fallback=False)
    out = run_deal(deal, store, rater=FakeRater())
    assert not any(g.startswith("R20") for g in out["grade_reasons"])


def test_r21_interior_not_seen_runs_both_ends(store):
    deal = asis_deal()
    deal["interior_seen"] = False
    deal["subject_condition_range"] = ["C4", "C5"]
    out = run_deal(deal, store)
    assert out["status"] in ("complete", "needs_review"), out["escalation_reasons"]
    cr = out["condition_range"]
    assert set(cr["points"]) == {"C4", "C5"}
    assert cr["points"]["C4"] > cr["points"]["C5"]
    assert cr["spread"] == cr["points"]["C4"] - cr["points"]["C5"]
    assert out["market_as_is"]["point"] == cr["points"]["C5"]
    assert out["confidence"] in ("C", "D")
    assert any(g.startswith("R21") for g in out["grade_reasons"])


def test_as_is_premise_run(store):
    out = run_deal(asis_deal(), store)
    assert out["status"] == "complete"            # human-confirmed ratings in the deal
    assert out["arv"] is None and out["arv_reason"]
    assert out["market_as_is"]["point"] == pytest.approx(TRUE_ASIS, rel=0.05)
    assert out["investor_mao"] is None


def test_r11_arv_above_ceiling(store):
    deal = arv_deal()
    # make the funded scope a much bigger house than any candidate
    deal["subject"]["post_rehab"] = ch(1950, 3, 1, 600, 2)
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_human"
    assert out["arv"]["point"] > out["cross_checks"]["neighborhood_ceiling"]
    assert [r for r in out["escalation_reasons"] if r.startswith("R11")]
    assert "R11" in out["flags"]


def test_mao_requires_arv(store):
    deal = asis_deal()
    deal["mao"] = arv_deal()["mao"]
    out = run_deal(deal, store)
    assert out["investor_mao"] is None
    assert "ARV" in out["investor_mao_reason"]


# ------------------------------------------------------------------ rates gate

def test_rates_gate_time_and_gla():
    deal = arv_deal()
    rt, info = build_rate_table(deal, EFF, max_months=6)
    t = rt.get("time")
    assert t.source == "derived" and t.n == info["time"]["trend"]["n"]
    assert rt.get("gla").source == "derived"
    assert rt.get("bath_full").source == "derived"
    starter = rt.get("bath_half")          # synthetic area sales carry no half baths
    assert (starter.source, starter.level, starter.is_fallback) == ("starter_sheet", "local", True)
    # R7 not met over a tiny window -> flat time with the analysis in the basis
    rt2, _ = build_rate_table(deal, EFF, max_months=0.1)
    assert rt2.get("time").value == 0.0
    assert "trend analysed, no adjustment" in rt2.get("time").basis
    # time series wins
    deal["time_series"] = {"2026-01": 100.0, "2026-06": 102.0}
    rt3, info3 = build_rate_table(deal, EFF, max_months=6)
    assert rt3.get("time") is None and info3["time_series"]
    # no area sales: time missing, gla from the starter sheet
    deal = arv_deal()
    deal["area_sales"] = []
    rt4, _ = build_rate_table(deal, EFF, max_months=6)
    assert rt4.get("time") is None
    assert rt4.get("gla").source == "starter_sheet"


def test_starter_rows_validation():
    rates, problems = rates_from_rows([
        {"line": "gla", "value": None, "unit": "usd_per_sf"},
        {"line": "bath_full", "value": 1.0, "unit": "usd_per_sf"},
        {"line": "time", "value": 1.0, "unit": "pct_per_month"},
        {"line": "pool", "value": 1.0, "unit": "usd"},
        {"line": "garage_stall", "value": "x", "unit": "usd"},
        {"line": "bath_half", "value": 2.0, "unit": "usd"},
    ])
    assert [r.line for r in rates] == ["bath_half"]
    assert len(problems) == 4


def test_starter_template_has_no_values(monkeypatch):
    monkeypatch.delenv("COMPING_RATES_FILE", raising=False)
    sheet = load_starter_sheet()
    assert sheet["source"] == str(DEFAULT_RATES_FILE) and not sheet["problems"]
    lines = [r["line"] for r in sheet["rows"]]
    assert sorted(lines) == sorted(STARTER_LINES)
    assert all(r["value"] is None for r in sheet["rows"])
    assert sheet["settings"].get("gla_threshold_sf") is None
    assert missing_starter_lines(sheet["rows"]) == STARTER_LINES


def test_env_rates_file_override(tmp_path, monkeypatch, store):
    f = tmp_path / "rates.yaml"
    f.write_text(yaml.safe_dump({"rates": TRUE_RATE_ROWS}))
    monkeypatch.setenv("COMPING_RATES_FILE", str(f))
    deal = arv_deal()
    deal.pop("rates")
    out = run_deal(deal, store, rater=FakeRater())
    assert out["arv"] is not None
    assert any(r["source"] == "starter_sheet" for r in out["rates_used"])


# ------------------------------------------------------------------ ranking

def test_rank_and_select_brackets():
    deal = arv_deal(rated=True)
    subj = Subject.from_dict(deal["subject"])
    comps = [Comp.from_dict(c) for c in deal["candidates"][:6]]
    ranked = rank(comps, subj, "arv", EFF)
    assert [s for _, s in ranked] == sorted([s for _, s in ranked], reverse=True)
    used, notes = select_used(ranked, subj, "arv")
    assert 3 <= len(used) <= 6
    glas = [c.characteristics.gla_sf for c in used]
    assert min(glas) < 1500 < max(glas)


# ------------------------------------------------------------------ review

def test_review_export_and_apply(store):
    deal = arv_deal()
    out = run_deal(deal, store, rater=FakeRater())
    assert out["status"] == "needs_review"
    html_path, yaml_path = export_review(out["run_id"], store)
    page = open(html_path).read()
    assert "c01" in page and "<img" in page
    data = yaml.safe_load(open(yaml_path))
    used_ids = {c["comp_id"] for c in out["arv"]["comps"]}
    assert {e["comp_id"] for e in data["reviews"]} == used_ids
    for e in data["reviews"]:
        e["decision"] = "confirm"
    first = data["reviews"][0]
    first.update(decision="change", condition_rating="C5", reason="photos show deferred maintenance")
    bad = dict(data["reviews"][1], decision="change", condition_rating="C9", reason="x")
    data["reviews"].append(bad)
    with open(yaml_path, "w") as fh:
        yaml.safe_dump(data, fh)
    res = apply_review(yaml_path, store)
    assert len(res["errors"]) == 1
    assert store.get_rating(first["comp_id"], "default")["rating_status"] == "human_changed"
    assert store.get_rating(first["comp_id"], "default")["reviewer_reason"]
    assert store.get_run(out["run_id"])["reviewer_notes"]
    # the human rating wins on the next run: C5 is two steps from the C3 target
    deal["require_review"] = False
    again = run_deal(deal, store, rater=FakeRater())
    cands = {c["comp_id"]: c for c in again["candidates"]}
    assert cands[first["comp_id"]]["status"] == "support_only"


# ------------------------------------------------------------------ per-deal derived rates (KB 8.9)

from _synth import MULT_PCT_ROWS, MULT_TRUE, MULT_TRUE_ARV, MULT_TRUE_ASIS, mult_deal

PROPERTY_LINES = ("gla", "bath_full", "bath_half", "bsmt_finish", "garage_stall")


def test_derived_rates_end_to_end_without_starter_sheet(store):
    deal = mult_deal()
    out = run_deal(deal, store)
    assert out["status"] == "complete", out["escalation_reasons"]
    assert out["arv"]["point"] == pytest.approx(MULT_TRUE_ARV, rel=0.05)
    assert out["market_as_is"]["point"] == pytest.approx(MULT_TRUE_ASIS, rel=0.06)
    rates = {r["line"]: r for r in out["rates_used"]}
    for ln in ("gla", "bath_full", "garage_stall", "bsmt_finish", "cond:C5->C4"):
        r = rates[ln]
        assert (r["source"], r["level"], r["is_fallback"]) == ("derived", "local", False), ln
        assert 388 <= r["n"] <= 400 and "t=" in r["basis"] and "price level" in r["basis"]
    assert rates["bath_full"]["effect"]["pct"] == pytest.approx(MULT_TRUE["bath_full"], abs=2.0)
    assert rates["cond:C4->C3"]["effect"]["pct"] == pytest.approx(MULT_TRUE["condition"], abs=2.5)
    # every condition step carries the same derived per-step dollars
    assert len({rates[f"cond:C{i}->C{i - 1}"]["value"] for i in range(6, 1, -1)}) == 1
    assert not any(g.startswith("R20") for g in out["grade_reasons"])
    # memo shows the percent effect and the dollar figure it became
    memo = out["memo_markdown"]
    sect = memo[memo.index("## Rates used"):]
    assert "%/bath" in sect and "%/stall" in sect and "elasticity" in sect
    bf = rates["bath_full"]
    assert f"${bf['value']:,.0f}" in sect
    # the price level used is recorded
    info = store.get_run(out["run_id"])["rates_used"]["info"]
    assert info["price_level"]["basis"] == "subject_gla_band"
    assert info["price_level"]["n"] >= 10


def test_thin_area_sample_falls_back_to_starter_and_caps_grade(store):
    deal = mult_deal(rates=MULT_PCT_ROWS)
    deal["area_sales"] = deal["area_sales"][:25]
    out = run_deal(deal, store)
    # round 4: the grade-honesty rule may cap this thin case at D (one comp
    # carrying most of the weight); the run still values the house
    assert out["status"] in ("complete", "needs_review", "needs_human"), out["escalation_reasons"]
    assert out["arv"] is not None and out["market_as_is"] is not None
    rates = {r["line"]: r for r in out["rates_used"]}
    for ln in PROPERTY_LINES:
        r = rates[ln]
        assert r["source"] == "starter_sheet" and r["is_fallback"], ln
        assert r["unit"] in ("usd", "usd_per_sf")             # converted to dollars
        assert "% of value" in r["basis"] and "price level" in r["basis"]
    assert any(g.startswith("R20") for g in out["grade_reasons"])
    assert out["confidence"] in ("B", "C", "D")
    info = store.get_run(out["run_id"])["rates_used"]["info"]
    assert "min_n=" in info["lines"]["bath_full"]["why_not_derived"]
    assert info["price_level"]["basis"] in ("subject_gla_band", "whole_sample")
    assert info["price_level"]["note"]                        # which one was used, recorded


def test_no_usable_rate_and_no_starter_value_needs_human(store):
    deal = mult_deal()
    deal["area_sales"] = deal["area_sales"][:25]
    out = run_deal(deal, store)
    assert out["status"] == "needs_human"
    gla = [r for r in out["escalation_reasons"] if "missing rate 'gla'" in r]
    assert gla and "min_n=30" in gla[0] and "no starter sheet value" in gla[0]


def test_wrong_sign_line_falls_back_through_the_gate():
    deal = mult_deal()
    from _synth import mult_area_sales
    import random as _r
    deal["area_sales"] = mult_area_sales(_r.Random(3), 600, effects={"bath_half": -8.0})
    rt, info = build_rate_table(deal, EFF, max_months=6)
    assert rt.get("bath_half") is None                         # no starter row: missing
    assert "wrong sign" in info["lines"]["bath_half"]["why_not_derived"]
    assert info["lines"]["bath_half"]["source"] == "missing"
    assert rt.get("bath_full").source == "derived"


def test_pct_of_value_rows_and_condition_step_override():
    rows = [{"line": "bath_full", "value": 4.0, "unit": "pct_of_value", "basis": "x"},
            {"line": "gla", "value": 0.05, "unit": "pct_of_value", "basis": "x"},
            {"line": "cond:C5->C4", "value": 30000, "unit": "usd", "basis": "flip pairs"}]
    deal = mult_deal(rates=rows)
    thin = dict(deal, area_sales=deal["area_sales"][:25])
    rt, info = build_rate_table(thin, EFF, max_months=6)
    level = info["price_level"]["price_level"]
    bf, g = rt.get("bath_full"), rt.get("gla")
    assert (bf.unit, bf.is_fallback) == ("usd", True)
    assert bf.value == pytest.approx(0.04 * level)
    assert g.unit == "usd_per_sf" and g.value == pytest.approx(0.0005 * level)
    assert f"{level:,.0f}" in bf.basis
    # full sample: condition derived for every step except the one the sheet gives
    rt2, info2 = build_rate_table(deal, EFF, max_months=6)
    steps = info2["lines"]["condition"]["steps"]
    assert steps["cond:C5->C4"] == "starter_sheet"
    assert {steps[s] for s in steps if s != "cond:C5->C4"} == {"derived"}
    assert rt2.get("cond:C5->C4").value == 30000
    d = rt2.get("cond:C4->C3")
    assert d.source == "derived" and d.unit == "usd"
    assert d.value == pytest.approx(info2["lines"]["condition"]["pct"] / 100
                                    * info2["price_level"]["price_level"])
    # a percent row with no area sales at all cannot be converted: missing, with a problem
    rt3, info3 = build_rate_table(dict(deal, area_sales=[]), EFF, max_months=6)
    assert rt3.get("bath_full") is None
    assert any("no price level" in p for p in info3["problems"])


def test_trim_reported_on_derived_rates():
    from _synth import MULT_TREND, mult_area_sales
    import random as _r
    from comping.pipeline.rates_gate import build_rate_table
    from datetime import date as _d
    sales = mult_area_sales(_r.Random(3), 300)
    for s in sales[:5]:
        s["price"] *= 0.4
    d = {"subject": {"address": "x", "characteristics": {"gla_sf": 1500}}, "premise": "as_is",
         "area_sales": sales}
    rt, info = build_rate_table(d, _d(2026, 12, 5), max_months=12)
    tr = info["features"]["trim"]
    assert tr["applied"] and tr["n_trimmed"] >= 5
    derived = [r for r in rt.rates if r.source == "derived" and r.line != "time"]
    assert derived and all("residual trim" in r.basis for r in derived)


def test_area_sale_rejects_logged_in_run(store):
    from _synth import asis_deal
    from comping.pipeline.run import run_deal
    d = asis_deal()
    d["area_sales_rejected"] = [
        {"property_id": "1", "sale_date": "2016-09-08", "reason": "sale date outside the pull window"},
        {"property_id": "2", "sale_date": "2026-05-01", "reason": "more than one residential unit (2)"},
        {"property_id": "3", "sale_date": "2026-04-01", "reason": "more than one residential unit (24)"}]
    out = run_deal(d, store, rate=False)
    assert out["area_sales_rejected"] == {"n": 3, "by_reason": {
        "sale date outside the pull window": 1, "more than one residential unit": 2}}
    assert any(n.startswith("area sales left out at intake: 3") for n in out["notes"])
    assert "area sales left out at intake: 3" in out["memo_markdown"]
    assert store.get_run(out["run_id"])["market_memo"]["area_sales_rejected"]["n"] == 3


def test_intake_candidate_rejects_listed(store):
    from _synth import asis_deal
    from comping.pipeline.run import run_deal
    d = asis_deal()
    d["candidates_rejected"] = [{"comp_id": "ps9-2026-01-01",
                                 "reason": "not single-family (Condominium (Residential))"}]
    out = run_deal(d, store, rate=False)
    rej = [c for c in out["candidates"] if c["comp_id"] == "ps9-2026-01-01"]
    assert rej and rej[0]["status"] == "rejected" and "Condominium" in rej[0]["reason"]


# ------------------------------------------------------------ provisional (no photos)

def _text_rated(deal, source="listing_text"):
    """Candidates lose their photo ratings; the deal carries fallback ratings at
    the true condition instead (as condition_fallback would give)."""
    from pathlib import Path
    fb = {}
    for c in deal["candidates"]:
        cond = c.get("condition") or Path(c["photo_paths"][0]).stem.split("_")[1]
        c["condition"], c["condition_confidence"], c["photo_paths"] = None, "none", []
        fb[c["comp_id"]] = {"condition": cond, "source": source, "confidence": "low",
                            "evidence": ['"test phrase"']}
    deal["condition_fallbacks"] = fb
    return deal


def test_provisional_run_with_listing_text_ratings(store):
    deal = _text_rated(mult_deal())
    out = run_deal(deal, store, rate=False)
    assert out["arv"] is not None, out["escalation_reasons"]
    assert out["status"] == "needs_review"
    assert out["provisional"]["fallback_ratings"]
    assert out["confidence"] in ("C", "D")
    a = out["arv"]
    assert a["low"] <= a["point"] * 0.92 + 1000 and a["high"] >= a["point"] * 1.08 - 1000
    assert out["arv"]["point"] == pytest.approx(MULT_TRUE_ARV, rel=0.08)
    assert out["memo_markdown"].startswith("# PROVISIONAL")
    assert "Provisional condition ratings" in out["memo_markdown"]
    assert any(c["rating_status"] == "listing_text" for c in a["comps"])


def test_assessor_prior_only_is_support_only_for_arv(store):
    deal = _text_rated(mult_deal(), source="assessor_prior")
    out = run_deal(deal, store, rate=False)
    assert out["arv"] is None
    reasons = [c["reason"] or "" for c in out["candidates"]]
    assert any("assessor prior only" in r for r in reasons)


def test_photo_path_untouched_when_ratings_exist(store):
    out = run_deal(mult_deal(), store)
    assert "provisional" not in out


def test_skip_lines_leave_difference_unadjusted():
    from comping.compute import build_row
    from comping.models import Rate, RateTable
    deal = arv_deal()
    c = Comp.from_dict(deal["candidates"][0])
    s = Subject.from_dict(deal["subject"])
    s.post_rehab.baths_full = (c.characteristics.baths_full or 0) + 1
    c.condition = s.target_condition
    rt = RateTable(rates=[Rate(line="time", value=0.0, unit="pct_per_month"),
                          Rate(line="gla", value=50.0, unit="usd_per_sf"),
                          Rate(line="bath_half", value=5000.0, unit="usd"),
                          Rate(line="bsmt_finish", value=20.0, unit="usd_per_sf"),
                          Rate(line="garage_stall", value=10000.0, unit="usd")])
    row = build_row(c, s, "arv", EFF, rt)
    assert "bath_full" in row.missing_rates
    row2 = build_row(c, s, "arv", EFF, rt, skip_lines={"bath_full"})
    assert "bath_full" not in row2.missing_rates
    assert any(u.startswith("bath_full +1") for u in row2.unadjusted)


def test_rare_type_subject_other_type_comps_are_context_only(store):
    # zero-lot-line subject, one same-type comp, the rest detached, no attachment
    # in the area sales (so no measured rate): detached comps are support only and
    # the run stops at R1 instead of blending them in.
    deal = arv_deal()
    deal["subject"]["characteristics"]["attachment"] = "zero_lot_line"
    if deal["subject"].get("post_rehab"):
        deal["subject"]["post_rehab"]["attachment"] = "zero_lot_line"
    for i, c in enumerate(deal["candidates"]):
        c["characteristics"]["attachment"] = "zero_lot_line" if i == 0 else "detached"
    out = run_deal(deal, store, rater=FakeRater())
    assert out["arv"] is None and "R1" in (out["arv_reason"] or "")
    ctx = [c for c in out["candidates"] if "no measured attachment rate" in (c.get("reason") or "")]
    assert len(ctx) >= 3


def test_intake_rejects_keep_their_address(store):
    deal = arv_deal()
    deal["candidates_rejected"] = [{"comp_id": "ps9-2026-01-01", "address": "9 Elm St, X, WI",
                                    "reason": "not single-family (Condominium)"}]
    out = run_deal(deal, store, rater=FakeRater())
    r = next(c for c in out["candidates"] if c["comp_id"] == "ps9-2026-01-01")
    assert r["address"] == "9 Elm St, X, WI" and r["reason"].startswith("intake:")
