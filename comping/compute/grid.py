"""Adjustment grid for one comp (KB 7.1-7.5, 8.8, 13.4).

Transactional lines are applied sequentially (concessions, conditions of sale,
expenditures after purchase, then time on the running price). Property lines are
dollar amounts added to the time-adjusted price, always comp toward subject
(CBS: Comp Better, Subtract).

Pure and deterministic: no I/O.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional

from comping import sizes
from comping.models import (CONDITIONS, Comp, GridLine, GridRow, Rate, RateTable,
                            Subject)

from ._util import (CONDITION_STEP_UNITS, EXPECTED_UNITS, check_unit, clean,
                    round_half_up)

DAYS_PER_MONTH = 30.44  # KB 8.8


# ---------------------------------------------------------------- dates / time

def months_between(start: date, end: date) -> float:
    """Fractional months from ``start`` to ``end`` (days / 30.44, KB 8.8).

    Negative when ``end`` is before ``start``.
    """
    return (end - start).days / DAYS_PER_MONTH


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def time_factor(contract_date: date, effective_date: date, *,
                rate_pct_per_month: Optional[float] = None,
                series: Optional[dict] = None) -> float:
    """Market-conditions factor from contract date to effective date (KB 8.8).

    Exactly one of:
    - ``rate_pct_per_month``: linear, 1 + rate/100 * months.
    - ``series``: {"YYYY-MM": index}; index[effective month] / index[contract month].
      A missing month raises ValueError.
    """
    if (rate_pct_per_month is None) == (series is None):
        raise ValueError("time_factor needs exactly one of rate_pct_per_month or series")
    if series is not None:
        ck, ek = _month_key(contract_date), _month_key(effective_date)
        missing = [k for k in (ck, ek) if k not in series or series[k] is None]
        if missing:
            raise ValueError(f"time series has no index for month(s) {missing}")
        i0, i1 = float(series[ck]), float(series[ek])
        if i0 <= 0 or i1 <= 0:
            raise ValueError("time series index values must be positive")
        return i1 / i0
    return 1.0 + float(rate_pct_per_month) / 100.0 * months_between(contract_date, effective_date)


def cash_equivalent(price: float, concessions_usd: Optional[float],
                    market_reaction: float = 1.0) -> float:
    """Price less concessions times the market's reaction (KB 3.3, 7.1).

    ``concessions_usd`` None (unknown) leaves the price unchanged; the unknown is
    handled in weighting (KB 14.9), never treated as zero support. Negative
    concessions would be a positive adjustment, which is never allowed: ValueError.
    """
    if concessions_usd is None:
        return float(price)
    if concessions_usd < 0:
        raise ValueError("negative concessions would be a positive adjustment (KB 3.3)")
    if market_reaction < 0:
        raise ValueError("concession market reaction must be >= 0")
    return clean(float(price) - float(concessions_usd) * float(market_reaction))


def effective_contract_date(comp: Comp, median_contract_to_close_days: int = 40
                            ) -> tuple[date, bool]:
    """The comp's contract date, or closing date minus the median contract-to-close
    period when unknown (KB 8.8). Returns (date, estimated)."""
    if comp.contract_date is not None:
        return comp.contract_date, bool(comp.contract_date_estimated)
    if comp.closing_date is None:
        raise ValueError(f"comp {comp.comp_id!r} has neither contract nor closing date")
    return comp.closing_date - timedelta(days=median_contract_to_close_days), True


# ---------------------------------------------------------------- helpers

def _has_source_id(comp: Comp) -> bool:
    ids = comp.source_ids or {}
    return any(v not in (None, "") and str(v).strip() for v in ids.values())


def _rate(rates: RateTable, line: str) -> Optional[Rate]:
    r = rates.get(line)
    if r is not None and line in EXPECTED_UNITS:
        check_unit(r, EXPECTED_UNITS[line])
    return r


def _condition_steps(comp_c: str, subj_c: str) -> tuple[list[str], int]:
    """Step rate names between two C ratings and the sign of the adjustment.

    Step names always run worse -> better (``cond:C5->C4``). Comp worse than the
    subject -> +1 (adjust up); comp better -> -1 (adjust down, CBS).
    """
    ci, si = CONDITIONS.index(comp_c), CONDITIONS.index(subj_c)
    if ci == si:
        return [], 0
    lo, hi = sorted((ci, si))           # lo = better index, hi = worse index
    steps = [f"cond:{CONDITIONS[i]}->{CONDITIONS[i - 1]}" for i in range(hi, lo, -1)]
    return steps, (1 if ci > si else -1)


def _fmt(x: float) -> str:
    return f"{x:+,.0f}" if float(x).is_integer() else f"{x:+,.2f}"


# ---------------------------------------------------------------- build_row

def build_row(comp: Comp, subject: Subject, premise: str, effective_date: date,
              rates: RateTable, *, time_series: Optional[dict] = None,
              months_override: Optional[float] = None,
              skip_lines: Optional[set] = None) -> GridRow:
    """Build one comp's adjustment row (KB 7.1, 7.3, 7.5, 13.4).

    Raises ValueError for a comp with no source id (R18), a non-positive sale
    price, negative concessions, or a rate with the wrong unit. Lines that need a
    rate that does not exist are listed in ``row.missing_rates`` (never silently
    zero); lines whose comp or subject value is unknown are listed as
    ``data:<line>``.

    skip_lines (provisional runs only): property lines with no usable rate that
    are left unadjusted on purpose; a difference on one is listed in
    ``row.unadjusted`` instead of ``missing_rates``.
    """
    if not _has_source_id(comp):
        raise ValueError(f"comp {comp.comp_id!r} has no source id; it cannot enter a grid (R18)")
    if comp.sale_price is None or comp.sale_price <= 0:
        raise ValueError(f"comp {comp.comp_id!r} has no positive sale price")

    price = float(comp.sale_price)
    lines: list[GridLine] = []
    missing: list[str] = []
    unadjusted: list[str] = []
    skip = set(skip_lines or ())

    def add(line: str, amount: float, note: str = "", rate_line: Optional[str] = None) -> None:
        amount = clean(amount)
        if amount != 0:
            lines.append(GridLine(line=line, amount=amount, note=note, rate_line=rate_line))

    def miss(name: str) -> None:
        if name not in missing:
            missing.append(name)

    # 1. concessions (cash equivalency)
    if comp.concessions_usd is not None:
        r = _rate(rates, "concessions")
        reaction = float(r.value) if r is not None else 1.0
        cash_eq = cash_equivalent(price, comp.concessions_usd, reaction)
        add("concessions", cash_eq - price,
            f"{comp.concessions_usd:,.0f} concessions x {reaction:g} market reaction",
            "concessions" if r is not None else None)
    else:
        cash_eq = price
    running = cash_eq

    # 2. conditions of sale (percent of cash-equivalent price, KB 7.1 #3)
    if comp.conditions_of_sale_pct is not None:
        amt = clean(cash_eq * float(comp.conditions_of_sale_pct) / 100.0)
        add("conditions_of_sale", amt, f"{comp.conditions_of_sale_pct:g}% of cash-equivalent price")
        running += amt

    # 3. expenditures immediately after purchase (KB 7.1 #4)
    if comp.expenditures_after_usd is not None:
        amt = clean(float(comp.expenditures_after_usd))
        add("expenditures_after", amt, "expenditures after purchase")
        running += amt

    # 4. time (market conditions), sequential on the running price
    contract: Optional[date] = None
    try:
        contract, _est = effective_contract_date(comp)
    except ValueError:
        contract = None
    months: Optional[float] = (float(months_override) if months_override is not None
                               else (months_between(contract, effective_date)
                                     if contract is not None else None))

    time_rate = _rate(rates, "time")
    factor: Optional[float] = None
    time_note = ""
    time_rate_line: Optional[str] = None
    if time_series is not None:
        if contract is None:
            miss("data:time")
        else:
            factor = time_factor(contract, effective_date, series=time_series)
            time_note = (f"index {_month_key(effective_date)} / {_month_key(contract)}"
                         f" = {factor:.4f}")
            time_rate_line = "time_series"
    elif time_rate is not None:
        if float(time_rate.value) == 0.0:
            factor = 1.0                     # analysed, flat: no line, not missing
        elif months is None:
            miss("data:time")
        else:
            factor = 1.0 + float(time_rate.value) / 100.0 * months
            time_note = f"{time_rate.value:g}%/mo x {months:.2f} mo (linear)"
            time_rate_line = "time"
    else:
        miss("time")

    if factor is not None and factor != 1.0:
        amt = round_half_up(running * (factor - 1.0), rates.time_round_to)
        add("time", amt, time_note, time_rate_line)
        running += amt
    time_adjusted = clean(running)

    # 5. property lines, additive on the time-adjusted price (comp -> subject)
    sc = subject.valued_characteristics(premise)
    cc = comp.characteristics
    prop_total = 0.0

    def prop(line: str, amount: float, note: str, rate_line: Optional[str]) -> None:
        nonlocal prop_total
        amount = clean(amount)
        if amount != 0:
            prop_total += amount
            add(line, amount, note, rate_line)

    # location: a supported step carried on the comp
    if comp.location_adj_usd is not None:
        prop("location", float(comp.location_adj_usd),
             comp.location_adj_basis or "location step", None)

    # condition: walk the C ladder
    subj_c = subject.valued_condition(premise)
    if comp.condition is None or subj_c is None:
        miss("condition")
    else:
        if comp.condition not in CONDITIONS or subj_c not in CONDITIONS:
            raise ValueError(f"unknown condition rating {comp.condition!r} / {subj_c!r}")
        steps, sign = _condition_steps(comp.condition, subj_c)
        step_rates = []
        for s in steps:
            r = rates.get(s)
            if r is None:
                miss(s)
            else:
                check_unit(r, CONDITION_STEP_UNITS)
                step_rates.append(r)
        if steps and len(step_rates) == len(steps):
            total = 0.0
            for r in step_rates:
                total += (float(r.value) if r.unit == "usd"
                          else time_adjusted * float(r.value) / 100.0)
            prop("condition", sign * total, f"{comp.condition} -> {subj_c}",
                 "+".join(steps))

    def diff_line(line: str, subj_v, comp_v, rate_line: str, unit_label: str,
                  threshold: float = 0.0) -> None:
        if subj_v is None or comp_v is None:
            miss(f"data:{line}")
            return
        d = float(subj_v) - float(comp_v)
        if d == 0 or abs(d) <= threshold:
            return
        r = _rate(rates, rate_line)
        if r is None and line in skip:
            unadjusted.append(f"{line} {d:+g} {unit_label} (no usable rate; not adjusted)")
            return
        if r is None:
            miss(line)
            return
        prop(line, d * float(r.value), f"{d:+g} {unit_label} @ {r.value:g}", rate_line)

    s_sf, c_sf, basis = sizes.pair(sc, cc)
    if basis == sizes.TOTAL:
        # compared on total finished size (the comp's above-grade size is not on
        # record): the lower level is inside the size, so it is priced at the
        # blend of the above-ground and finished-basement rates, and the
        # finished-basement line is not adjusted again (no double counting)
        d = s_sf - c_sf
        rg, rb = _rate(rates, "gla"), _rate(rates, "bsmt_finish")
        if abs(d) > (rates.gla_threshold_sf or 0.0):
            if rg is None:
                miss("gla")
            else:
                v = (float(rg.value) + float(rb.value)) / 2.0 if rb is not None \
                    else float(rg.value) * 0.75
                prop("gla", d * v, f"{d:+g} sf total finished (incl. lower level) @ {v:g} "
                     "(blend of the above-ground and finished-basement rates); the finished "
                     "basement is inside this size, so it is not adjusted separately", "gla")
    else:
        diff_line("gla", s_sf, c_sf, "gla", "sf", rates.gla_threshold_sf or 0.0)
    diff_line("bath_full", sc.baths_full, cc.baths_full, "bath_full", "full bath")
    diff_line("bath_half", sc.baths_half, cc.baths_half, "bath_half", "half bath")
    bsrc = getattr(comp, "bsmt_source", None) or {}
    if basis != sizes.TOTAL:
        diff_line("bsmt_finish", sc.bsmt_finished_sf, cc.bsmt_finished_sf, "bsmt_finish",
                  "finished bsmt sf" + (f" ({bsrc['note']})" if bsrc.get("note") and bsrc.get(
                      "basis") in ("owner", "stated", "listing", "photos", "estimate", "assumed") else ""))
    diff_line("garage_stall", sc.garage_stalls, cc.garage_stalls, "garage_stall", "stall")

    # house style: only when both styles are known and differ; each style's
    # log difference from a ranch (measured per deal or typical)
    if sc.style and cc.style and sc.style != cc.style:
        from comping.style import LABEL
        def _sv(s):
            if s == "ranch":
                return 0.0, None
            r = rates.get(f"style:{s}")
            return (float(r.value), r) if r is not None else (None, None)
        vs, rs = _sv(sc.style)
        vc, rc = _sv(cc.style)
        if vs is None or vc is None:
            unadjusted.append(f"style {LABEL[cc.style]} comp vs {LABEL[sc.style]} subject "
                              "(no style figure; not adjusted)")
        else:
            pct = math.exp(vs - vc) - 1.0
            typ = any(r is not None and r.source == "default" for r in (rs, rc))
            used = "+".join(f"style:{s}" for s in (sc.style, cc.style) if s != "ranch")
            prop("style", time_adjusted * pct,
                 f"{LABEL[cc.style]} compared with a {LABEL[sc.style]}: {pct * 100:+.1f}% ("
                 + ("typical difference applied" if typ else "measured in this market") + ")",
                 used)

    # lot size: a log effect with caps (no credit past 2 acres or 4x the comp's
    # lot); never for condos or zero-lot-line homes. Unknown lot: no line.
    lr = _rate(rates, "lot")
    if lr is not None and not ({sc.attachment, cc.attachment} & {"condo", "zero_lot_line"}):
        from .rates import LOT_MAX_PCT, LOT_MAX_RATIO, lot_factor
        lf = lot_factor(sc.lot_acres, cc.lot_acres)
        if lf is not None:
            raw_pct = math.exp(float(lr.value) * lf) - 1.0
            pct = max(-LOT_MAX_PCT, min(LOT_MAX_PCT, raw_pct))
            prop("lot", time_adjusted * pct,
                 f"lot {sc.lot_acres:.2f} vs {cc.lot_acres:.2f} acres: {pct * 100:+.1f}% "
                 f"(elasticity {float(lr.value):.3f}"
                 + (", capped" if pct != raw_pct or max(sc.lot_acres, cc.lot_acres) > 2.0 or
                    max(sc.lot_acres, cc.lot_acres) / min(sc.lot_acres, cc.lot_acres)
                    > LOT_MAX_RATIO else "") + ")", "lot")

    # attachment: zero lot line (1) vs detached (0). Only a measured rate is
    # applied; otherwise the difference is listed as unadjusted (the run flags it
    # and caps the grade). Condo / unknown on either side: no line.
    ind = {"zero_lot_line": 1, "detached": 0}
    sa, ca = ind.get(sc.attachment), ind.get(cc.attachment)
    if sa is not None and ca is not None and sa != ca:
        d = sa - ca
        r = _rate(rates, "attached")
        what = f"{cc.attachment} comp -> {sc.attachment} subject"
        if r is None:
            unadjusted.append(f"attached {d:+d} ({what}; no measured rate; not adjusted)")
        else:
            prop("attached", d * float(r.value), f"{what} @ {r.value:,.0f}", "attached")

    # 6. totals
    adjusted = clean(time_adjusted + prop_total)
    net = clean(adjusted - price)
    gross = clean(sum(abs(gl.amount) for gl in lines))   # never netted (KB 13.4)
    return GridRow(
        comp_id=comp.comp_id,
        sale_price=price,
        cash_equivalent=clean(cash_eq),
        time_adjusted=time_adjusted,
        adjusted=adjusted,
        lines=lines,
        net=net,
        gross=gross,
        net_pct=net / price,
        gross_pct=gross / price,
        lines_adjusted=sum(1 for gl in lines if gl.amount != 0),
        missing_rates=missing,
        size_basis=basis,
        months=months,
        unadjusted=unadjusted,
    )


def used_rate_lines(rows: list[GridRow]) -> set[str]:
    """Rate lines actually used by grid lines (for apply_caps ``used_lines``).

    The condition line records its steps joined with '+'. The pseudo rate line
    ``time_series`` (an index ratio, not a Rate) is excluded.
    """
    out: set[str] = set()
    for row in rows:
        for gl in row.lines:
            if gl.rate_line:
                for part in gl.rate_line.split("+"):
                    if part and part != "time_series":
                        out.add(part)
    return out
