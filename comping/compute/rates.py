"""Per-deal rate derivation from area sales (KB 6.6, 8.7-8.9, 14.4 R7, 14.9).

Pure numpy, no I/O. Every function returns its support (n, standard error,
method, note) so the caller can store it with the Rate, and a ``usable`` flag
that applies the KB guardrails.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Optional

import numpy as np

from comping.models import CONDITIONS

from .grid import months_between


def _d(v) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _num(v) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _ols(X: np.ndarray, y: np.ndarray):
    """OLS with classical standard errors. Returns (beta, se, resid_dof)."""
    n, p = X.shape
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    dof = n - p
    if dof <= 0:
        return beta, np.full(p, np.nan), dof
    resid = y - X @ beta
    s2 = float(resid @ resid) / dof
    try:
        cov = s2 * np.linalg.inv(X.T @ X)
        se = np.sqrt(np.clip(np.diag(cov), 0.0, None))
    except np.linalg.LinAlgError:
        se = np.full(p, np.nan)
    return beta, se, dof


# ------------------------------------------------------------ monthly medians

def monthly_medians(sales: list[dict]) -> dict:
    """{"YYYY-MM": {n, median_price, median_ppsf}} sorted by month (KB 6.6).

    Rows without a date or a positive price are ignored; median_ppsf uses rows
    with a positive gla_sf and is None when there are none.
    """
    buckets: dict[str, list[tuple[float, Optional[float]]]] = {}
    for s in sales:
        d, p = _d(s.get("date")), _num(s.get("price"))
        if d is None or p is None or p <= 0:
            continue
        g = _num(s.get("gla_sf"))
        ppsf = p / g if g is not None and g > 0 else None
        buckets.setdefault(f"{d.year:04d}-{d.month:02d}", []).append((p, ppsf))
    out = {}
    for k in sorted(buckets):
        prices = [p for p, _ in buckets[k]]
        ppsfs = [x for _, x in buckets[k] if x is not None]
        out[k] = {"n": len(prices),
                  "median_price": float(np.median(prices)),
                  "median_ppsf": float(np.median(ppsfs)) if ppsfs else None}
    return out


# ------------------------------------------------------------ time trend

def time_trend(sales: list[dict], effective_date: date, *, window_months: float = 18,
               min_n: int = 20) -> dict:
    """OLS of ln(price) on ln(gla) and month index (fractional months, negative
    before the effective date) over the window (KB 8.7, 8.8). Size is a
    regressor, not a divisor, so a mix of small and large houses does not
    add noise to the trend.

    rate_pct_per_month = (exp(slope) - 1) * 100; std_err is in the same pct
    units (delta method). usable is False when n < min_n or the fit is degenerate.
    """
    eff = _d(effective_date)
    xs, ys, gs, extra = [], [], [], []
    for s in sales:
        d, p, g = _d(s.get("date")), _num(s.get("price")), _num(s.get("gla_sf"))
        if d is None or p is None or g is None or p <= 0 or g <= 0:
            continue
        mb = months_between(d, eff)
        if mb < 0 or mb > window_months:
            continue
        xs.append(-mb)
        ys.append(math.log(p))
        gs.append(math.log(g))
        lot, yb = _num(s.get("lot_acres")), _num(s.get("year_built"))
        extra.append((math.log(lot) if lot and lot > 0 else None, yb))
    n = len(xs)
    notes = []
    res = {"rate_pct_per_month": None, "std_err": None, "n": n, "t_stat": None,
           "method": "ols ln(price) ~ ln(gla) + month index", "window_months": window_months,
           "usable": False, "note": ""}
    span = (max(xs) - min(xs)) if xs else 0.0
    if window_months < 12 or span < 12:
        notes.append(f"seasonality warning: data span {span:.1f} mo (< 12 mo); "
                     "a spring market can look like a trend")
    if n < 3 or float(np.var(xs)) == 0.0:
        notes.append(f"cannot fit: n={n} or no spread in dates")
        res["note"] = "; ".join(notes)
        return res
    # the kind of house selling can change over the window (a new subdivision
    # closing out late looks like a rising market): control for lot size and
    # year built when nearly every sale has them
    # when nearly every sale has them; as the feature model does, a control on
    # at least 80% of the sales is kept and the few sales without it are left
    # out of the fit
    ctrl = []
    if n >= 30:
        keep_ix = []
        for i, name in ((0, "ln(lot)"), (1, "year built")):
            have = [e[i] is not None for e in extra]
            if sum(have) >= 0.8 * n:
                keep_ix.append((i, name))
        rows = [k for k in range(n) if all(extra[k][i] is not None for i, _ in keep_ix)]
        if keep_ix and len(rows) >= 30 and len(rows) < n:
            res["control_rows_dropped"] = n - len(rows)
            xs = [xs[k] for k in rows]
            ys = [ys[k] for k in rows]
            gs = [gs[k] for k in rows]
            extra = [extra[k] for k in rows]
            n = len(xs)
            notes.append(f"{res['control_rows_dropped']} sale(s) without lot size or year built "
                         "left out of the trend fit")
        if len(rows) >= 30:
            for i, name in keep_ix:
                col = [e[i] for e in extra]
                if float(np.var(col)) > 0.0:
                    ctrl.append((name, col))
        res["n"] = n
    if n >= 6 and float(np.var(gs)) > 0.0:
        cols = [np.ones(n), np.asarray(xs), np.asarray(gs)] + [np.asarray(c) for _, c in ctrl]
        X = np.column_stack(cols)
        if ctrl:
            res["method"] += " + " + " + ".join(nm for nm, _ in ctrl)
    else:
        X = np.column_stack([np.ones(n), np.asarray(xs)])
        ys = [y - g for y, g in zip(ys, gs)]          # ln(price/gla) when size cannot be fitted
    beta, se, _dof = _ols(X, np.asarray(ys))
    b, sb = float(beta[1]), float(se[1])
    rate = (math.exp(b) - 1.0) * 100.0
    res["rate_pct_per_month"] = rate
    res["std_err"] = sb * math.exp(b) * 100.0 if math.isfinite(sb) else None
    res["t_stat"] = (b / sb) if sb and math.isfinite(sb) and sb > 0 else None

    # second look, free of season (KB 8.8): the latest six months against the
    # same six months a year earlier, on prices with the house features taken out
    if X.shape[1] >= 3 and span >= 17.5:
        Xn = np.delete(X, 1, axis=1)
        bn, *_ = np.linalg.lstsq(Xn, np.asarray(ys), rcond=None)
        resid = np.asarray(ys) - Xn @ bn
        late = [r for r, x in zip(resid, xs) if x >= -6]
        early = [r for r, x in zip(resid, xs) if -18 <= x <= -12]
        if len(late) >= 8 and len(early) >= 8:
            yoy = (math.exp((float(np.median(late)) - float(np.median(early))) / 12.0) - 1.0) * 100.0
            res["yoy_rate_pct_per_month"] = yoy
            res["yoy_n"] = [len(early), len(late)]
            if abs(rate) > 2 * abs(yoy) + 0.1 or rate * yoy < 0:
                notes.append(f"trend line says {rate:+.2f}%/mo but the same months a year apart "
                             f"say {yoy:+.2f}%/mo; the smaller one is used")
                res["rate_pct_per_month"] = rate = yoy if abs(yoy) < abs(rate) else rate
                res["weak"] = True
    res["raw_rate_pct_per_month"] = rate
    if abs(rate) > MAX_TREND_PCT_PER_MONTH:
        notes.append(f"trend {rate:+.2f}%/mo is beyond what a housing market sustains; held to "
                     f"{MAX_TREND_PCT_PER_MONTH:g}%/mo")
        res["rate_pct_per_month"] = math.copysign(MAX_TREND_PCT_PER_MONTH, rate)
        res["capped"] = True
    if n < min_n:
        notes.append(f"n={n} < min_n={min_n}: not usable")
    else:
        res["usable"] = True
    res["note"] = "; ".join(notes)
    return res


MAX_TREND_PCT_PER_MONTH = 1.0     # about 12.7% a year
TREND_PRIOR_SD = 0.4              # %/month: most markets move within about 5% a year


def steady_trend(trend: dict) -> Optional[float]:
    """The measured trend pulled toward flat in proportion to how loosely it is
    measured: rate * prior_var / (prior_var + se^2). A tight estimate keeps
    nearly its full value; a loose one counts for little. Unlike an on/off
    significance test, a few extra sales move the result a little, not from
    nothing to everything. None when the trend cannot be used."""
    rate, se = trend.get("raw_rate_pct_per_month", trend.get("rate_pct_per_month")), trend.get("std_err")
    if not trend.get("usable") or rate is None or not se or not math.isfinite(se):
        return None
    k = TREND_PRIOR_SD ** 2 / (TREND_PRIOR_SD ** 2 + float(se) ** 2)
    out = float(rate) * k
    return math.copysign(min(abs(out), MAX_TREND_PCT_PER_MONTH), out)


# ------------------------------------------------------------ GLA rate

_CONTROLS = ("bsmt_finished_sf", "baths_full", "garage_stalls", "condition")
# Expected sign of each control's coefficient. condition is coded as the C index
# (1 = C1 best ... 6 = C6 worst), so a worse condition should lower the price.
_EXPECTED_SIGN = {"bsmt_finished_sf": 1, "baths_full": 1, "garage_stalls": 1, "condition": -1}


def _control_value(s: dict, name: str) -> Optional[float]:
    v = s.get(name)
    if name == "condition":
        return float(CONDITIONS.index(v) + 1) if v in CONDITIONS else None
    return _num(v)


def gla_rate(sales: list[dict], *, time_rate_pct_per_month: float = 0.0,
             effective_date: Optional[date] = None, min_n: int = 15) -> dict:
    """Marginal GLA rate from regression on time-adjusted prices (KB 8.4, 8.9).

    price_ta ~ gla + controls, where a control is used only if present on >= 80%
    of the valid rows and it varies. A control with a nonsensical sign (KB 8.9
    step 9: collinearity, not a market fact) is dropped and the model refit.
    Guardrails: the GLA coefficient must be > 0 and < the median time-adjusted
    $/sf, and n >= min_n; otherwise usable is False. The extraction ceiling
    (KB 14.9) is checked separately with gla_fallback.
    """
    rate = float(time_rate_pct_per_month or 0.0)
    eff = _d(effective_date)
    if rate != 0.0 and eff is None:
        raise ValueError("effective_date is required to time-adjust prices")

    rows = []
    for s in sales:
        p, g = _num(s.get("price")), _num(s.get("gla_sf"))
        if p is None or g is None or p <= 0 or g <= 0:
            continue
        if rate != 0.0:
            d = _d(s.get("date"))
            if d is None:
                continue
            p = p * (1.0 + rate / 100.0 * months_between(d, eff))
        rows.append((p, g, s))

    res = {"rate_usd_per_sf": None, "std_err": None, "n": 0, "median_ppsf": None,
           "ratio_to_avg": None, "controls": [], "usable": False, "note": "",
           "method": "ols price_time_adjusted ~ gla + controls"}
    notes = []
    if not rows:
        res["note"] = "no valid sales"
        return res

    controls = []
    for c in _CONTROLS:
        vals = [_control_value(s, c) for _, _, s in rows]
        known = [v for v in vals if v is not None]
        if len(known) >= 0.8 * len(rows) and len(set(known)) > 1:
            controls.append(c)

    dropped: list[str] = []
    while True:
        used = [(p, g, s) for p, g, s in rows
                if all(_control_value(s, c) is not None for c in controls)]
        n = len(used)
        y = np.asarray([p for p, _, _ in used])
        cols = [np.ones(n), np.asarray([g for _, g, _ in used])]
        for c in controls:
            cols.append(np.asarray([_control_value(s, c) for _, _, s in used]))
        X = np.column_stack(cols)
        p_count = X.shape[1]
        if n <= p_count:
            res.update(n=n, controls=list(controls))
            notes.append(f"too few sales (n={n}) for {p_count} parameters")
            res["note"] = "; ".join(notes)
            return res
        beta, se, _ = _ols(X, y)
        wrong = [c for i, c in enumerate(controls)
                 if np.sign(beta[2 + i]) != 0 and np.sign(beta[2 + i]) != _EXPECTED_SIGN[c]]
        if not wrong:
            break
        for c in wrong:
            controls.remove(c)
            dropped.append(c)
    if dropped:
        notes.append(f"dropped control(s) with nonsensical sign: {', '.join(dropped)}")

    coef, coef_se = float(beta[1]), float(se[1])
    med_ppsf = float(np.median([p / g for p, g, _ in used]))
    res.update(rate_usd_per_sf=coef,
               std_err=coef_se if math.isfinite(coef_se) else None,
               n=n, median_ppsf=med_ppsf,
               ratio_to_avg=coef / med_ppsf if med_ppsf > 0 else None,
               controls=list(controls))
    ok = True
    if n < min_n:
        ok = False
        notes.append(f"n={n} < min_n={min_n}")
    if coef <= 0:
        ok = False
        notes.append(f"guardrail: GLA coefficient {coef:.2f} is not positive")
    if coef >= med_ppsf:
        ok = False
        notes.append(f"guardrail: GLA coefficient {coef:.2f} >= median $/sf {med_ppsf:.2f}")
    res["usable"] = ok
    res["note"] = "; ".join(notes)
    return res


def gla_fallback(median_price: float, median_gla: float, site_value: float,
                 fixed_allowance: float) -> dict:
    """GLA extraction ceiling (KB 14.9): (median price - site value - fixed
    components) / median GLA, and half of it for the sensitivity check."""
    if median_gla is None or median_gla <= 0:
        raise ValueError("median_gla must be positive")
    ceiling = (float(median_price) - float(site_value) - float(fixed_allowance)) / float(median_gla)
    avg = float(median_price) / float(median_gla)
    note = ""
    if ceiling <= 0:
        note = "ceiling not positive: site value plus fixed allowance exceed median price"
    return {"ceiling": ceiling, "half_ceiling": ceiling / 2.0, "median_ppsf": avg,
            "usable": ceiling > 0, "note": note}


def should_time_adjust(rate_pct_per_month: float, max_months: float) -> bool:
    """R7: adjust when the trend moves price by about 1% or more over the window."""
    if rate_pct_per_month is None or max_months is None:
        return False
    return abs(float(rate_pct_per_month) * float(max_months)) >= 1.0 - 1e-9


# ------------------------------------------------------------ per-deal feature rates

# Line -> (sales field, expected sign of the log-model coefficient, percent unit text).
# condition is coded as the C index (1 = C1 best ... 6 = C6 worst), so a worse
# condition lowers the price: expected sign -1. Its percent effect is reported as
# the gain for ONE step better (exp(-b) - 1).
# attached is a 0/1 indicator: 1 = zero lot line (twin home, half duplex), 0 =
# detached; condo and unknown rows are left out of it. It has no sign rule (the
# market decides which way it goes) and is reported as the zero-lot-line
# difference against detached.
FEATURE_LINES = ("gla", "bath_full", "bath_half", "garage_stall", "bsmt_finish", "condition",
                 "attached")
_FEATURE_FIELD = {"gla": "gla_sf", "bath_full": "baths_full", "bath_half": "baths_half",
                  "garage_stall": "garage_stalls", "bsmt_finish": "bsmt_finished_sf",
                  "condition": "condition", "attached": "attachment"}
_FEATURE_SIGN = {"gla": 1, "bath_full": 1, "bath_half": 1, "garage_stall": 1,
                 "bsmt_finish": 1, "condition": -1}
_FEATURE_UNIT = {"gla": "usd_per_sf", "bath_full": "usd", "bath_half": "usd",
                 "garage_stall": "usd", "bsmt_finish": "usd_per_sf", "condition": "usd",
                 "attached": "usd"}
_PCT_UNIT = {"gla": "% per sf at the level GLA (elasticity / GLA)",
             "bath_full": "% per full bath", "bath_half": "% per half bath",
             "garage_stall": "% per stall", "bsmt_finish": "% per finished sf",
             "condition": "% per condition step (one step better)",
             "attached": "% for zero lot line vs detached"}
# Extra controls used when present (no rate line is produced for them, no sign rule).
_EXTRA_CONTROLS = {"lot_acres": "ln_lot", "year_built": "year_built"}

MIN_PRESENT_SHARE = 0.8
MIN_ABS_T = 2.0
CHECK_FACTOR = 2.0


def _feature_value(s: dict, line: str) -> Optional[float]:
    v = s.get(_FEATURE_FIELD[line])
    if line == "condition":
        return float(CONDITIONS.index(v) + 1) if v in CONDITIONS else None
    if line == "attached":
        return {"zero_lot_line": 1.0, "detached": 0.0}.get(v)
    f = _num(v)
    if line == "gla":
        return math.log(f) if f is not None and f > 0 else None
    return f


def _extra_value(s: dict, name: str) -> Optional[float]:
    if name.startswith("grp:"):                 # group indicator (e.g. the town)
        field, _, value = name[4:].partition("=")
        g = s.get(field)
        return None if g in (None, "") else (1.0 if str(g) == value else 0.0)
    f = _num(s.get(name))
    if name == "lot_acres":
        return math.log(f) if f is not None and f > 0 else None
    return f


def time_adjusted_sales(sales: list[dict], *, effective_date=None,
                        time_rate_pct_per_month: float = 0.0) -> list[tuple[float, float, dict]]:
    """[(time-adjusted price, gla, row)] for rows with a positive price and GLA.

    Linear adjustment from the sale date to the effective date (KB 8.8). Rows
    with no date are skipped only when a non-zero rate needs one.
    """
    rate = float(time_rate_pct_per_month or 0.0)
    eff = _d(effective_date)
    if rate != 0.0 and eff is None:
        raise ValueError("effective_date is required to time-adjust prices")
    out = []
    for s in sales:
        p, g = _num(s.get("price")), _num(s.get("gla_sf"))
        if p is None or g is None or p <= 0 or g <= 0:
            continue
        if rate != 0.0:
            d = _d(s.get("date"))
            if d is None:
                continue
            p = p * (1.0 + rate / 100.0 * months_between(d, eff))
        out.append((p, g, s))
    return out


def subject_price_level(sales: list[dict], subject_gla: Optional[float], *,
                        effective_date=None, time_rate_pct_per_month: float = 0.0,
                        band: float = 0.25, min_band_n: int = 10) -> dict:
    """Price level for converting percent effects to dollars (KB 8.9 step 5).

    Median time-adjusted price of area sales within +/-``band`` of the subject's
    GLA when at least ``min_band_n`` such sales exist, else the whole-sample
    median. Returns {price_level, median_gla, n, basis, note}; basis is
    "subject_gla_band" or "whole_sample" (or None when there are no sales).
    """
    rows = time_adjusted_sales(sales, effective_date=effective_date,
                               time_rate_pct_per_month=time_rate_pct_per_month)
    res = {"price_level": None, "median_gla": None, "n": 0, "basis": None, "note": ""}
    if not rows:
        res["note"] = "no area sales with price and GLA"
        return res
    sg = _num(subject_gla)
    in_band = []
    if sg is not None and sg > 0:
        in_band = [(p, g) for p, g, _ in rows if abs(g - sg) <= band * sg]
    if len(in_band) >= min_band_n:
        res.update(price_level=float(np.median([p for p, _ in in_band])),
                   median_gla=float(np.median([g for _, g in in_band])),
                   n=len(in_band), basis="subject_gla_band",
                   note=f"median time-adjusted price of {len(in_band)} area sales within "
                        f"+/-{band * 100:.0f}% of the subject GLA {sg:,.0f} sf")
    else:
        res.update(price_level=float(np.median([p for p, _, _ in rows])),
                   median_gla=float(np.median([g for _, g, _ in rows])),
                   n=len(rows), basis="whole_sample",
                   note=(f"only {len(in_band)} area sales within +/-{band * 100:.0f}% of the "
                         f"subject GLA (< {min_band_n}); " if sg else "subject GLA unknown; ")
                        + f"median time-adjusted price of all {len(rows)} area sales")
    return res


def _grouped_check(line: str, rows: list[tuple[float, float, dict]]) -> dict:
    """Second, independent indication for one line (KB 8.3, 8.9 step 6).

    Grouped data, not regression: split the sales into a "more" and a "less"
    group on the feature (above vs at-or-below its median value) inside strata
    that hold the size roughly constant (GLA quartile bands; for the GLA line,
    condition groups), take the difference of median ln(price) per stratum,
    divide by the difference in the mean feature value, and pool the strata
    weighted by the smaller group. Returns the per-unit log effect (``log_effect``)
    and the same percent / elasticity scale the model reports, or available False.
    """
    out = {"available": False, "method": None, "log_effect": None, "pct": None,
           "n_strata": 0, "n": 0, "note": ""}
    data = []
    by_cond = line == "gla" and any(s.get("condition") in CONDITIONS for _, _, s in rows)
    yb_cuts = None
    if line == "gla" and not by_cond:
        ybs = [y for _, _, s in rows if (y := _num(s.get("year_built"))) is not None]
        if len(ybs) >= max(12, 0.8 * len(rows)):
            yb_cuts = np.quantile(ybs, [1 / 3, 2 / 3])
    for p, g, s in rows:
        if line == "gla":
            v = math.log(g)
            if by_cond:
                stratum_key = s.get("condition") if s.get("condition") in CONDITIONS else "?"
            elif yb_cuts is not None:
                y = _num(s.get("year_built"))
                stratum_key = ("yb" + str(int(np.searchsorted(yb_cuts, y, side="right")))
                               if y is not None else "?")
            else:
                stratum_key = "?"
        else:
            v = _feature_value(s, line)
            stratum_key = None
        if v is None:
            continue
        data.append((math.log(p), v, g, stratum_key))
    if len(data) < 12:
        out["note"] = f"too few sales with the feature known ({len(data)})"
        return out
    if line != "gla":
        qs = np.quantile([d[2] for d in data], [0.25, 0.5, 0.75])
        data = [(lp, v, g, int(np.searchsorted(qs, g, side="right"))) for lp, v, g, _ in data]
    strata: dict = {}
    for lp, v, g, k in data:
        strata.setdefault(k, []).append((lp, v))
    num = den = 0.0
    used = n_used = 0
    for k, pts in strata.items():
        vals = np.asarray([v for _, v in pts])
        thr = float(np.median(vals))
        hi = [(lp, v) for lp, v in pts if v > thr]
        lo = [(lp, v) for lp, v in pts if v <= thr]
        if not hi:
            hi = [(lp, v) for lp, v in pts if v >= thr]
            lo = [(lp, v) for lp, v in pts if v < thr]
        if len(hi) < 3 or len(lo) < 3:
            continue
        dv = float(np.mean([v for _, v in hi]) - np.mean([v for _, v in lo]))
        if dv <= 0:
            continue
        eff = (float(np.median([lp for lp, _ in hi])) - float(np.median([lp for lp, _ in lo]))) / dv
        w = float(min(len(hi), len(lo)))
        num += w * eff
        den += w
        used += 1
        n_used += len(hi) + len(lo)
    if not used:
        out["note"] = "no stratum with at least 3 sales on each side of the feature"
        return out
    b = num / den
    out.update(available=True, log_effect=b, n_strata=used, n=n_used,
               method=(("median ln(price) of larger vs smaller houses within "
                        + ("condition groups" if by_cond else
                           "year-built terciles" if yb_cuts is not None else "one group"))
                       if line == "gla" else
                       "median ln(price) with more vs less of the feature within GLA quartile bands"))
    out["pct"] = b if line == "gla" else (math.exp(-b if line == "condition" else b) - 1.0) * 100.0
    return out


TRIM_MAD = 2.5      # residuals beyond this many robust SDs (1.4826 x MAD) are trimmed
TRIM_CAP = 0.10     # ... unless more than this share of the sample would go


def _trim_pass(rows: list, regs: list, val) -> dict:
    """Fit the log-price model once on the rows where every regressor is known,
    flag residuals beyond TRIM_MAD robust SDs of the median residual. Returns
    {applied, n_trimmed, n, threshold, over_cap, note, dropped_ids (row indexes)}."""
    out = {"applied": False, "n_trimmed": 0, "n": 0, "threshold": TRIM_MAD,
           "cap": TRIM_CAP, "over_cap": False, "note": "", "dropped_ids": []}
    idx = [i for i, (_, _, s) in enumerate(rows) if all(val(s, c) is not None for c in regs)]
    n = len(idx)
    out["n"] = n
    if n <= len(regs) + 5:
        out["note"] = "residual trim skipped: too few sales"
        return out
    y = np.asarray([math.log(rows[i][0]) for i in idx])
    X = np.column_stack([np.ones(n)] + [np.asarray([val(rows[i][2], c) for i in idx])
                                        for c in regs])
    beta, _, _ = _ols(X, y)
    e = y - X @ beta
    med = float(np.median(e))
    mad = float(np.median(np.abs(e - med))) * 1.4826
    if mad <= 0:
        out["note"] = "residual trim skipped: no residual spread"
        return out
    flag = [idx[k] for k in range(n) if abs(e[k] - med) > TRIM_MAD * mad]
    if not flag:
        out["note"] = f"residual trim: no sale beyond {TRIM_MAD:g} MAD"
        return out
    if len(flag) > TRIM_CAP * n:
        out.update(over_cap=True, n_trimmed=0,
                   note=(f"residual trim not applied: {len(flag)} of {n} sales beyond "
                         f"{TRIM_MAD:g} MAD exceeds the {TRIM_CAP:.0%} cap (sample too dirty: "
                         "weak support)"))
        return out
    out.update(applied=True, n_trimmed=len(flag), dropped_ids=flag,
               note=f"residual trim: {len(flag)} of {n} sales beyond {TRIM_MAD:g} MAD removed "
                    "before the fit")
    return out


# Minimum sample per line, from a simulation with 8% price noise: size and
# condition are stable from a few dozen sales; bath, garage and basement lines
# need about 80; the half-bath line needs about 150.
LINE_MIN_N = {"bath_full": 80, "garage_stall": 80, "bsmt_finish": 80, "bath_half": 150}
# An indicator measured on a handful of sales is one or two residuals, not a
# market difference: the attached line needs this many sales on each side.
MIN_GROUP_N = {"attached": 5}


def feature_rates(sales: list[dict], *, effective_date, time_rate_pct_per_month: float = 0.0,
                  price_level: Optional[float] = None, min_n: int = 30,
                  level_gla: Optional[float] = None, group_field: Optional[str] = None,
                  min_group_rows: int = 5) -> dict:
    """Every property-line rate from ONE log-price model on the area sales
    (KB 8.4, 8.9 steps 3, 5, 6, 9).

    ln(time-adjusted price) ~ ln(gla) + full baths + half baths + garage stalls
    + finished basement sf + condition index (C1..C6 coded 1..6) [+ ln(lot acres),
    year built when present]. A regressor enters only if it is known on >= 80% of
    the rows and varies; the model uses the rows where every entered regressor is
    known. A feature line whose coefficient has the wrong sign is dropped and the
    model refit (collinearity, not a market fact).

    Percent effects: exp(b) - 1 per unit (condition: exp(-b) - 1 per step better);
    standard errors by the delta method; t = b / se(b). Dollars at ``price_level``
    (default: the sample's median time-adjusted price): pct x price level; GLA:
    elasticity x price level / ``level_gla`` (default the sample's median GLA),
    a marginal $/sf at that price level and size.

    A line is ``usable`` only if it is in the model with the right sign, |t| >= 2,
    n >= min_n, and (GLA) its marginal $/sf is below the sample's median $/sf.
    ``reason`` says why not. Each line also carries ``check``: a grouped-data
    indication (see _grouped_check); if the two differ by more than a factor of 2
    (or in sign) the line is marked ``weak_support`` (still usable, noted).

    Returns {"lines": {line: {...}}, n, price_level, level_gla, median_ppsf,
    regressors, dropped, method, note}.
    """
    rows = time_adjusted_sales(sales, effective_date=effective_date,
                               time_rate_pct_per_month=time_rate_pct_per_month)
    method = ("ols ln(price_time_adjusted) ~ ln(gla) + baths_full + baths_half + "
              "garage_stalls + bsmt_finished_sf + condition_index (+ ln(lot), year_built)")
    lines: dict = {}
    for ln in FEATURE_LINES:
        lines[ln] = {"line": ln, "in_model": False, "coef": None, "coef_se": None,
                     "pct": None, "pct_se": None, "pct_unit": _PCT_UNIT[ln],
                     "elasticity": None, "t_stat": None, "n": 0, "value_usd": None,
                     "unit": _FEATURE_UNIT[ln], "usable": False, "reason": "",
                     "check": None, "weak_support": False, "observed_range": None}
    res = {"lines": lines, "n": 0, "price_level": None, "level_gla": None,
           "median_ppsf": None, "regressors": [], "dropped": [], "method": method,
           "note": "", "min_n": min_n}
    if not rows:
        for v in lines.values():
            v["reason"] = "no area sales with price and GLA"
        res["note"] = "no valid sales"
        return res

    # regressors present on >= 80% of rows and varying
    candidates = [ln for ln in FEATURE_LINES] + list(_EXTRA_CONTROLS)
    if group_field:
        # one indicator per group (town) with enough rows, the largest group as base:
        # an attachment study across towns compares within towns, not across them
        counts: dict = {}
        for _, _, s_ in rows:
            g = s_.get(group_field)
            if g not in (None, ""):
                counts[str(g)] = counts.get(str(g), 0) + 1
        big = sorted((k for k, v in counts.items() if v >= min_group_rows),
                     key=lambda k: -counts[k])
        candidates += [f"grp:{group_field}={k}" for k in big[1:]]
        res["groups"] = counts
    regs: list[str] = []
    diagnostic: list[str] = []
    for c in candidates:
        vals = [(_feature_value(s, c) if c in _FEATURE_FIELD else _extra_value(s, c))
                for _, _, s in rows]
        known = [v for v in vals if v is not None]
        share = len(known) / len(rows)
        if share < MIN_PRESENT_SHARE:
            if c in lines:
                lines[c]["reason"] = (f"not in the model: known on {share * 100:.0f}% of "
                                      f"area sales (< {MIN_PRESENT_SHARE * 100:.0f}%)")
            continue
        if len(set(known)) < 2:
            if c in lines:
                lines[c]["reason"] = "not in the model: does not vary in the area sales"
            continue
        if c in MIN_GROUP_N:
            ones = sum(1 for v in known if v == 1.0)
            if min(ones, len(known) - ones) < MIN_GROUP_N[c]:
                # Too few on one side to measure; kept out of the main model so a
                # handful of sales cannot move the other lines (or the trim).
                # A side fit below reports what it would show.
                lines[c]["n_group"] = {"with": ones, "without": len(known) - ones}
                lines[c]["reason"] = (f"only {min(ones, len(known) - ones)} sales on one side "
                                      f"(< {MIN_GROUP_N[c]}): not in the main model")
                diagnostic.append(c)
                continue
        regs.append(c)
    if "gla" not in regs:
        res["note"] = "GLA cannot enter the model"
        for v in lines.values():
            v["reason"] = v["reason"] or "model not fitted: GLA unusable"
        return res

    def val(s, c):
        return _feature_value(s, c) if c in _FEATURE_FIELD else _extra_value(s, c)

    # one pass of residual trimming before the final fit (KB 8.9 step 9): sales
    # whose residual is beyond TRIM_MAD robust SDs of the median residual are
    # dropped, unless that would remove more than TRIM_CAP of the sample
    trim = _trim_pass(rows, regs, val)
    res["trim"] = trim
    if trim["applied"]:
        drop_ids = set(trim["dropped_ids"])
        rows = [r for i, r in enumerate(rows) if i not in drop_ids]
    trim.pop("dropped_ids", None)

    dropped: list[tuple[str, float]] = []
    gla_wrong = False
    while True:
        used = [(p, g, s) for p, g, s in rows if all(val(s, c) is not None for c in regs)]
        n = len(used)
        p_count = len(regs) + 1
        if n <= p_count + 1:
            res.update(n=n, regressors=list(regs))
            res["note"] = f"too few sales (n={n}) for {p_count} parameters"
            for c in regs:
                if c in lines:
                    lines[c]["n"] = n
                    lines[c]["reason"] = res["note"]
            return res
        y = np.asarray([math.log(p) for p, _, _ in used])
        X = np.column_stack([np.ones(n)] + [np.asarray([val(s, c) for _, _, s in used])
                                            for c in regs])
        beta, se, _ = _ols(X, y)
        wrong = [(c, float(beta[1 + i])) for i, c in enumerate(regs)
                 if c in _FEATURE_SIGN and beta[1 + i] != 0
                 and np.sign(beta[1 + i]) != _FEATURE_SIGN[c]]
        if not wrong:
            break
        # drop the worst offender (largest wrong-sign t) and refit
        if any(c == "gla" for c, _ in wrong):
            # GLA is the backbone of the model: never drop it, refuse the model
            gla_wrong = True
            res["note"] = "GLA coefficient has the wrong sign; model not used"
            break
        worst = max(wrong, key=lambda w: abs(w[1] / (se[1 + regs.index(w[0])] or 1e-12)))
        regs.remove(worst[0])
        dropped.append(worst)

    med_ppsf = float(np.median([p / g for p, g, _ in used]))
    level = float(price_level) if price_level else float(np.median([p for p, _, _ in used]))
    lg = float(level_gla) if level_gla else float(np.median([g for _, g, _ in used]))
    res.update(n=n, price_level=level, level_gla=lg, median_ppsf=med_ppsf,
               regressors=list(regs), dropped=[c for c, _ in dropped],
               price_level_source="given" if price_level else "sample median")
    for c, b in dropped:
        if c in lines:
            lines[c].update(n=n, coef=b, reason=(f"guardrail: wrong sign (coefficient {b:+.4f}); "
                                                 "dropped from the model and refit (KB 8.9 step 9)"))
    gla_ok = not gla_wrong

    for i, c in enumerate(regs):
        if c not in lines:
            continue
        L = lines[c]
        b, sb = float(beta[1 + i]), float(se[1 + i])
        sb = sb if math.isfinite(sb) and sb > 0 else None
        # t is oriented to the percent effect: positive = the expected direction
        t = (_FEATURE_SIGN.get(c, 1) * b / sb) if sb else None
        L.update(in_model=gla_ok, coef=b, coef_se=sb, t_stat=t, n=n)
        vals = sorted({val(s, c) for _, _, s in used})
        if c == "gla":
            L["observed_range"] = [float(math.exp(vals[0])), float(math.exp(vals[-1]))]
            L["elasticity"] = b
            L["pct"] = b / lg * 100.0
            L["pct_se"] = (sb / lg * 100.0) if sb else None
            L["value_usd"] = b * level / lg
        else:
            if c == "condition":
                L["observed_range"] = [CONDITIONS[int(vals[0]) - 1], CONDITIONS[int(vals[-1]) - 1]]
                e = math.exp(-b)
            else:
                L["observed_range"] = [vals[0], vals[-1]]
                e = math.exp(b)
            L["pct"] = (e - 1.0) * 100.0
            L["pct_se"] = (e * sb * 100.0) if sb else None
            L["value_usd"] = (e - 1.0) * level
        why = []
        if c == "gla" and gla_wrong:
            why.append(f"guardrail: wrong sign (elasticity {b:+.3f}); model not used "
                       "(KB 8.9 step 9)")
        elif not gla_ok:
            why.append("model not used (GLA wrong sign)")
        if t is None or abs(t) < MIN_ABS_T:
            why.append(f"|t| {abs(t) if t is not None else float('nan'):.2f} < {MIN_ABS_T:g}")
        # Small-effect lines need more sales: in thin samples the fits that pass
        # |t| >= 2 are the ones that happened to come out too high.
        line_min = max(min_n, LINE_MIN_N.get(c, 0))
        if n < line_min:
            why.append(f"n={n} < min_n={line_min}")
        if c in MIN_GROUP_N:
            ones = sum(1 for _, _, s in used if val(s, c) == 1.0)
            L["n_group"] = {"with": ones, "without": n - ones}
            if min(ones, n - ones) < MIN_GROUP_N[c]:
                why.append(f"only {min(ones, n - ones)} sales on one side "
                           f"(< {MIN_GROUP_N[c]})")
        if c == "gla" and L["value_usd"] >= med_ppsf:
            why.append(f"guardrail: marginal {L['value_usd']:.2f} $/sf is not below the median "
                       f"{med_ppsf:.2f} $/sf (KB 8.9 step 9)")
        L["usable"] = not why
        L["reason"] = "; ".join(why)

    res["lot"] = lot_measure(regs, beta, se, used, val, gla_ok, min_n)

    # side fits for lines kept out of the main model (too few on one side):
    # same rows and regressors plus the line, reported for information only
    for c in diagnostic:
        L = lines[c]
        rows_c = [(p, g, s) for p, g, s in used if val(s, c) is not None]
        rc = regs + [c]
        if len(rows_c) <= len(rc) + 2 or gla_wrong:
            continue
        Xc = np.column_stack([np.ones(len(rows_c))] + [np.asarray([val(s, x) for _, _, s in rows_c])
                                                       for x in rc])
        bc, sc_, _ = _ols(Xc, np.asarray([math.log(p) for p, _, _ in rows_c]))
        b, sb = float(bc[-1]), float(sc_[-1])
        sb = sb if math.isfinite(sb) and sb > 0 else None
        e = math.exp(b)
        L.update(coef=b, coef_se=sb, t_stat=(b / sb) if sb else None, n=len(rows_c),
                 pct=(e - 1.0) * 100.0, pct_se=(e * sb * 100.0) if sb else None,
                 value_usd=(e - 1.0) * level, diagnostic=True)
        L["reason"] += (f"; side fit {L['pct']:+.1f}%, t={L['t_stat']:.2f}, n={len(rows_c)}"
                        if L["t_stat"] is not None else "")

    # second method: grouped data (independent of the regression)
    for c in FEATURE_LINES:
        L = lines[c]
        chk = _grouped_check(c, used if used else rows)
        if chk["available"] and c == "gla":
            chk["value_usd"] = chk["log_effect"] * level / lg
        elif chk["available"]:
            chk["value_usd"] = chk["pct"] / 100.0 * level
        L["check"] = chk
        if L["coef"] is None or not L["in_model"]:
            continue
        if not chk["available"]:
            L["check_note"] = "no grouped-data check possible: " + chk["note"]
            continue
        model_v = L["elasticity"] if c == "gla" else L["pct"]
        other = chk["pct"]
        if model_v == 0 or other == 0 or (model_v > 0) != (other > 0):
            L["weak_support"] = True
            L["check_note"] = "grouped data disagrees in sign"
        else:
            ratio = abs(model_v / other)
            L["check_ratio"] = ratio
            if ratio > CHECK_FACTOR or ratio < 1.0 / CHECK_FACTOR:
                L["weak_support"] = True
                L["check_note"] = f"grouped data differs by a factor of {max(ratio, 1 / ratio):.1f} (> 2)"
            else:
                L["check_note"] = f"grouped data within a factor of 2 (ratio {ratio:.2f})"
    if trim.get("over_cap"):
        for c in FEATURE_LINES:
            L = lines[c]
            if L["coef"] is not None and L["in_model"]:
                L["weak_support"] = True
                L["check_note"] = "; ".join(x for x in (L.get("check_note"), trim["note"]) if x)
    return res


# ------------------------------------------------------------ lot size

# A lot elasticity measured from sales also carries location (bigger lots sit
# in pricier areas): Sun Prairie measures +0.40, Sheboygan +0.25, far beyond
# what an extra half acre fetches inside one neighborhood. So the measured
# figure is shrunk hard and capped: it can lower the typical figure, and raise
# it only up to 0.08 (doubling the lot: about +5.7%).
LOT_PRIOR_SD = 0.04
LOT_MAX_ELASTICITY = 0.08
LOT_MAX_PCT = 0.06         # a lot line never moves a comp more than 6%
LOT_TYPICAL_ELASTICITY = 0.05   # doubling the lot: about +3.5% (best effort, labelled typical)
LOT_CAP_ACRES = 2.0        # no credit for land past 2 acres
LOT_MAX_RATIO = 3.0        # nor past 3x the comp's lot (diminishing returns)
LOT_MIN_RATIO = 1.15       # lots within 15% of each other: no line


def lot_measure(regs: list, beta, se, used: list, val, gla_ok: bool, min_n: int) -> dict:
    """The lot-size elasticity from the main log-price model (ln(lot) is one of
    its controls), shrunk toward zero by its own uncertainty the way the trend
    is: e * prior^2 / (prior^2 + se^2), so a loosely measured effect counts for
    little instead of switching on or off at |t| = 2. A grouped check (median
    model-free price per sq ft of the larger half of lots against the smaller
    half) marks weak support. usable False when it cannot be measured."""
    out = {"usable": False, "elasticity": None, "raw": None, "se": None, "n": len(used),
           "reason": "", "check": None, "weak_support": False, "observed_range": None}
    if "lot_acres" not in regs:
        out["reason"] = "lot size not known on enough area sales to measure"
        return out
    i = regs.index("lot_acres")
    b, sb = float(beta[1 + i]), float(se[1 + i])
    lots = sorted(math.exp(val(s, "lot_acres")) for _, _, s in used)
    out.update(raw=b, se=sb if math.isfinite(sb) else None,
               observed_range=[round(lots[0], 3), round(lots[-1], 3)])
    if not gla_ok:
        out["reason"] = "model not used (GLA wrong sign)"
        return out
    if len(used) < min_n:
        out["reason"] = f"n={len(used)} < min_n={min_n}"
        return out
    if b <= 0 or not math.isfinite(sb) or sb <= 0:
        out["reason"] = f"no positive lot effect measured (elasticity {b:+.3f})"
        return out
    k = LOT_PRIOR_SD ** 2 / (LOT_PRIOR_SD ** 2 + sb ** 2)
    out["elasticity"] = min(b * k, LOT_MAX_ELASTICITY)
    out["usable"] = True
    # grouped check: larger half of lots vs smaller half, ln($/sf) difference per
    # ln(lot) difference (size-neutral, model-free)
    med = lots[len(lots) // 2]
    big = [(p / g, math.exp(val(s, "lot_acres"))) for p, g, s in used if math.exp(val(s, "lot_acres")) > med]
    small = [(p / g, math.exp(val(s, "lot_acres"))) for p, g, s in used if math.exp(val(s, "lot_acres")) <= med]
    if len(big) >= 10 and len(small) >= 10:
        dl = math.log(float(np.median([l for _, l in big])) / float(np.median([l for _, l in small])))
        dp = math.log(float(np.median([x for x, _ in big])) / float(np.median([x for x, _ in small])))
        chk = dp / dl if dl > 0 else None
        out["check"] = chk
        if chk is None or chk <= 0 or not (0.5 <= out["elasticity"] / chk <= 2.0):
            out["weak_support"] = True
    return out


LOT_MIN_PLAUSIBLE = 0.05    # acres: smaller is not a believable lot for a detached house


def lot_factor(subject_acres, comp_acres) -> Optional[float]:
    """ln(subject lot / comp lot) after the caps (2 acres, 4x either way); None
    when either is unknown or implausibly small (under 0.05 acre: a record
    error for a detached house), or the lots are within 15% of each other."""
    s, c = _num(subject_acres), _num(comp_acres)
    if not s or not c or s < LOT_MIN_PLAUSIBLE or c < LOT_MIN_PLAUSIBLE:
        return None
    s, c = min(s, LOT_CAP_ACRES), min(c, LOT_CAP_ACRES)
    s = min(max(s, c / LOT_MAX_RATIO), c * LOT_MAX_RATIO)
    if max(s, c) / min(s, c) < LOT_MIN_RATIO:
        return None
    return math.log(s / c)


# ------------------------------------------------------------ house style

# Typical worth of each style against a ranch of the same above-ground size
# (log difference), used when this market's sales cannot measure it. Chosen
# conservatively, at the small end of what is usually seen: buyers pay more
# per above-ground sq ft for one-level living. In the saved Sun Prairie sales a
# 2 story sold about 11% below a 1 story of the same above-ground size, lot,
# age and date (95% range -16% to -5%), so -5% is the near end of that.
STYLE_TYPICAL = {"ranch": 0.0, "1.5_story": -0.05, "2_story": -0.05,
                 "bi_level": -0.05, "split_level": -0.03}
STYLE_PRIOR_SD = 0.04       # measured effects are pulled toward the typical figure
STYLE_MIN_GROUP = 15        # sales of a style (and of ranches) needed to measure it
STYLE_BOUNDS = (-0.15, 0.05)


def style_effects(sales: list[dict], *, effective_date=None,
                  time_rate_pct_per_month: float = 0.0) -> dict:
    """Each style's log price difference from a ranch, measured from area sales
    with a known style: ln(time-adjusted price) ~ ln(above-ground size) + ln(lot)
    + year built + one indicator per style with at least STYLE_MIN_GROUP sales
    (ranches too). Each measured figure is pulled toward the typical one by its
    own uncertainty: typical + (raw - typical) * prior^2 / (prior^2 + se^2).
    Returns {style: {raw, se, n, value}} for the styles measured, plus "n" and
    "reason" when nothing could be measured."""
    rows = [(p, g, s) for p, g, s in time_adjusted_sales(
        sales, effective_date=effective_date, time_rate_pct_per_month=time_rate_pct_per_month)
        if s.get("style") in STYLE_TYPICAL and s.get("gla_basis") != "total"
        and _num(s.get("lot_acres")) and _num(s.get("year_built"))]
    counts: dict = {}
    for _, _, s in rows:
        counts[s["style"]] = counts.get(s["style"], 0) + 1
    out: dict = {"counts": counts, "styles": {}}
    if counts.get("ranch", 0) < STYLE_MIN_GROUP:
        out["reason"] = (f"only {counts.get('ranch', 0)} ranch sales with a known style "
                         f"(< {STYLE_MIN_GROUP}) to measure against")
        return out
    groups = [k for k, v in counts.items() if k != "ranch" and v >= STYLE_MIN_GROUP]
    if not groups:
        out["reason"] = f"no other style has {STYLE_MIN_GROUP} sales with a known style"
        return out
    rows = [r for r in rows if r[2]["style"] in groups or r[2]["style"] == "ranch"]
    X = np.column_stack([np.ones(len(rows)),
                         [math.log(g) for _, g, _ in rows],
                         [math.log(float(s["lot_acres"])) for _, _, s in rows],
                         [float(s["year_built"]) for _, _, s in rows]]
                        + [[1.0 if s["style"] == k else 0.0 for _, _, s in rows] for k in groups])
    y = np.asarray([math.log(p) for p, _, _ in rows])
    if len(rows) <= X.shape[1] + 5:
        out["reason"] = "too few sales for the style model"
        return out
    beta, se, _ = _ols(X, y)
    out["n"] = len(rows)
    for i, k in enumerate(groups):
        b, sb = float(beta[4 + i]), float(se[4 + i])
        if not math.isfinite(sb) or sb <= 0:
            continue
        typ = STYLE_TYPICAL[k]
        v = typ + (b - typ) * STYLE_PRIOR_SD ** 2 / (STYLE_PRIOR_SD ** 2 + sb ** 2)
        out["styles"][k] = {"raw": b, "se": sb, "n": counts[k], "n_ranch": counts["ranch"],
                            "value": min(max(v, STYLE_BOUNDS[0]), STYLE_BOUNDS[1])}
    return out
