"""Attachment type (detached / zero lot line / condo): classifier, screening,
ranking, the attached rate and the grid line. No network."""
import random
from datetime import date

from _synth import EFF as SYN_EFF, MULT_TREND, mult_area_sales
from comping.attachment import classify, text_hit
from comping.compute import build_row, feature_rates
from comping.models import Characteristics, Comp, Rate, RateTable, Subject
from comping.pipeline.rank import rank
from comping.pipeline.screen import screen

SFR = {"landUse": "Single Family Residential"}


# ------------------------------------------------------------- classifier

def test_listing_phrases():
    for t in ("Well kept zero lot line ranch", "zero-lot-line home", "Twin home on a quiet street",
              "half duplex with 2 car garage", "side-by-side duplex unit", "ranch side by side"):
        assert text_hit(t), t
    for t in ("side by side refrigerator", "side-by-side washer and dryer", "3 bed ranch",
              "lot line survey available"):
        assert text_hit(t) is None, t


def test_condo_signals():
    assert classify({"landUse": "Condominium (Residential)"})[0] == "condo"
    assert classify({**SFR, "subdivision": "ALEXANDRA NO. 4, A CONDO"})[0] == "condo"
    assert classify({**SFR, "address": {"unitNumber": "2"}})[0] == "condo"
    assert classify(None, {**SFR, "legalDescription": "UNIT 2 BLDG 1 FIELDCREST"})[0] == "condo"


def test_listing_text_beats_parcel():
    t, src, ev = classify(None, {**SFR, "details": "Newly painted zero lot line ranch home"})
    assert (t, src) == ("zero_lot_line", "listing remarks") and "zero lot line" in ev


def test_assessor_neighbourhood_condo_on_sfr_parcel_is_zll():
    rec = {"found": True, "neighborhood": "34 Rendon Condo - Elkhorn"}
    assert classify(SFR, None, rec)[:2] == ("zero_lot_line", "assessor neighbourhood")
    # a real condo land use still wins
    assert classify({"landUse": "Condominium"}, None, rec)[0] == "condo"
    # a not-found record is ignored
    assert classify(SFR, None, {"found": False, "neighborhood": "x Condo"})[0] == "detached"


def test_split_parcel_needs_small_newer_lot():
    det = {**SFR, "legalDescription": "S 1/2 LOT 14 NICHOLS SUB", "lotSquareFeet": 5532}
    assert classify(None, det, year_built=1993)[:2] == ("zero_lot_line", "parcel pattern (weak)")
    assert classify(None, det, year_built=1925)[0] == "detached"           # old town lot
    assert classify(None, {**det, "lotSquareFeet": 10890}, year_built=1993)[0] == "detached"
    row = {**SFR, "apn": "YN1   00008A", "lotSquareFeet": 6534}
    assert classify(row, year_built=1994)[0] == "zero_lot_line"
    assert classify({**SFR, "apn": "YN1 00008", "lotSquareFeet": 6534},
                    year_built=1994)[0] == "detached"                       # no split, size alone


def test_style_and_unknown():
    assert classify(SFR, None, {"style": "Duplex - side by side"})[0] == "zero_lot_line"
    assert classify({}, {})[0] == "unknown"


# --------------------------------------------------------- screening / rank

def _subj(att):
    return Subject(address="1 Main", characteristics=Characteristics(
        gla_sf=1300, baths_full=2, baths_half=0, bsmt_finished_sf=0, garage_stalls=2,
        attachment=att), condition="C3")


def _comp(i, att, price=300000.0):
    return Comp(comp_id=f"c{i}", source_ids={"propstream_id": str(i)}, address=f"{i} St",
                sale_price=price, closing_date=date(2026, 5, 1), sale_type="arms_length",
                condition="C3", condition_confidence="photos", distance_mi=0.3,
                characteristics=Characteristics(gla_sf=1300, baths_full=2, baths_half=0,
                                                bsmt_finished_sf=0, garage_stalls=2,
                                                attachment=att),
                verification_log=["x"])


def test_condo_rejected_for_house_subject():
    out = screen([_comp(1, "condo")], _subj("zero_lot_line"), "as_is", SYN_EFF)
    assert out[0][1] == "rejected" and "condominium" in out[0][2]


def test_detached_support_only_when_three_same_type():
    comps = [_comp(i, "zero_lot_line") for i in range(3)] + [_comp(9, "detached")]
    st = {c.comp_id: (s, r) for c, s, r in screen(comps, _subj("zero_lot_line"), "as_is", SYN_EFF)}
    assert st["c9"][0] == "support_only" and "attachment detached" in st["c9"][1]
    assert all(st[f"c{i}"][0] == "used" for i in range(3))


def test_detached_stay_eligible_when_fewer_than_three_same_type():
    comps = [_comp(1, "zero_lot_line"), _comp(7, "detached"), _comp(8, "detached")]
    subj = _subj("zero_lot_line")
    out = screen(comps, subj, "as_is", SYN_EFF)
    assert all(s == "used" for _, s, _ in out)
    ranked = rank([c for c, _, _ in out], subj, "as_is", SYN_EFF)
    assert ranked[0][0].comp_id == "c1"           # same type first


# ---------------------------------------------------------------- grid line

def _rt(extra=()):
    return RateTable(rates=[Rate(line="time", value=0.0, unit="pct_per_month")] + list(extra))


def test_grid_unadjusted_without_rate():
    row = build_row(_comp(7, "detached"), _subj("zero_lot_line"), "as_is", SYN_EFF, _rt())
    assert row.adjusted == 300000 and not row.missing_rates
    assert row.unadjusted and row.unadjusted[0].startswith("attached +1")


def test_grid_applies_measured_rate():
    rt = _rt([Rate(line="attached", value=-20000.0, unit="usd")])
    row = build_row(_comp(7, "detached"), _subj("zero_lot_line"), "as_is", SYN_EFF, rt)
    assert row.adjusted == 280000 and not row.unadjusted
    # same type, unknown or condo: no line
    for att in ("zero_lot_line", None, "unknown"):
        r = build_row(_comp(1, att), _subj("zero_lot_line"), "as_is", SYN_EFF, rt)
        assert r.adjusted == 300000 and not r.unadjusted


# --------------------------------------------------------------- the rate

def _sales(share, effect_pct, n=600, seed=4):
    rng = random.Random(seed)
    out = mult_area_sales(rng, n)
    for s in out:
        if rng.random() < share:
            s["attachment"] = "zero_lot_line"
            s["price"] = round(s["price"] * (1 + effect_pct / 100.0), -2)
        else:
            s["attachment"] = "detached"
    return out


def test_attached_rate_recovered():
    res = feature_rates(_sales(0.2, -8.0), effective_date=SYN_EFF,
                        time_rate_pct_per_month=MULT_TREND)
    L = res["lines"]["attached"]
    assert L["usable"], L["reason"]
    assert abs(L["pct"] - (-8.0)) < 2.0 and L["t_stat"] < -2
    assert L["value_usd"] < 0 and L["n_group"]["with"] > 50


def test_attached_rate_needs_both_groups():
    res = feature_rates(_sales(0.006, -8.0), effective_date=SYN_EFF,
                        time_rate_pct_per_month=MULT_TREND)
    L = res["lines"]["attached"]
    assert not L["usable"] and "sales on one side" in L["reason"]


def test_thin_attached_kept_out_of_main_model():
    sales = _sales(0.006, -8.0)
    plain = [{k: v for k, v in s.items() if k != "attachment"} for s in sales]
    a = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    b = feature_rates(plain, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    assert "attached" not in a["regressors"]
    assert a["lines"]["gla"]["coef"] == b["lines"]["gla"]["coef"]
    assert a["lines"]["attached"].get("diagnostic") and "side fit" in a["lines"]["attached"]["reason"]


# ------------------------------------------------- rare type: 24-month window

def _old(i, att, months_ago):
    from datetime import timedelta
    c = _comp(i, att)
    c.closing_date = SYN_EFF - timedelta(days=int(months_ago * 30.44))
    return c


def test_rare_type_widens_same_type_window_only():
    subj = _subj("zero_lot_line")
    comps = [_comp(1, "zero_lot_line"), _old(2, "zero_lot_line", 17), _old(3, "zero_lot_line", 19),
             _old(4, "detached", 17), _old(5, "zero_lot_line", 26)]
    st = {c.comp_id: (s, r) for c, s, r in screen(comps, subj, "as_is", SYN_EFF)}
    assert st["c1"][0] == st["c2"][0] == st["c3"][0] == "used"
    assert st["c4"][0] == "support_only" and "(> 12)" in st["c4"][1]    # other type: 12 months
    assert st["c5"][0] == "rejected"                                    # > 24 months


def test_common_type_keeps_12_months():
    subj = _subj("zero_lot_line")
    comps = [_comp(i, "zero_lot_line") for i in range(3)] + [_old(7, "zero_lot_line", 17)]
    st = {c.comp_id: s for c, s, _ in screen(comps, subj, "as_is", SYN_EFF)}
    assert st["c7"] == "support_only"


def test_condo_twin_is_support_with_reason():
    c = _comp(1, "condo")
    c.characteristics.condo_twin = True
    out = screen([c], _subj("zero_lot_line"), "as_is", SYN_EFF)
    assert out[0][1] == "support_only" and "condo-platted twin home" in out[0][2]
    assert screen([c], _subj("detached"), "as_is", SYN_EFF)[0][1] == "rejected"


def test_condo_twin_classified():
    t, src, ev = classify({"landUse": "Condominium (Residential)", "lotSquareFeet": 5489,
                           "subdivision": "SANDY LANE CONDO"})
    assert t == "condo" and "condo-platted twin home" in src
    t, src, _ = classify({"landUse": "Condominium (Residential)", "lotSquareFeet": 65091,
                          "address": {"unitNumber": "2"}})
    assert t == "condo" and "twin" not in src


def test_old_untimed_comp_weight_reduced():
    from comping.compute.reconcile import weights
    rt = _rt()
    subj = _subj("zero_lot_line")
    new, old = _comp(1, "zero_lot_line"), _old(2, "zero_lot_line", 18)
    rows = [build_row(c, subj, "as_is", SYN_EFF, rt) for c in (new, old)]
    w, why = weights(rows, [new, old])
    assert w["c1"] > w["c2"] and "x0.75" in why["c2"] and "x0.75" not in why["c1"]


def test_row_candidates_for_rare_type_and_assessor_confirms_price():
    from comping.propstream.mapper import _row_candidates
    def row(pid, apn, lot, price, use="Single Family Residential"):
        return {"id": int(pid), "propertyId": int(pid), "apn": apn, "landUse": use,
                "lotSquareFeet": lot, "lastSaleAmount": price,
                "lastSaleDate": 1752969600000,           # 2025-07-20
                "address": {"streetAddress": f"{pid} Main St", "cityName": "Elkhorn",
                            "stateCode": "WI", "zip": "53121"}}
    cap = {"details": {}, "comparables": [{"body": {}, "rows": [
        row("11", "YRE 00028", 5881, 307000), row("12", "YD 00052", 10890, 250000),
        row("13", "YSLC 00001", 5489, 274900, "Condominium (Residential)")]}]}
    rec = {"found": True, "neighborhood": "34 Rendon Condo - Elkhorn", "year_built": 1994,
           "sales": [{"date": "2025-07-20", "price": 307000.0, "validity": "valid",
                      "document": "1115212", "conveyance": "W/C D"}]}
    subj = _subj("zero_lot_line")
    out = {c.source_ids["propstream_id"]: c for c in _row_candidates(cap, "99", subj,
                                                                       "zero_lot_line", {"11": rec})}
    assert set(out) == {"11", "13"}                       # detached row left out
    assert out["11"].characteristics.attachment == "zero_lot_line"
    assert out["11"].unresolved_issue is None             # assessor confirmed the price
    assert out["13"].characteristics.condo_twin
    assert _row_candidates(cap, "99", subj, "detached", {}) == []


def test_attachment_study_with_town_indicators():
    # town B is 20% dearer and holds most twin homes: without town indicators the
    # twin effect is biased up; with them it is recovered
    rng = random.Random(9)
    sales = mult_area_sales(rng, 900)
    for s in sales:
        b = rng.random() < 0.5
        s["town"] = "B" if b else "A"
        zll = rng.random() < (0.35 if b else 0.03)
        s["attachment"] = "zero_lot_line" if zll else "detached"
        s["price"] = round(s["price"] * (1.2 if b else 1.0) * (0.92 if zll else 1.0), -2)
    plain = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    grp = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND,
                        group_field="town")
    assert abs(grp["lines"]["attached"]["pct"] - (-8.0)) < 2.5
    assert plain["lines"]["attached"]["pct"] > grp["lines"]["attached"]["pct"] + 4
    assert "grp:town=A" in grp["regressors"]


def test_twin_pull_plan_and_targets():
    from pathlib import Path
    from comping.propstream.runner import load_anchors, twin_targets
    plan = load_anchors(Path(__file__).resolve().parents[1] / "pulls" / "twins-elkhorn.yaml")
    assert plan["months"] == 24 and len(plan["anchors"]) >= 5
    def row(pid, apn, lot, price, use="Single Family Residential", yb=1994):
        return {"id": int(pid), "propertyId": int(pid), "apn": apn, "landUse": use,
                "lotSquareFeet": lot, "lastSaleAmount": price, "yearBuilt": yb,
                "lastSaleDate": 1752969600000, "mlsListingStatus": "SOLD",
                "address": {"streetAddress": f"{pid} Main"}}
    rows = [row(1, "YN1 00006A", 6534, 300000), row(2, "YD 00052", 10890, 300000),
            row(3, "YSLC 00001", 5489, 275000, "Condominium (Residential)"),
            row(4, "YN1 00002A", 5532, 146000)]
    got = [r["id"] for r in twin_targets(rows, (200000, 400000), 10)]
    assert sorted(got) == [1, 3]
