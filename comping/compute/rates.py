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
    xs, ys, gs = [], [], []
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
    if n >= 6 and float(np.var(gs)) > 0.0:
        X = np.column_stack([np.ones(n), np.asarray(xs), np.asarray(gs)])
    else:
        X = np.column_stack([np.ones(n), np.asarray(xs)])
        ys = [y - g for y, g in zip(ys, gs)]          # ln(price/gla) when size cannot be fitted
    beta, se, _dof = _ols(X, np.asarray(ys))
    b, sb = float(beta[1]), float(se[1])
    rate = (math.exp(b) - 1.0) * 100.0
    res["rate_pct_per_month"] = rate
    res["std_err"] = sb * math.exp(b) * 100.0 if math.isfinite(sb) else None
    res["t_stat"] = (b / sb) if sb and math.isfinite(sb) and sb > 0 else None
    if n < min_n:
        notes.append(f"n={n} < min_n={min_n}: not usable")
    else:
        res["usable"] = True
    res["note"] = "; ".join(notes)
    return res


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
