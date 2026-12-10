"""Rate gate (KB 14.8 gate 6): build the RateTable for one run.

Sources, in order of preference for each line:
- time: the deal's ``time_series`` index if present; else a trend derived from
  ``area_sales`` (compute.time_trend) applied only when usable, |t| >= 2 and R7
  says the move is material; else Rate time = 0 with the analysis recorded in
  its basis ("trend analysed, no adjustment"). No area sales at all: time stays
  missing and the run stops with a reason.
- property lines (gla, bath_full, bath_half, bsmt_finish, garage_stall and the
  condition steps), KB 8.9 steps 3, 5, 6, 9:
  1. derived for this run from the subject's own area sales with
     compute.feature_rates (one log-price model, percent effects converted to
     dollars at the subject's price level), when the line is usable
     (source derived, level local, is_fallback False);
  2. else the starter sheet row, if it has a value (is_fallback True: caps the
     grade, R20). A row may be in dollars (usd / usd_per_sf) or a percent of the
     subject price level (unit pct_of_value), converted here to dollars;
  3. else missing (build_row reports it and the run stops naming the line).
  Condition steps: one derived per-step percent applies to every step equally,
  except steps the starter sheet gives explicitly (those rows are used as given).
- concessions: starter sheet only (a market reaction ratio).

The price level is the median time-adjusted price of area sales within +/-25%
of the subject's GLA if there are at least 10 of them, else the whole-sample
median (compute.subject_price_level). Which one was used is recorded in
info["price_level"] and in each converted rate's basis.

Starter sheet: rates/starter_rates.yaml, or the file in env COMPING_RATES_FILE,
or a ``rates`` list inside the deal. A row with value null is absent.

No rate value is ever invented here.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Optional

import yaml

from comping.compute import (feature_rates, should_time_adjust, subject_price_level,
                             time_trend)
from comping.compute._util import CONDITION_STEP_UNITS, EXPECTED_UNITS
from comping.models import Rate, RateTable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RATES_FILE = PROJECT_ROOT / "rates" / "starter_rates.yaml"

CONDITION_STEPS = ["cond:C6->C5", "cond:C5->C4", "cond:C4->C3", "cond:C3->C2",
                   "cond:C2->C1"]
# Every line the starter sheet can supply (time is never a starter line: it comes
# from the market gate).
STARTER_LINES = ["concessions", "gla", "bath_full", "bath_half", "bsmt_finish",
                 "garage_stall", *CONDITION_STEPS]
# Lines whose absence never stops a run: build_row uses a market reaction of 1.0
# for concessions when no rate exists (KB 3.3).
OPTIONAL_LINES = {"concessions"}
# Property lines derived per deal by compute.feature_rates (condition maps to the steps).
DERIVED_LINES = ["gla", "bath_full", "bath_half", "bsmt_finish", "garage_stall"]
# Derived only, never from the starter sheet: the zero-lot-line vs detached
# difference. With no usable derived rate the grid leaves it unadjusted (flagged,
# grade capped) instead of stopping the run.
DERIVED_ONLY_LINES = ["attached"]
PCT_OF_VALUE = "pct_of_value"

MIN_T_STAT = 2.0


def allowed_units(line: str) -> tuple[str, ...]:
    """Units the grid accepts for a line (what a Rate must carry)."""
    if line in EXPECTED_UNITS:
        return EXPECTED_UNITS[line]
    if line.startswith("cond:"):
        return CONDITION_STEP_UNITS
    return ("usd",)


def sheet_units(line: str) -> tuple[str, ...]:
    """Units a starter row may use: the grid's units, plus pct_of_value for every
    property line (percent of the subject price level, per unit of the line)."""
    if line == "concessions":
        return allowed_units(line)
    return allowed_units(line) + (PCT_OF_VALUE,)


def dollar_unit(line: str) -> str:
    """The dollar unit the grid expects for a line."""
    return allowed_units(line)[0]


def starter_rates_path() -> Path:
    env = os.environ.get("COMPING_RATES_FILE")
    return Path(env) if env else DEFAULT_RATES_FILE


def load_starter_sheet(path: Optional[os.PathLike | str] = None) -> dict:
    """Read the starter sheet. Returns {rows, settings, source, problems}."""
    p = Path(path) if path else starter_rates_path()
    if not p.is_file():
        return {"rows": [], "settings": {}, "source": str(p),
                "problems": [f"starter sheet not found: {p}"]}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        return {"rows": [], "settings": {}, "source": str(p),
                "problems": [f"starter sheet unreadable ({p}): {e}"]}
    if not isinstance(data, dict):
        return {"rows": [], "settings": {}, "source": str(p),
                "problems": [f"starter sheet {p} is not a mapping"]}
    rows = data.get("rates") or []
    settings = {k: data.get(k) for k in ("gla_threshold_sf", "time_round_to") if k in data}
    return {"rows": list(rows), "settings": settings, "source": str(p), "problems": []}


def sheet_for_deal(deal: dict) -> dict:
    """The starter sheet for a deal: its own ``rates`` list if given, else the file."""
    if isinstance(deal.get("rates"), list):
        settings = dict(deal.get("rate_settings") or {})
        return {"rows": list(deal["rates"]), "settings": settings, "source": "deal file",
                "problems": []}
    sheet = load_starter_sheet()
    if deal.get("rate_settings"):
        sheet["settings"].update(deal["rate_settings"])
    return sheet


def rates_from_rows(rows: list[dict]) -> tuple[list[Rate], list[str]]:
    """Convert starter rows to Rates. value null -> absent. Bad rows are dropped
    with a problem message (the line then stays missing). A pct_of_value row is
    returned as is; build_rate_table converts it to dollars at the price level."""
    out: list[Rate] = []
    problems: list[str] = []
    seen: set[str] = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not row.get("line"):
            problems.append(f"starter row {i}: no line name")
            continue
        line = str(row["line"])
        if line == "time":
            problems.append("starter row 'time' ignored: time comes from the market gate")
            continue
        if line not in STARTER_LINES:
            problems.append(f"starter row '{line}': unknown line, ignored")
            continue
        if row.get("value") is None:
            continue
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            problems.append(f"starter row '{line}': value {row['value']!r} is not a number")
            continue
        unit = row.get("unit") or allowed_units(line)[0]
        if unit not in sheet_units(line):
            problems.append(f"starter row '{line}': unit '{unit}' not in {sheet_units(line)}")
            continue
        if line in seen:
            problems.append(f"starter row '{line}': duplicate, first row kept")
            continue
        seen.add(line)
        basis = row.get("basis")
        if row.get("entered_by"):
            basis = f"{basis or 'no basis given'} (entered by {row['entered_by']})"
        out.append(Rate(line=line, value=value, unit=unit,
                        source=row.get("source") or "starter_sheet",
                        level=row.get("level") or "local",
                        n=row.get("n"), method=row.get("method") or "starter sheet",
                        basis=basis,
                        is_fallback=bool(row.get("is_fallback", True))))
    return out, problems


def missing_starter_lines(rows: list[dict]) -> list[str]:
    """Starter lines with no usable value (for `comping rates check`)."""
    have = {r.line for r in rates_from_rows(rows)[0]}
    return [ln for ln in STARTER_LINES if ln not in have]


BSMT_MAX_SHARE = 0.5       # round 5: finished basement sq ft worth at most half an above-grade sq ft


def _guard_basement(rates: list, info: dict) -> None:
    """Round 5: a finished-basement rate above half the above-grade size rate
    (both in $/sq ft) is capped there: finished space below grade sells for
    less than space above it, and a noisy fit (a $160/sq ft basement against
    a $113/sq ft living area) would swamp the value."""
    g = next((r for r in rates if r.line == "gla"), None)
    for i, r in enumerate(rates):
        if r.line != "bsmt_finish" or g is None or float(g.value) <= 0:
            continue
        cap = BSMT_MAX_SHARE * float(g.value)
        if float(r.value) > cap:
            rates[i] = Rate(line=r.line, value=cap, unit=r.unit, source=r.source, level=r.level,
                            n=r.n, method=r.method, is_fallback=r.is_fallback,
                            basis=(f"{r.basis}; capped at {BSMT_MAX_SHARE:.0%} of the size rate "
                                   f"(${float(g.value):,.0f}/sf): ${cap:,.0f}/sf instead of "
                                   f"${float(r.value):,.0f}/sf"))
            (info.setdefault("lines", {}).setdefault("bsmt_finish", {}))["capped"] = True


SHRINK_PRIOR_PCT = 0.5     # prior sd of a market's monthly trend, %/mo (round 5)


def decide_time(deal: dict, area_sales: list[dict], effective_date: date,
                max_months: float, trend: Optional[dict] = None
                ) -> tuple[Optional[Rate], Optional[dict], dict]:
    """Time decision. Returns (time Rate or None, time_series or None, info)."""
    series = deal.get("time_series")
    if series:
        return None, dict(series), {"method": "index series supplied with the deal",
                                    "months": len(series)}
    if not area_sales:
        return None, None, {"method": "none",
                            "note": "no time_series and no area_sales: time not analysed"}
    tt = trend if trend is not None else time_trend(area_sales, effective_date)
    info = {"trend": tt, "max_months_used_comps": max_months}
    if not tt.get("n"):
        info.update(method="none", note="no area sales inside the trend window")
        return None, None, info
    rate, t, n = tt.get("rate_pct_per_month"), tt.get("t_stat"), tt.get("n")
    se = tt.get("std_err")
    if rate is not None and se is not None and tt.get("usable"):
        # round 5: the trend shrunk toward flat by its own precision (prior sd
        # SHRINK_PRIOR_PCT %/mo): used only for comps older than 12 months
        k = SHRINK_PRIOR_PCT ** 2 / (SHRINK_PRIOR_PCT ** 2 + float(se) ** 2)
        info["shrunk_rate_pct_per_month"] = round(float(rate) * k, 3)
        info["shrink_factor"] = round(k, 3)
    r7 = rate is not None and should_time_adjust(rate, max_months)
    apply = bool(tt.get("usable")) and t is not None and abs(t) >= MIN_T_STAT and r7
    rtxt = "n/a" if rate is None else f"{rate:.3f}%/mo"
    ttxt = "n/a" if t is None else f"{t:.2f}"
    if apply:
        basis = (f"OLS trend on area sales: {rtxt}, t={ttxt}, n={n}, se="
                 f"{tt.get('std_err'):.3f}; R7 met over {max_months:.1f} mo")
        if tt.get("note"):
            basis += f"; {tt['note']}"
        info["method"] = "derived trend applied"
        return (Rate(line="time", value=float(rate), unit="pct_per_month", source="derived",
                     level="local", n=n, method=tt.get("method"), basis=basis,
                     is_fallback=False), None, info)
    why = []
    if not tt.get("usable"):
        why.append("trend not usable" + (f" ({tt['note']})" if tt.get("note") else ""))
    if t is None or abs(t) < MIN_T_STAT:
        why.append(f"abs(t) < {MIN_T_STAT:g}")
    if not r7:
        why.append(f"R7 not met over {max_months:.1f} mo")
    basis = (f"trend analysed, no adjustment: rate {rtxt}, t={ttxt}, n={n}; "
             + "; ".join(why))
    info["method"] = "trend analysed, no adjustment"
    return (Rate(line="time", value=0.0, unit="pct_per_month", source="derived",
                 level="local", n=n, method=tt.get("method"), basis=basis,
                 is_fallback=False), None, info)


def _fmt_usd(x: float) -> str:
    return f"${x:,.2f}" if abs(x) < 100 else f"${x:,.0f}"


def _pl_text(pl: dict) -> str:
    where = ("subject GLA band" if pl.get("basis") == "subject_gla_band" else "whole sample")
    return f"price level {_fmt_usd(pl['price_level'])} ({where} median, n={pl['n']})"


def _convert_pct_row(r: Rate, pl: dict, problems: list[str]) -> Optional[Rate]:
    """A starter row in pct_of_value -> a dollar Rate at the price level."""
    if r.unit != PCT_OF_VALUE:
        return r
    if not pl or not pl.get("price_level"):
        problems.append(f"starter row '{r.line}' is a percent of value but there is no price "
                        "level (no area sales): line left missing")
        return None
    usd = float(r.value) / 100.0 * float(pl["price_level"])
    unit = dollar_unit(r.line)
    per = "/sf" if unit == "usd_per_sf" else ""
    basis = (f"starter sheet {r.value:g}% of value{per} x {_pl_text(pl)} = {_fmt_usd(usd)}{per}"
             + (f"; {r.basis}" if r.basis else ""))
    return Rate(line=r.line, value=usd, unit=unit, source=r.source, level=r.level, n=r.n,
                method=(r.method or "starter sheet") + " (pct_of_value converted)",
                basis=basis, is_fallback=r.is_fallback)


def _derived_basis(line: str, L: dict, fr: dict, pl_txt: str) -> str:
    t = L.get("t_stat")
    se = L.get("pct_se")
    if line == "gla":
        eff = (f"elasticity {L['elasticity']:.3f} (se {L['coef_se']:.3f}), t={t:.2f}, n={L['n']}; "
               f"x {pl_txt} / median GLA {fr['level_gla']:,.0f} sf = "
               f"{_fmt_usd(L['value_usd'])}/sf marginal (sample median $/sf "
               f"{fr['median_ppsf']:.2f})")
    else:
        what = {"bath_full": "per full bath", "bath_half": "per half bath",
                "garage_stall": "per stall", "bsmt_finish": "per finished sf",
                "condition": "per condition step",
                "attached": "zero lot line vs detached"}[line]
        pct = f"{L['pct']:+.4f}%" if line == "bsmt_finish" else f"{L['pct']:+.2f}%"
        sep = f" (se {se:.4f})" if (se is not None and line == "bsmt_finish") else (
            f" (se {se:.2f})" if se is not None else "")
        eff = (f"{pct} {what}{sep}, t={t:.2f}, n={L['n']}; x {pl_txt} = "
               f"{_fmt_usd(L['value_usd'])}{'/sf' if line == 'bsmt_finish' else ''}")
    txt = f"log-price model on area sales: {eff}"
    chk = L.get("check") or {}
    if chk.get("available"):
        cv = chk["pct"]
        ctxt = (f"elasticity {cv:.3f}" if line == "gla" else
                (f"{cv:+.4f}%" if line == "bsmt_finish" else f"{cv:+.2f}%"))
        txt += f"; grouped-data check {ctxt} ({_fmt_usd(chk['value_usd'])})"
    if L.get("check_note"):
        txt += f": {L['check_note']}"
    if L.get("weak_support"):
        txt += " [weak support]"
    trim = (fr or {}).get("trim") or {}
    if trim.get("applied") or trim.get("over_cap"):
        txt += f"; {trim['note']}"
    if line == "condition" and L.get("observed_range"):
        lo, hi = L["observed_range"]
        txt += f"; conditions observed {lo}..{hi}, same percent applied to every step"
    return txt


def _line_view(line: str, L: dict) -> dict:
    """The summary of one feature line kept in info["lines"] (for the memo)."""
    chk = L.get("check") or {}
    return {"pct": L.get("pct"), "pct_unit": L.get("pct_unit"), "pct_se": L.get("pct_se"),
            "elasticity": L.get("elasticity"), "t_stat": L.get("t_stat"), "n": L.get("n"),
            "value_usd": L.get("value_usd"), "usable": L.get("usable"),
            "reason": L.get("reason"), "weak_support": L.get("weak_support"),
            "check_pct": chk.get("pct"), "check_usd": chk.get("value_usd"),
            "check_method": chk.get("method"), "check_note": L.get("check_note")}


BATH_MAX_SHARE = 0.08     # one full bath is never worth more than 8% of the price level
HALF_BATH_MAX = 0.5       # a half bath is never worth more than half a full bath


def _guard_baths(rates: list, flines: dict, pl: dict, info: dict) -> None:
    """Bath rates from the log-price model can absorb size and quality (seen:
    $94k a full bath, a half bath worth more than a full one). In place:
    a fitted rate that fails its own grouped-data check takes the check value
    (when smaller and positive); a full bath is capped at BATH_MAX_SHARE of the
    price level; a half bath at HALF_BATH_MAX of the full bath. Each change is
    written into the rate's basis and info["lines"]."""
    import dataclasses
    level = (pl or {}).get("price_level")
    idx = {r.line: i for i, r in enumerate(rates)}

    def put(line, value, why):
        i = idx[line]
        r = rates[i]
        rates[i] = dataclasses.replace(r, value=float(value),
                                       basis=f"{r.basis or ''}; {why}".lstrip("; "))
        v = info["lines"].setdefault(line, {})
        v["guard"] = why
        v["value_before_guard"] = r.value

    for line in ("bath_full", "bath_half"):
        if line not in idx or rates[idx[line]].source != "derived":
            continue
        L = flines.get(line) or {}
        chk = (L.get("check") or {}).get("value_usd")
        r = rates[idx[line]]
        if L.get("weak_support") and chk and 0 < chk < r.value:
            put(line, chk, f"fails its grouped-data check: the check value "
                           f"{_fmt_usd(chk)} is used instead of {_fmt_usd(r.value)}")
    if "bath_full" in idx and level:
        cap = BATH_MAX_SHARE * float(level)
        if rates[idx["bath_full"]].value > cap:
            put("bath_full", cap, f"capped at {BATH_MAX_SHARE:.0%} of the price level "
                                  f"({_fmt_usd(cap)}): a bath cannot carry more of the value")
    if "bath_half" in idx:
        full = rates[idx["bath_full"]].value if "bath_full" in idx else (
            BATH_MAX_SHARE * float(level) if level else None)
        if full and rates[idx["bath_half"]].value > HALF_BATH_MAX * full:
            put("bath_half", HALF_BATH_MAX * full,
                f"capped at half a full bath ({_fmt_usd(HALF_BATH_MAX * full)})")


def build_rate_table(deal: dict, effective_date: date, *, max_months: float,
                     area_sales: Optional[list[dict]] = None,
                     trend: Optional[dict] = None,
                     sheet: Optional[dict] = None,
                     subject_gla: Optional[float] = None,
                     min_n: int = 30) -> tuple[RateTable, dict]:
    """Assemble the run's RateTable. Returns (table, info) where info carries the
    time decision, the price level, the feature-rate model, a per-line summary of
    the source decision (info["lines"]), the time_series (if any), the
    starter-sheet source and any problems.

    ``subject_gla`` is the subject's GLA for the premise being valued (sets the
    price level); None reads it from deal["subject"] for deal["premise"].
    """
    area_sales = list(area_sales if area_sales is not None else deal.get("area_sales") or [])
    sheet = sheet if sheet is not None else sheet_for_deal(deal)
    starter, problems = rates_from_rows(sheet["rows"])
    problems = list(sheet.get("problems", [])) + problems
    info: dict = {"starter_source": sheet.get("source"), "problems": problems, "lines": {}}

    rates: list[Rate] = []
    time_rate, series, tinfo = decide_time(deal, area_sales, effective_date, max_months,
                                           trend)
    info["time"] = tinfo
    info["time_series"] = series
    if time_rate is not None:
        rates.append(time_rate)

    if subject_gla is None:
        sub = deal.get("subject") if isinstance(deal.get("subject"), dict) else {}
        chars = (sub.get("post_rehab") if deal.get("premise") == "arv"
                 and sub.get("post_rehab") else sub.get("characteristics")) or {}
        subject_gla = chars.get("gla_sf") if isinstance(chars, dict) else None

    # price level and the one log-price model (KB 8.9 steps 3, 5)
    tr = float(time_rate.value) if time_rate is not None else 0.0
    pl: dict = {}
    fr: Optional[dict] = None
    # the size model is fit on one basis: above-grade sizes only (an MLS total
    # that counts the finished lower level is left out of the fit)
    fit_sales = [s for s in (area_sales or []) if s.get("gla_basis") != "total"]
    if fit_sales:
        pl = subject_price_level(fit_sales, subject_gla, effective_date=effective_date,
                                 time_rate_pct_per_month=tr)
        fr = feature_rates(fit_sales, effective_date=effective_date,
                           time_rate_pct_per_month=tr, price_level=pl.get("price_level"),
                           level_gla=pl.get("median_gla"), min_n=min_n)
    # attachment study: when the deal carries sales from other towns
    # (attachment_sales, from a wider twin-home pull), the attached line comes
    # from one model on the subject town's area sales plus those, with a town
    # indicator per town; every other line stays from the subject town alone.
    extra_att = [a for a in (deal.get("attachment_sales") or []) if isinstance(a, dict)]
    if fr is not None and extra_att:
        town = (deal.get("subject") or {}).get("city") or "subject town"
        pool = [dict(a, town=a.get("town") or town) for a in fit_sales] + extra_att
        fa = feature_rates(pool, effective_date=effective_date, time_rate_pct_per_month=tr,
                           price_level=pl.get("price_level"), level_gla=pl.get("median_gla"),
                           min_n=min_n, group_field="town")
        La = dict(fa["lines"]["attached"])
        La["reason"] = ((La.get("reason") or "") + f"; attachment study across towns "
                        f"({', '.join(f'{k} {v}' for k, v in sorted(fa.get('groups', {}).items()))}), "
                        "town indicators in the model").lstrip("; ")
        fr["lines"]["attached"] = La
        fr["attachment_study"] = {"n": fa["n"], "groups": fa.get("groups"),
                                  "regressors": fa["regressors"]}
    info["price_level"] = pl or {"price_level": None, "basis": None,
                                 "note": "no area sales: no price level"}
    info["features"] = fr
    pl_txt = _pl_text(pl) if pl.get("price_level") else ""
    flines = (fr or {}).get("lines") or {}

    by_line: dict[str, Rate] = {}
    for r in starter:
        conv = _convert_pct_row(r, pl, problems)
        if conv is not None:
            by_line[r.line] = conv

    def derived(line: str, L: dict, value: float, rate_line: str) -> Rate:
        return Rate(line=rate_line, value=float(value), unit=dollar_unit(rate_line),
                    source="derived", level="local", n=L["n"], method=fr["method"],
                    basis=_derived_basis(line, L, fr, pl_txt), is_fallback=False)

    def why_not(L: Optional[dict]) -> str:
        if fr is None:
            return "no area sales"
        return (L or {}).get("reason") or "not derived"

    for line in DERIVED_LINES:
        L = flines.get(line)
        view = _line_view(line, L) if L else {}
        if L and L.get("usable"):
            rates.append(derived(line, L, L["value_usd"], line))
            view["source"] = "derived"
        elif line in by_line:
            rates.append(by_line[line])
            view["source"] = "starter_sheet"
            view["why_not_derived"] = why_not(L)
        else:
            view["source"] = "missing"
            view["why_not_derived"] = why_not(L)
        info["lines"][line] = view

    _guard_baths(rates, flines, pl, info)
    _guard_basement(rates, info)

    for line in DERIVED_ONLY_LINES:
        L = flines.get(line)
        view = _line_view(line, L) if L else {}
        view["n_group"] = (L or {}).get("n_group")
        if L and L.get("usable"):
            rates.append(derived(line, L, L["value_usd"], line))
            view["source"] = "derived"
        else:
            view["source"] = "missing"
            view["why_not_derived"] = why_not(L)
        info["lines"][line] = view

    lot = (fr or {}).get("lot") or {}
    lview = {k: lot.get(k) for k in ("raw", "se", "elasticity", "n", "reason", "check",
                                     "weak_support", "observed_range")}
    if lot.get("usable"):
        rates.append(Rate(line="lot", value=float(lot["elasticity"]), unit="elasticity",
                          source="derived", level="local", n=lot["n"], method=fr["method"],
                          basis=(f"lot-size effect measured from {lot['n']} area sales "
                                 f"({lot['raw']:+.3f} to within about {lot['se']:.3f}); "
                                 f"counted as {lot['elasticity']:.3f} after allowing for that "
                                 "uncertainty and for location riding along with lot size "
                                 "(at most 0.08): doubling the lot adds about "
                                 f"{(2 ** lot['elasticity'] - 1) * 100:.1f}%"
                                 + ("; grouped check disagrees (weak support)"
                                    if lot.get("weak_support") else "")),
                          is_fallback=False))
        lview["source"] = "derived"
    else:
        lview["source"] = "missing"
        lview["why_not_derived"] = lot.get("reason") or why_not(None)
    info["lines"]["lot"] = lview

    if fit_sales:
        from comping.compute.rates import style_effects
        from comping.style import LABEL
        se_ = style_effects(fit_sales, effective_date=effective_date,
                            time_rate_pct_per_month=tr)
        info["style"] = se_
        for k, v in se_["styles"].items():
            rates.append(Rate(line=f"style:{k}", value=float(v["value"]), unit="log_vs_ranch",
                              source="derived", level="local", n=v["n"] + v["n_ranch"],
                              method="ols ln(price) ~ ln(above-ground size) + ln(lot) + "
                                     "year built + style",
                              basis=(f"{LABEL[k]} vs ranch measured from {v['n']} {LABEL[k]} and "
                                     f"{v['n_ranch']} ranch sales: {v['raw'] * 100:+.1f}% to "
                                     f"within about {v['se'] * 100:.1f}%; counted as "
                                     f"{v['value'] * 100:+.1f}% after allowing for that "
                                     "uncertainty"),
                              is_fallback=False))

    Lc = flines.get("condition")
    cview = _line_view("condition", Lc) if Lc else {}
    cview["steps"] = {}
    for step in CONDITION_STEPS:
        if step in by_line:
            rates.append(by_line[step])
            cview["steps"][step] = "starter_sheet"
        elif Lc and Lc.get("usable"):
            rates.append(derived("condition", Lc, Lc["value_usd"], step))
            cview["steps"][step] = "derived"
        else:
            cview["steps"][step] = "missing"
    if not (Lc and Lc.get("usable")):
        cview["why_not_derived"] = why_not(Lc)
    info["lines"]["condition"] = cview

    if "concessions" in by_line:
        rates.append(by_line["concessions"])

    # starter GLA sanity check against the area's median $/sf (KB 10.5 #4, 14.9)
    g = next((r for r in rates if r.line == "gla"), None)
    med = (fr or {}).get("median_ppsf")
    if g is not None and g.source != "derived" and med and g.value >= med:
        problems.append(f"starter gla rate {g.value:g} $/sf is not below the area "
                        f"median $/sf {med:.2f} (KB 10.5 #4, 14.9)")
    info["gla"] = {"method": info["lines"]["gla"]["source"],
                   "model": flines.get("gla")}

    settings = sheet.get("settings") or {}
    kw = {}
    if settings.get("gla_threshold_sf") is not None:
        kw["gla_threshold_sf"] = float(settings["gla_threshold_sf"])
    if settings.get("time_round_to") is not None:
        kw["time_round_to"] = float(settings["time_round_to"])
    return RateTable(rates=rates, **kw), info
