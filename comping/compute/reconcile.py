"""Reconciliation: weights, point, range, confidence grade and caps
(KB 8.8, 8.9 step 11, 10.2, 10.3, 14.4 R19-R23, 14.9). Pure, no I/O."""
from __future__ import annotations

from datetime import date
from typing import Optional

from comping.models import GRADES, Comp, GridRow, RateTable, Reconciliation

from ._util import clean, round_half_up
from .grid import effective_contract_date, months_between

RANGE_MIN_WEIGHT = 0.15


def _comp_map(rows: list[GridRow], comps: list[Comp]) -> dict[str, Comp]:
    by_id = {c.comp_id: c for c in comps}
    missing = [r.comp_id for r in rows if r.comp_id not in by_id]
    if missing:
        raise ValueError(f"no Comp for grid rows {missing}")
    return by_id


BSMT_ESTIMATE_WEIGHT = 0.8     # a comp adjusted on an estimated basement size


def weights(rows: list[GridRow], comps: list[Comp]) -> tuple[dict, dict]:
    """Transparent reliability weights (KB 10.2, 8.8, 14.9).

    w = 1 / (gross_pct + 0.02); x0.5 for an unresolved issue or unknown
    concessions (applied once); x0.9 for an estimated contract date; x1.25 for
    same subdivision; x0.8 when the finished basement line rests on an
    estimated basement size; x0.75 for a contract more than 12 months old with no time
    line (a rare-type comp from the 24-month window, trend not significant);
    a sale from the wider search (from_reserve): x0.8 beyond 1 mile, x0.9 when
    older than 12 months (time-adjusted); then normalised. Returns (weights, reasons) keyed by comp_id;
    each reason is a '; '-joined string.
    """
    if not rows:
        return {}, {}
    by_id = _comp_map(rows, comps)
    raw: dict[str, float] = {}
    reasons: dict[str, str] = {}
    for r in rows:
        c = by_id[r.comp_id]
        w = 1.0 / (r.gross_pct + 0.02)
        why = [f"base 1/(gross {r.gross_pct * 100:.1f}% + 2%)"]
        issues = []
        if c.unresolved_issue:
            issues.append(f"unresolved issue: {c.unresolved_issue}")
        if c.concessions_usd is None:
            issues.append("concessions unknown")
        if issues:
            w *= 0.5
            why.append("x0.5 (" + "; ".join(issues) + ")")
        estimated = c.contract_date is None or bool(c.contract_date_estimated)
        if estimated:
            w *= 0.9
            why.append("x0.9 contract date estimated")
        if (r.months or 0) > 12 and not any(gl.line == "time" for gl in r.lines):
            w *= 0.75
            why.append(f"x0.75 contract {r.months:.1f} months old, not time-adjusted")
        if c.rating_status == "assumed_typical":
            w *= 0.5
            why.append("x0.5 condition assumed typical (no evidence)")
        elif c.rating_status == "assessor_prior":
            w *= 0.75
            why.append("x0.75 condition from the assessor record alone")
        if ((getattr(c, "bsmt_source", None) or {}).get("basis") == "estimate"
                and any(gl.line == "bsmt_finish" for gl in r.lines)):
            w *= BSMT_ESTIMATE_WEIGHT
            why.append(f"x{BSMT_ESTIMATE_WEIGHT:g} finished basement estimated, not on record")
        if getattr(c, "from_reserve", False):
            f, parts = 1.0, []
            if (c.distance_mi or 0) > 1.0:
                f *= 0.8
                parts.append(f"{c.distance_mi:.1f} mi away")
            if (r.months or 0) > 12 and any(gl.line == "time" for gl in r.lines):
                f *= 0.9
                parts.append(f"{r.months:.0f} months old")
            if f < 1.0:
                w *= f
                why.append(f"x{f:g} from the wider search ({', '.join(parts)})")
        if getattr(r, "size_basis", None) == "total":
            w *= 0.9
            why.append("x0.9 compared on total finished size")
        assumed = [k for k, s_, ln in (("finished basement", getattr(c, "bsmt_source", None),
                                         "bsmt_finish"),
                                        ("garage", getattr(c, "garage_source", None),
                                         "garage_stall"))
                   if (s_ or {}).get("basis") == "assumed" and any(gl.line == ln for gl in r.lines)]
        if assumed:
            f = 0.9 ** len(assumed)
            w *= f
            why.append(f"x{f:g} {' and '.join(assumed)} not on record, assumed typical")
        sty = next((gl for gl in r.lines if gl.line == "style"), None)
        if sty is not None and "typical" in (gl_note := str(getattr(sty, "note", "") or "")):
            w *= 0.9
            why.append("x0.9 " + gl_note.split(":")[0] + "; typical difference applied")
        if getattr(c, "listed", None) is False:
            w *= DEED_ONLY_WEIGHT
            why.append(f"x{DEED_ONLY_WEIGHT:g} deed-only transfer (no listing): price not "
                       "tested on the market")
        if c.same_subdivision:
            w *= 1.25
            why.append("x1.25 same subdivision")
        nb = getattr(c, "neighborhood", None) or {}
        if nb.get("related_plat"):
            w *= 1.1
            why.append("x1.1 same neighborhood (another addition of the subdivision)")
        if nb.get("different_era"):
            w *= 0.9
            why.append("x0.9 built in a clearly different era")
        raw[r.comp_id] = w
        reasons[r.comp_id] = "; ".join(why)
    total = sum(raw.values())
    w = {k: v / total for k, v in raw.items()}
    if MAX_SHARE and len(w) >= 3:
        w2 = cap_shares(w, MAX_SHARE)
        for k in w:
            if w2[k] < w[k] - 1e-9:
                reasons[k] += f"; share capped at {MAX_SHARE:.0%} (no one comp carries the value)"
        w = w2
    return w, reasons


DEED_ONLY_WEIGHT = 0.6
MAX_SHARE: Optional[float] = None   # cap on one comp's share with 3+ comps (None: off)


def cap_shares(w: dict, cap: float) -> dict:
    """Weights with no share above ``cap``: the excess goes to the others in
    proportion to their weights (repeated until none is over). Sums to 1."""
    w = dict(w)
    if cap * len(w) < 1.0:
        return w
    for _ in range(len(w)):
        over = {k for k, v in w.items() if v > cap + 1e-12}
        if not over:
            break
        excess = sum(w[k] - cap for k in over)
        rest = {k: v for k, v in w.items() if k not in over and v < cap}
        tot = sum(rest.values())
        for k in over:
            w[k] = cap
        if tot <= 0:
            break
        for k, v in rest.items():
            w[k] = v + excess * v / tot
    return w


def reconcile(rows: list[GridRow], comps: list[Comp], *,
              weights_override: Optional[dict] = None,
              round_to: float = 1000.0) -> Reconciliation:
    """Weighted value, rounded point clamped inside the adjusted range, and range
    over the heavily weighted comps (KB 10.2, 10.3, 14.8 gate 9).

    Grade fields are left at "D"; set them with base_grade / apply_caps (they need
    the effective date and run context that this function does not take).
    """
    if not rows:
        raise ValueError("cannot reconcile an empty grid")
    if weights_override is not None:
        ids = {r.comp_id for r in rows}
        if set(weights_override) != ids:
            raise ValueError(f"weights_override keys {sorted(weights_override)} != grid comps {sorted(ids)}")
        if any(v < 0 for v in weights_override.values()):
            raise ValueError("weights must be >= 0")
        tot = float(sum(weights_override.values()))
        if tot <= 0:
            raise ValueError("weights_override sums to zero")
        w = {k: float(v) / tot for k, v in weights_override.items()}
        reasons = {k: "manual override" for k in w}
    else:
        w, reasons = weights(rows, comps)

    adj = {r.comp_id: r.adjusted for r in rows}
    lo_all, hi_all = min(adj.values()), max(adj.values())
    weighted = clean(sum(w[cid] * p for cid, p in adj.items()))
    point = round_half_up(weighted, round_to)
    point = min(max(point, lo_all), hi_all)

    heavy = [p for cid, p in adj.items() if w[cid] >= RANGE_MIN_WEIGHT - 1e-12]
    if len(heavy) < 2:
        heavy = list(adj.values())
    low, high = max(min(heavy), lo_all), min(max(heavy), hi_all)
    # The range must contain the point (KB 10.3, 14.8 gate 9), and each end
    # splits the gap toward the lightly weighted comps beyond it (KB 13.6):
    # it never passes the lowest or highest adjusted comp.
    low, high = min(low, point), max(high, point)
    low, high = (low + lo_all) / 2.0, (high + hi_all) / 2.0

    return Reconciliation(weights=w, weight_reasons=reasons, weighted_value=weighted,
                          point=point, range_low=low, range_high=high)


def base_grade(rows: list[GridRow], comps: list[Comp], recon: Reconciliation,
               effective_date: date) -> tuple[str, list[str]]:
    """Confidence grade from the criteria table (KB 10.3), before caps."""
    n = len(rows)
    if n < 3:
        return "D", [f"only {n} comps (< 3)"]
    by_id = _comp_map(rows, comps)
    if recon.point <= 0:
        return "D", ["point value not positive"]
    half = (recon.range_high - recon.range_low) / 2.0 / recon.point

    ages = []
    for r in rows:
        if r.months is not None:
            ages.append(r.months)
        else:
            d, _ = effective_contract_date(by_id[r.comp_id])
            ages.append(months_between(d, effective_date))
    max_age = max(ages)
    n_gross15 = sum(1 for r in rows if r.gross_pct >= 0.15)
    facts = (f"{n} comps; oldest contract {max_age:.1f} mo; half-range "
             f"{half * 100:.1f}% of point; {n_gross15} comp(s) gross >= 15%")
    if max_age <= 6 and half <= 0.03 and n_gross15 <= 1:
        return "A", [f"A: {facts}"]
    if max_age <= 12 and half <= 0.06:
        return "B", [f"B: {facts}"]
    if half <= 0.10:
        return "C", [f"C: {facts}"]
    return "D", [f"D: {facts}"]


def _cap(grade: str, cap: str) -> str:
    return GRADES[max(GRADES.index(grade), GRADES.index(cap))]


def apply_caps(grade: str, rates: RateTable, comps: list[Comp], premise: str, *,
               subject_interior_seen: bool = True, has_scope: bool = True,
               market_thin_or_fast: bool = False,
               used_lines: Optional[set] = None) -> tuple[str, list[str]]:
    """Apply the data-depth and evidence caps (R19-R23, KB 6.6, 8.9 step 11).

    ``used_lines`` are the rate lines the grid used (see grid.used_rate_lines);
    None means every rate in the table. A cap never raises a grade. Each
    triggered rule is reported, whether or not it lowered the grade.
    """
    if grade not in GRADES:
        raise ValueError(f"unknown grade {grade!r}")
    reasons: list[str] = []
    g = grade

    def cap(to: str, why: str) -> None:
        nonlocal g
        before = g
        g = _cap(g, to)
        reasons.append(f"{why}: cap {to}" + ("" if g != before else " (no change)"))

    if used_lines is None:
        used = [r for r in rates.rates]
    else:
        used = [r for r in rates.rates if r.line in used_lines]

    if premise == "arv" and not has_scope:
        cap("D", "R19 ARV premise with no written scope")

    fb = sorted(r.line for r in used if r.is_fallback)
    if len(fb) == 1:
        cap("B", f"R20 fallback rate used ({fb[0]})")
    elif len(fb) >= 2:
        cap("C", f"R20 {len(fb)} fallback rates used ({', '.join(fb)})")

    for r in used:
        if r.level == "county":
            cap("B", f"R22 rate '{r.line}' from county level")
        elif r.level == "region":
            cap("C", f"R22 rate '{r.line}' from region level")
        elif r.level in ("state", "none"):
            cap("C", f"R22 rate '{r.line}' from {r.level} level")
        elif r.level == "local" and r.source == "derived" and (r.n or 0) < 30:
            cap("B", f"KB 8.9 step 11: local rate '{r.line}' derived from n={r.n or 0} (< 30)")
    # Starter-sheet rows are handled by R20 above (B / C). D is reserved for two or
    # more lines with no local support at all.
    weak = sorted(r.line for r in used if r.level in ("state", "none"))
    if len(weak) >= 2:
        cap("D", f"R22 {len(weak)} lines at state/none level ({', '.join(weak)})")

    if not subject_interior_seen:
        cap("C", "R21 subject interior not seen")

    if premise == "arv":
        weak_c = sorted(c.comp_id for c in comps
                        if c.condition_confidence in ("inferred_weak", "none"))
        if weak_c:
            cap("C", f"R23 ARV comp condition evidence weaker than inferred_strong ({', '.join(weak_c)})")

    if market_thin_or_fast:
        cap("B", "KB 6.6 thin or fast-moving market")

    return g, reasons
