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
