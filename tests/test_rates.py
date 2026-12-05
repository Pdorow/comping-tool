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
