"""Quality checks on a grid: tightening, sensitivity, gross flags, bracketing
(KB 6.4, 8.5, 10.1, 13.5). Pure, no I/O."""
from __future__ import annotations

from dataclasses import replace
from typing import Iterable, Optional

import numpy as np

from comping.models import CONDITIONS, Comp, GridRow, Rate, RateTable, Subject

from ._util import EXPECTED_UNITS, clean
from .grid import build_row


def _spread(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    a = np.asarray(values, dtype=float)
    return clean(float(a.max() - a.min())), float(a.std())   # population std


def tightening_test(unadjusted: list[float], adjusted: list[float]) -> dict:
    """Did the adjustments bring the indications closer together? (KB 8.5)

    ``tightened`` is True when the adjusted range is strictly narrower than the
    unadjusted range. ``widened`` (extra key) is True when it is strictly wider,
    which is the KB 14.8 gate 8 stop condition.
    """
    ur, us = _spread(list(unadjusted))
    ar, as_ = _spread(list(adjusted))
    return {
        "unadj_range": ur,
        "adj_range": ar,
        "unadj_std": us,
        "adj_std": as_,
        "tightened": ar < ur,
        "widened": ar > ur,
    }


def sensitivity(comps: list[Comp], subject: Subject, premise: str, effective_date,
                rates: RateTable, line: str, candidate_values: Iterable[float], *,
                exclude: Iterable[str] = (), **build_kw) -> list[dict]:
    """Re-run the grid with each candidate value of Rate ``line`` (KB 8.5, 13.5).

    ``build_kw`` is passed to build_row; ``months_override`` may be a dict
    {comp_id: months} or a single number. Returns one dict per candidate:
    {value, adjusted: {comp_id: price}, range_all, range_excl, std_all, std_excl}.
    If ``line`` has no Rate in the table, one is created with the line's usual unit.
    """
    excl = set(exclude)
    base = rates.get(line)
    months_kw = build_kw.pop("months_override", None)
    out = []
    for v in candidate_values:
        if base is not None:
            new_rate = replace(base, value=float(v))
        else:
            unit = EXPECTED_UNITS.get(line, ("usd",))[0]
            new_rate = Rate(line=line, value=float(v), unit=unit, source="manual",
                            method="sensitivity candidate")
        new_rates = [r for r in rates.rates if r.line != line] + [new_rate]
        rt = replace(rates, rates=new_rates)
        adjusted: dict[str, float] = {}
        for c in comps:
            m = months_kw.get(c.comp_id) if isinstance(months_kw, dict) else months_kw
            row = build_row(c, subject, premise, effective_date, rt,
                            months_override=m, **build_kw)
            adjusted[c.comp_id] = row.adjusted
        all_vals = list(adjusted.values())
        ex_vals = [p for cid, p in adjusted.items() if cid not in excl]
        ra, sa = _spread(all_vals)
        re_, se = _spread(ex_vals)
        out.append({"value": float(v), "adjusted": adjusted, "range_all": ra,
                    "range_excl": re_, "std_all": sa, "std_excl": se})
    return out


def gross_flags(rows: list[GridRow]) -> dict:
    """Gross % as a reliability flag, not pass/fail (KB 10.1, R8)."""
    out: dict[str, Optional[str]] = {}
    for r in rows:
        if r.gross_pct > 0.40:
            out[r.comp_id] = ">40%: support only"
        elif r.gross_pct > 0.25:
            out[r.comp_id] = ">25%: explain"
        else:
            out[r.comp_id] = None
    return out


def _feature_value(feature: str, ch, condition: Optional[str]):
    """Numeric value where larger = superior."""
    if feature == "gla":
        return ch.gla_sf
    if feature == "condition":
        if condition is None or condition not in CONDITIONS:
            return None
        return -CONDITIONS.index(condition)       # C1 best -> largest value
    if feature == "baths":
        if ch.baths_full is None:
            return None
        return ch.baths_full + 0.5 * (ch.baths_half or 0)
    if feature == "garage":
        return ch.garage_stalls
    if feature == "bsmt_finish":
        return ch.bsmt_finished_sf
    raise ValueError(feature)


BRACKET_FEATURES = ("gla", "condition", "baths", "garage", "bsmt_finish")


def bracketing(comps: list[Comp], subject: Subject, premise: str) -> dict:
    """Per feature: is there a superior and an inferior comp? (KB 6.4)

    ``bracketed`` is True when the set has both a superior and an inferior comp,
    or when every comp with a known value equals the subject (nothing to bracket).
    Extra keys: ``equal`` (any comp equal to the subject) and ``n_known``.
    Baths compare as full + 0.5 x half.
    """
    sc = subject.valued_characteristics(premise)
    s_cond = subject.valued_condition(premise)
    out = {}
    for f in BRACKET_FEATURES:
        sv = _feature_value(f, sc, s_cond)
        sup = inf = eq = False
        n = 0
        if sv is not None:
            for c in comps:
                cv = _feature_value(f, c.characteristics, c.condition)
                if cv is None:
                    continue
                n += 1
                if cv > sv:
                    sup = True
                elif cv < sv:
                    inf = True
                else:
                    eq = True
        bracketed = (sup and inf) or (n > 0 and eq and not sup and not inf)
        out[f] = {"superior": sup, "inferior": inf, "bracketed": bracketed,
                  "equal": eq, "n_known": n}
    return out
