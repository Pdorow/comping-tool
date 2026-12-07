"""Rate derivation tests on synthetic data with known true rates."""
import math
from datetime import date, timedelta

import numpy as np
import pytest

from comping.compute import (gla_fallback, gla_rate, monthly_medians,
                             months_between, should_time_adjust, time_trend)

EFF = date(2026, 12, 1)
CONDS = ["C1", "C2", "C3", "C4", "C5", "C6"]


def trend_sales(n=200, rate_pct=0.5, window_days=540, noise=0.0, seed=1):
    rng = np.random.RandomState(seed)
    b = math.log(1 + rate_pct / 100)
    out = []
    for _ in range(n):
        d = EFF - timedelta(days=int(rng.randint(0, window_days)))
        t = -months_between(d, EFF)
        gla = float(rng.uniform(1000, 2500))
        ppsf = 200 * math.exp(b * t + rng.normal(0, noise)) if noise else 200 * math.exp(b * t)
        out.append({"date": d, "price": ppsf * gla, "gla_sf": gla})
    return out


# ------------------------------------------------------------ time trend

def test_time_trend_exact_recovery():
    res = time_trend(trend_sales(rate_pct=0.5), EFF)
    assert res["rate_pct_per_month"] == pytest.approx(0.5, abs=1e-9)
    assert res["usable"] is True
    assert res["n"] == 200


def test_time_trend_with_noise_and_falling_market():
    res = time_trend(trend_sales(rate_pct=0.4, noise=0.05, seed=7), EFF)
    assert res["rate_pct_per_month"] == pytest.approx(0.4, abs=0.1)
    assert res["std_err"] > 0 and res["t_stat"] > 3
    down = time_trend(trend_sales(rate_pct=-0.3, noise=0.03, seed=3), EFF)
    assert down["rate_pct_per_month"] == pytest.approx(-0.3, abs=0.1)


def test_time_trend_window_and_min_n():
    sales = trend_sales(n=200)
    # an old sale outside the window and a sale after the effective date are ignored
    sales.append({"date": EFF - timedelta(days=900), "price": 1.0, "gla_sf": 1000})
    sales.append({"date": EFF + timedelta(days=10), "price": 1e9, "gla_sf": 1000})
    res = time_trend(sales, EFF)
    assert res["n"] == 200
    assert res["rate_pct_per_month"] == pytest.approx(0.5, abs=1e-9)
    few = time_trend(trend_sales(n=10), EFF, min_n=20)
    assert few["usable"] is False and "min_n" in few["note"]


def test_time_trend_seasonality_note_and_degenerate():
    short = time_trend(trend_sales(n=100, window_days=200), EFF, window_months=8)
    assert "seasonality" in short["note"]
    same_day = [{"date": EFF, "price": 300000, "gla_sf": 1500}] * 30
    res = time_trend(same_day, EFF)
    assert res["usable"] is False and res["rate_pct_per_month"] is None


# ------------------------------------------------------------ GLA rate

TRUE = {"gla": 90.0, "bsmt": 25.0, "bath": 8000.0, "garage": 7000.0, "cond": -15000.0}


def gla_sales(n=150, time_rate=0.0, noise=0.0, seed=2, bath_effect=TRUE["bath"],
              bsmt_share=1.0):
    rng = np.random.RandomState(seed)
    out = []
    for i in range(n):
        d = EFF - timedelta(days=int(rng.randint(0, 365)))
        gla = float(rng.uniform(1000, 2400))
        bsmt = float(rng.choice([0, 300, 600, 900]))
        baths = int(rng.randint(1, 4))
        garage = int(rng.randint(0, 4))
        cond = int(rng.randint(2, 6))          # C2..C5
        true_price = (40000 + TRUE["gla"] * gla + TRUE["bsmt"] * bsmt + bath_effect * baths
                      + TRUE["garage"] * garage + TRUE["cond"] * (cond - 3)
                      + rng.normal(0, noise))
        observed = true_price / (1 + time_rate / 100 * months_between(d, EFF))
        row = {"date": d.isoformat(), "price": observed, "gla_sf": gla,
               "baths_full": baths, "garage_stalls": garage, "condition": CONDS[cond - 1]}
        if rng.uniform() < bsmt_share:
            row["bsmt_finished_sf"] = bsmt
        out.append(row)
    return out


def test_gla_rate_exact_recovery_with_time_adjustment():
    res = gla_rate(gla_sales(time_rate=0.5), time_rate_pct_per_month=0.5, effective_date=EFF)
    assert res["rate_usd_per_sf"] == pytest.approx(TRUE["gla"], abs=1e-6)
    assert set(res["controls"]) == {"bsmt_finished_sf", "baths_full", "garage_stalls", "condition"}
    assert res["usable"] is True
    assert 0 < res["ratio_to_avg"] < 1
    assert res["n"] == 150


def test_gla_rate_with_noise():
    res = gla_rate(gla_sales(noise=8000, seed=11))
    assert res["rate_usd_per_sf"] == pytest.approx(TRUE["gla"], abs=6)
    assert res["std_err"] > 0
    assert res["usable"] is True


def test_gla_rate_needs_effective_date_to_time_adjust():
    with pytest.raises(ValueError):
        gla_rate(gla_sales(), time_rate_pct_per_month=0.5)


def test_gla_rate_sparse_control_excluded():
    res = gla_rate(gla_sales(bsmt_share=0.5, noise=3000))
    assert "bsmt_finished_sf" not in res["controls"]
    assert res["n"] == 150


def test_gla_rate_drops_wrong_sign_control():
    res = gla_rate(gla_sales(bath_effect=-12000, noise=2000, seed=5))
    assert "baths_full" not in res["controls"]
    assert "baths_full" in res["note"]
    assert res["rate_usd_per_sf"] == pytest.approx(TRUE["gla"], abs=10)


def test_guardrail_rejects_negative_gla_coefficient():
    rng = np.random.RandomState(4)
    sales = []
    for _ in range(60):
        gla = float(rng.uniform(1000, 2400))
        sales.append({"price": 500000 - 80 * gla + rng.normal(0, 5000), "gla_sf": gla})
    res = gla_rate(sales)
    assert res["rate_usd_per_sf"] < 0
    assert res["usable"] is False and "not positive" in res["note"]


def test_guardrail_rejects_rate_above_average_ppsf():
    rng = np.random.RandomState(6)
    sales = []
    for _ in range(60):
        gla = float(rng.uniform(1000, 2000))
        sales.append({"price": -150000 + 300 * gla + rng.normal(0, 2000), "gla_sf": gla})
    res = gla_rate(sales)
    assert res["rate_usd_per_sf"] > res["median_ppsf"]
    assert res["usable"] is False and "median $/sf" in res["note"]


def test_gla_rate_min_n():
    res = gla_rate(gla_sales(n=12), min_n=15)
    assert res["usable"] is False and "min_n" in res["note"]


# ------------------------------------------------------------ medians, fallback, R7

def test_monthly_medians():
    sales = [{"date": "2026-01-05", "price": 200000, "gla_sf": 1000},
             {"date": date(2026, 1, 20), "price": 300000, "gla_sf": 1500},
             {"date": "2026-01-25", "price": 400000, "gla_sf": None},
             {"date": "2026-02-01", "price": 250000, "gla_sf": 1250},
             {"date": None, "price": 1, "gla_sf": 1}]
    m = monthly_medians(sales)
    assert list(m) == ["2026-01", "2026-02"]
    assert m["2026-01"] == {"n": 3, "median_price": 300000, "median_ppsf": 200.0}
    assert m["2026-02"]["median_ppsf"] == 200.0


def test_gla_fallback():
    fb = gla_fallback(median_price=300000, median_gla=1500, site_value=60000,
                      fixed_allowance=60000)
    assert fb["ceiling"] == pytest.approx(120.0)
    assert fb["half_ceiling"] == pytest.approx(60.0)
    assert fb["ceiling"] < fb["median_ppsf"]
    assert gla_fallback(100000, 1000, 80000, 40000)["usable"] is False
    with pytest.raises(ValueError):
        gla_fallback(100000, 0, 1, 1)


def test_should_time_adjust_r7():
    assert should_time_adjust(0.25, 4) is True       # exactly 1%
    assert should_time_adjust(0.1, 6) is False
    assert should_time_adjust(-0.2, 6) is True       # falling market counts too
    assert should_time_adjust(0.0, 12) is False


# ------------------------------------------------------------ per-deal feature rates (KB 8.9)

import random

from _synth import EFF as SYN_EFF, MULT_TREND, MULT_TRUE, mult_area_sales
from comping.compute import feature_rates, subject_price_level, time_adjusted_sales


def _fr(n=1500, seed=21, noise=0.08, **kw):
    sales = mult_area_sales(random.Random(seed), n, noise=noise, **kw)
    return sales, feature_rates(sales, effective_date=SYN_EFF,
                                time_rate_pct_per_month=MULT_TREND)


def test_feature_rates_recover_multiplicative_truth():
    sales, res = _fr()
    L = res["lines"]
    # ~1% of normal noise lies beyond 2.5 MAD: trimmed once, well under the 10% cap
    assert res["trim"]["applied"] and 0 < res["trim"]["n_trimmed"] <= 0.03 * 1500
    assert res["n"] == 1500 - res["trim"]["n_trimmed"] and not res["dropped"]
    assert L["gla"]["elasticity"] == pytest.approx(MULT_TRUE["gla_elasticity"], abs=0.04)
    assert L["bath_full"]["pct"] == pytest.approx(MULT_TRUE["bath_full"], abs=1.0)
    assert L["bath_half"]["pct"] == pytest.approx(MULT_TRUE["bath_half"], abs=1.5)
    assert L["garage_stall"]["pct"] == pytest.approx(MULT_TRUE["garage_stall"], abs=0.8)
    assert L["bsmt_finish"]["pct"] == pytest.approx(MULT_TRUE["bsmt_finish"], abs=0.003)
    assert L["condition"]["pct"] == pytest.approx(MULT_TRUE["condition"], abs=1.0)
    for ln, v in L.items():
        if ln == "attached":          # no attachment in this sample
            continue
        assert v["usable"], (ln, v["reason"])
        assert v["n"] == res["n"] and v["t_stat"] >= 2 and v["pct_se"] > 0
        assert v["check"]["available"], ln
    # dollars at the price level (default: the sample's median time-adjusted price)
    ta = [p for p, _, _ in time_adjusted_sales(sales, effective_date=SYN_EFF,
                                               time_rate_pct_per_month=MULT_TREND)]
    level = float(np.median(ta))
    assert res["price_level"] == pytest.approx(level, rel=2e-3)   # median of the trimmed sample
    level = res["price_level"]
    assert L["bath_full"]["value_usd"] == pytest.approx(L["bath_full"]["pct"] / 100 * level)
    assert L["gla"]["value_usd"] == pytest.approx(
        L["gla"]["elasticity"] * level / res["level_gla"])
    assert L["gla"]["value_usd"] < res["median_ppsf"]
    # a given price level rescales every dollar figure, not the percents
    res2 = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND,
                         price_level=2 * level, level_gla=res["level_gla"])
    assert res2["lines"]["garage_stall"]["pct"] == pytest.approx(L["garage_stall"]["pct"])
    assert res2["lines"]["garage_stall"]["value_usd"] == pytest.approx(
        2 * L["garage_stall"]["value_usd"])


def test_feature_rates_wrong_sign_dropped_and_refit():
    _, res = _fr(n=600, seed=5, effects={"bath_half": -8.0})
    L = res["lines"]
    assert res["dropped"] == ["bath_half"]
    assert "bath_half" not in res["regressors"]
    assert L["bath_half"]["usable"] is False and "wrong sign" in L["bath_half"]["reason"]
    assert L["bath_full"]["usable"] and L["condition"]["usable"]
    assert L["bath_full"]["pct"] == pytest.approx(MULT_TRUE["bath_full"], abs=2.0)


def test_feature_rates_gla_guardrail_above_median_ppsf():
    # elasticity > 1: the marginal $/sf exceeds the average $/sf -> not usable
    _, res = _fr(n=400, seed=3, effects={"gla_elasticity": 1.4})
    g = res["lines"]["gla"]
    assert g["elasticity"] > 1.0
    assert g["usable"] is False and "median" in g["reason"] and "$/sf" in g["reason"]


def test_feature_rates_thin_sample_not_usable():
    _, res = _fr(n=25, seed=8)
    assert res["n"] == 25
    for ln, v in res["lines"].items():
        if ln == "attached":
            continue
        assert v["usable"] is False
        assert "min_n=" in v["reason"] or "wrong sign" in v["reason"], (ln, v["reason"])


def test_feature_rates_sparse_or_constant_regressor():
    sales = mult_area_sales(random.Random(2), 300)
    for i, s in enumerate(sales):
        if i % 3:
            s.pop("baths_half")
        s["garage_stalls"] = 2
    res = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    assert "known on 33%" in res["lines"]["bath_half"]["reason"]
    assert "does not vary" in res["lines"]["garage_stall"]["reason"]
    assert res["lines"]["bath_full"]["usable"]
    assert res["n"] == 300 - res["trim"]["n_trimmed"]


def test_feature_rates_second_check_flags_weak_support():
    # garage stalls go with better condition: the regression separates the two, the
    # grouped comparison (size bands only) does not -> > 2x apart -> weak_support
    rng = random.Random(4)
    sales = mult_area_sales(rng, 800, noise=0.05, effects={"garage_stall": 2.0})
    for s in sales:
        ci = int(s["condition"][1])
        new = max(0, min(3, 5 - ci + rng.choice([-1, 0, 0, 1])))
        # reprice for the changed stall count under the same truth (2% per stall)
        s["price"] *= 1.02 ** (new - s["garage_stalls"])
        s["garage_stalls"] = new
    res = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    g = res["lines"]["garage_stall"]
    assert g["pct"] == pytest.approx(2.0, abs=1.0)
    assert g["usable"] is True                     # still usable, but noted
    assert g["check"]["available"]
    assert g["check"]["pct"] > 2 * g["pct"]        # grouped data picks up condition too
    assert g["weak_support"] is True and "factor" in g["check_note"]


def test_subject_price_level_band_or_whole_sample():
    sales = mult_area_sales(random.Random(9), 200)
    pl = subject_price_level(sales, 1500, effective_date=SYN_EFF,
                             time_rate_pct_per_month=MULT_TREND)
    assert pl["basis"] == "subject_gla_band" and pl["n"] >= 10
    band = [p for p, g, _ in time_adjusted_sales(sales, effective_date=SYN_EFF,
                                                 time_rate_pct_per_month=MULT_TREND)
            if abs(g - 1500) <= 375]
    assert pl["price_level"] == pytest.approx(float(np.median(band)))
    far = subject_price_level(sales, 6000, effective_date=SYN_EFF)
    assert far["basis"] == "whole_sample" and far["n"] == 200
    assert subject_price_level([], 1500)["price_level"] is None


# ---- residual trimming (one pass, 2.5 MAD, capped at 10%) and grouped strata

def test_feature_rates_trims_a_few_dirty_sales():
    rng = random.Random(7)
    sales = mult_area_sales(rng, 300, noise=0.05)
    clean = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    dirty = [dict(s) for s in sales]
    for s in dirty[:8]:                       # 8 "family transfers" at 40% of value
        s["price"] = s["price"] * 0.4
    res = feature_rates(dirty, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    tr = res["trim"]
    assert tr["applied"] and tr["n_trimmed"] >= 8 and tr["n_trimmed"] <= 30
    assert "removed before the fit" in tr["note"]
    assert res["lines"]["gla"]["elasticity"] == pytest.approx(
        clean["lines"]["gla"]["elasticity"], abs=0.05)


def test_feature_rates_trim_over_cap_is_skipped_and_weak():
    rng = random.Random(8)
    sales = mult_area_sales(rng, 200, noise=0.03)
    for s in sales[:40]:                      # 20% wildly off: too dirty to trim
        s["price"] = s["price"] * rng.choice([0.3, 2.5])
    res = feature_rates(sales, effective_date=SYN_EFF, time_rate_pct_per_month=MULT_TREND)
    assert res["trim"]["over_cap"] and not res["trim"]["applied"]
    assert res["n"] == 200
    in_model = [v for v in res["lines"].values() if v["in_model"] and v["coef"] is not None]
    assert in_model and all(v["weak_support"] for v in in_model)
    assert all("exceeds the 10% cap" in v["check_note"] for v in in_model)


def test_grouped_gla_check_uses_year_built_terciles_without_condition():
    from comping.compute.rates import _grouped_check
    rng = random.Random(9)
    rows = []
    for _ in range(150):
        g = rng.uniform(1000, 2000)
        yb = rng.choice([1950, 1980, 2010])
        p = 200 * g ** 0.6 * (1.004 ** (yb - 1950)) * math.exp(rng.gauss(0, 0.03))
        rows.append((p, g, {"condition": None, "year_built": yb}))
    chk = _grouped_check("gla", rows)
    assert chk["available"] and "year-built terciles" in chk["method"]
    assert chk["n_strata"] >= 2
    one = _grouped_check("gla", [(p, g, {"condition": None}) for p, g, _ in rows])
    assert "one group" in one["method"]


# --- market trend: robust to a changing mix of houses and to a runaway fit ---

def _trend_sales(rate_pct, n=160, mix_shift=0.0, seed=3):
    import math
    import random
    from datetime import date, timedelta
    rnd = random.Random(seed)
    eff = date(2026, 6, 1)
    out = []
    for i in range(n):
        mb = rnd.uniform(0, 18)
        # newer houses (worth more) sell later in the window when mix_shift > 0
        yb = 1970 + rnd.uniform(0, 30) + mix_shift * (18 - mb)
        gla = rnd.uniform(1100, 2200)
        ln_p = (math.log(250000) + 0.6 * math.log(gla / 1500) + 0.006 * (yb - 1985)
                - mb * math.log(1 + rate_pct / 100) + rnd.gauss(0, 0.05))
        out.append({"date": (eff - timedelta(days=mb * 30.44)).isoformat(),
                    "price": math.exp(ln_p), "gla_sf": gla, "year_built": round(yb),
                    "lot_acres": 0.2 + rnd.uniform(0, 0.2)})
    return eff, out


def test_trend_is_not_fooled_by_newer_houses_selling_later():
    from comping.compute.rates import time_trend
    eff, sales = _trend_sales(0.3, mix_shift=2.5)
    naive = time_trend([{k: v for k, v in s.items() if k not in ("year_built", "lot_acres")}
                        for s in sales], eff)
    full = time_trend(sales, eff)
    assert "year built" in full["method"]
    assert abs(full["rate_pct_per_month"] - 0.3) < 0.25
    assert abs(full["rate_pct_per_month"] - 0.3) < abs(naive["rate_pct_per_month"] - 0.3)


def test_runaway_trend_is_held_to_the_cap():
    from comping.compute.rates import MAX_TREND_PCT_PER_MONTH, time_trend
    eff, sales = _trend_sales(1.8)
    t = time_trend(sales, eff)
    assert t["rate_pct_per_month"] == MAX_TREND_PCT_PER_MONTH and t["capped"]
    assert "held to" in t["note"]


def test_ordinary_trend_is_unchanged_and_has_a_year_over_year_check():
    from comping.compute.rates import time_trend
    eff, sales = _trend_sales(0.4)
    t = time_trend(sales, eff)
    assert abs(t["rate_pct_per_month"] - 0.4) < 0.15 and not t.get("capped")
    assert abs(t["yoy_rate_pct_per_month"] - 0.4) < 0.3


def test_a_few_sales_without_year_built_do_not_switch_the_controls_off():
    from comping.compute.rates import time_trend
    eff, sales = _trend_sales(0.3, mix_shift=2.5)
    for s in sales[:10]:                       # about 6% lack year built
        s.pop("year_built")
    t = time_trend(sales, eff)
    assert "year built" in t["method"] and t["control_rows_dropped"] == 10
    assert t["n"] == len(sales) - 10
    without = time_trend([{k: v for k, v in s.items() if k != "year_built"} for s in sales], eff)
    assert abs(t["rate_pct_per_month"] - 0.3) < 0.3
    assert abs(t["rate_pct_per_month"] - 0.3) < abs(without["rate_pct_per_month"] - 0.3) / 2
    for s in sales[:40]:                       # 25% lack it: control dropped, all rows kept
        s.pop("year_built", None)
    t2 = time_trend(sales, eff)
    assert "year built" not in t2["method"] and t2["n"] == len(sales)


def test_steady_trend_moves_gradually_with_certainty():
    from comping.compute.rates import steady_trend
    base = {"usable": True, "raw_rate_pct_per_month": 1.25}
    loose = steady_trend({**base, "std_err": 0.5})
    tight = steady_trend({**base, "std_err": 0.1})
    assert 0.4 < loose < 0.6 and 0.95 <= tight <= 1.0          # tight is held at the cap
    assert steady_trend({**base, "std_err": 0.49}) == pytest.approx(loose, abs=0.02)
    assert steady_trend({"usable": False, "raw_rate_pct_per_month": 1.0, "std_err": 0.1}) is None
