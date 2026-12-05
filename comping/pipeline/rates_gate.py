"""Rate gate (KB 14.8 gate 6): build the RateTable for one run.

Sources, in order of preference for each line:
- time: the deal's ``time_series`` index if present; else a trend derived from
  ``area_sales`` (compute.time_trend) applied only when usable, |t| >= 2 and R7
  says the move is material; else Rate time = 0 with the analysis recorded in
  its basis ("trend analysed, no adjustment"). No area sales at all: time stays
  missing and the run stops with a reason.
- gla: compute.gla_rate(area_sales) when usable (source derived, level local, n);
  else the starter sheet row.
- every other line: the starter sheet (rates/starter_rates.yaml, or the file in
  env COMPING_RATES_FILE, or a ``rates`` list inside the deal). Starter rows load
  as source starter_sheet, level local, is_fallback True. A row with value null is
  absent. A line with no rate anywhere stays missing (build_row reports it).

No rate value is ever invented here.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Optional

import yaml

from comping.compute import gla_rate, should_time_adjust, time_trend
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

MIN_T_STAT = 2.0


def allowed_units(line: str) -> tuple[str, ...]:
    if line in EXPECTED_UNITS:
        return EXPECTED_UNITS[line]
    if line.startswith("cond:"):
        return CONDITION_STEP_UNITS
    return ("usd",)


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
    with a problem message (the line then stays missing)."""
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
        if unit not in allowed_units(line):
            problems.append(f"starter row '{line}': unit '{unit}' not in {allowed_units(line)}")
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


def build_rate_table(deal: dict, effective_date: date, *, max_months: float,
                     area_sales: Optional[list[dict]] = None,
                     trend: Optional[dict] = None,
                     sheet: Optional[dict] = None) -> tuple[RateTable, dict]:
    """Assemble the run's RateTable. Returns (table, info) where info carries the
    time decision, the GLA derivation, the time_series (if any), the starter-sheet
    source and any problems."""
    area_sales = list(area_sales if area_sales is not None else deal.get("area_sales") or [])
    sheet = sheet if sheet is not None else sheet_for_deal(deal)
    starter, problems = rates_from_rows(sheet["rows"])
    problems = list(sheet.get("problems", [])) + problems
    info: dict = {"starter_source": sheet.get("source"), "problems": problems}

    rates: list[Rate] = []
    time_rate, series, tinfo = decide_time(deal, area_sales, effective_date, max_months,
                                           trend)
    info["time"] = tinfo
    info["time_series"] = series
    if time_rate is not None:
        rates.append(time_rate)

    gla_info: dict = {"method": "starter sheet"}
    derived_gla: Optional[Rate] = None
    if area_sales:
        tr = float(time_rate.value) if time_rate is not None else 0.0
        g = gla_rate(area_sales, time_rate_pct_per_month=tr, effective_date=effective_date)
        gla_info = {"regression": g}
        if g.get("usable"):
            se = g.get("std_err")
            basis = (f"regression on {g['n']} area sales: {g['rate_usd_per_sf']:.2f} $/sf"
                     + (f", se {se:.2f}" if se is not None else "")
                     + f", median $/sf {g['median_ppsf']:.2f}, controls "
                     + (", ".join(g["controls"]) or "none"))
            if g.get("note"):
                basis += f"; {g['note']}"
            derived_gla = Rate(line="gla", value=float(g["rate_usd_per_sf"]),
                               unit="usd_per_sf", source="derived", level="local",
                               n=g["n"], method=g.get("method"), basis=basis,
                               is_fallback=False)
            gla_info["method"] = "derived"
        else:
            gla_info["method"] = "starter sheet (regression not usable: "\
                                 f"{g.get('note') or 'no detail'})"
    if derived_gla is not None:
        rates.append(derived_gla)

    for r in starter:
        if r.line == "gla" and derived_gla is not None:
            continue
        rates.append(r)
        if r.line == "gla":
            med = (gla_info.get("regression") or {}).get("median_ppsf")
            if med and r.value >= med:
                problems.append(f"starter gla rate {r.value:g} $/sf is not below the area "
                                f"median $/sf {med:.2f} (KB 10.5 #4, 14.9)")
    info["gla"] = gla_info

    settings = sheet.get("settings") or {}
    kw = {}
    if settings.get("gla_threshold_sf") is not None:
        kw["gla_threshold_sf"] = float(settings["gla_threshold_sf"])
    if settings.get("time_round_to") is not None:
        kw["time_round_to"] = float(settings["time_round_to"])
    return RateTable(rates=rates, **kw), info
