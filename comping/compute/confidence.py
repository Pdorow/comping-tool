"""Confidence label from the evidence (round 5), not from the range width.

Back-tests showed the letter grade did not track accuracy: it came mostly
from the range half-width (over 10% meant D), so 8 of 10 fresh houses were D
and the two C houses were the worst misses. This label counts *points of
doubt* in the evidence behind the value instead:

- how many comps, how close (distance, age, same style);
- how well the condition of the house and of the comps is known (photos,
  words, assumed; words and photos disagreeing);
- facts the records disagree on (size, finished basement);
- how many built-in typical figures were used instead of local rates;
- how well the adjusted comps agree, and how far they had to be adjusted;
- the value resting on one sale, or the house sitting outside the comp set;
- the sanity checks (PropStream estimate, price per sq ft of nearby sales).

Points map to High / Fair / Low (HIGH_MAX, FAIR_MAX). The range is a
separate calculation; it only gets a floor that grows with the points of
doubt (RANGE_FLOOR_BASE + RANGE_FLOOR_STEP per point), so a value resting on
weak evidence never shows a narrow range.

The thresholds were set on the back-test houses already seen (rounds 1-4),
so they must be confirmed on fresh houses before anyone relies on them.
"""
from __future__ import annotations

import math
from typing import Optional

HIGH_MAX = 4          # 0-4 points of doubt: High (set on the 29 seen houses)
FAIR_MAX = 6          # 5-6: Fair; 7 or more: Low
RANGE_FLOOR_BASE = 0.05   # range at least +/-(5% + 1.5% per point): 23 of 29 seen inside
RANGE_FLOOR_STEP = 0.015
RANGE_FLOOR_MAX = 0.20

WEAK_STATUSES = ("assumed_typical", "assessor_prior", "listing_text")


def label_of(doubt: int) -> str:
    return "High" if doubt <= HIGH_MAX else "Fair" if doubt <= FAIR_MAX else "Low"


def range_floor(doubt: int) -> float:
    return min(RANGE_FLOOR_MAX, RANGE_FLOOR_BASE + RANGE_FLOOR_STEP * doubt)


def _wmean(pairs) -> Optional[float]:
    pairs = [(v, w) for v, w in pairs if v is not None and w]
    tw = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / tw if tw else None


def evidence(used, rows, weights: dict, *, subject_style: Optional[str] = None,
             subject_confidence: Optional[str] = None,
             condition_conflict: Optional[str] = None, soft_flag: Optional[str] = None,
             fact_sources: Optional[dict] = None, default_lines: int = 0,
             honesty_reasons: Optional[list] = None, sanity: Optional[list] = None,
             old_unadjusted: bool = False, point: Optional[float] = None) -> dict:
    """{"doubt": points, "label": High|Fair|Low, "points": [[n, reason], ...],
    "features": {...}}. Every argument is evidence already gathered by the run."""
    pts: list = []

    def add(n: int, why: str) -> None:
        if n:
            pts.append([n, why])

    w = {k: float(v) for k, v in (weights or {}).items()}
    n = len(used)
    add(3 if n <= 2 else 2 if n == 3 else 1 if n == 4 else 0, f"{n} comps")

    dist = _wmean((c.distance_mi, w.get(c.comp_id, 0)) for c in used)
    if dist is not None:
        add(2 if dist > 2.5 else 1 if dist > 1.0 else 0,
            f"comps {dist:.1f} miles away on average")
    age = _wmean((r.months, w.get(r.comp_id, 0)) for r in rows)
    if age is not None:
        add(1 if age > 9 else 0, f"comps {age:.0f} months old on average")
    add(1 if old_unadjusted else 0, "a comp over 12 months old could not be adjusted for time")

    if subject_style:
        other = sum(w.get(c.comp_id, 0) for c in used
                    if getattr(c.characteristics, "style", None)
                    and c.characteristics.style != subject_style)
        add(1 if other > 0.5 else 0, f"{other:.0%} of the weight on another house style")

    sc = subject_confidence or "none"
    add({"photos": 0, "inferred_strong": 1}.get(sc, 2),
        f"this house's condition known from {sc.replace('_', ' ')}")
    add(2 if condition_conflict else 0, "the photos and the listing words disagree on this house")
    add(1 if soft_flag else 0, "the listing has soft fixer wording set aside against the photos")

    weak = sum(w.get(c.comp_id, 0) for c in used
               if c.rating_status in WEAK_STATUSES
               or (c.condition_confidence or "none") in ("inferred_weak", "none"))
    add(2 if weak > 0.5 else 1 if weak > 0.25 else 0,
        f"{weak:.0%} of the weight on comps whose condition is weakly known")

    fs = fact_sources or {}
    from comping.compute.honesty import BSMT_CONFLICT_MARK, SIZE_CONFLICT_MARK
    add(1 if SIZE_CONFLICT_MARK in str(fs.get("gla_sf") or "") else 0,
        "the records disagree on the size")
    add(1 if BSMT_CONFLICT_MARK in str(fs.get("bsmt_finished_sf") or "") else 0,
        "the records disagree on the finished basement")

    add(2 if default_lines >= 3 else 1 if default_lines >= 1 else 0,
        f"{default_lines} built-in typical figure(s) used instead of local rates")

    adj = {r.comp_id: r.adjusted for r in rows}
    if point and len(adj) >= 2:
        var = _wmean(((a - point) ** 2, w.get(k, 0)) for k, a in adj.items()) or 0.0
        sd = math.sqrt(var) / point
        add(2 if sd > 0.12 else 1 if sd > 0.06 else 0,
            f"adjusted comps spread {sd:.0%} around the value")
    gross = _wmean((r.gross / r.sale_price if r.sale_price else None, w.get(r.comp_id, 0))
                   for r in rows)
    if gross is not None:
        add(1 if gross > 0.25 else 0, f"comps adjusted {gross:.0%} gross on average")

    hr = " ".join(honesty_reasons or [])
    add(2 if "outside the comp set" in hr else 0, "the house is outside the comp set")
    add(2 if "rests mostly on one sale" in hr else 0, "the value rests mostly on one sale")

    sanity = sanity or []
    if any(c.get("failed") for c in sanity):
        add(2, "a sanity check failed")
    elif any(c.get("warned") for c in sanity):
        add(1, "a sanity check is 10-20% away")

    doubt = sum(p[0] for p in pts)
    return {"doubt": doubt, "label": label_of(doubt), "points": pts,
            "features": {"n": n, "distance_mi": dist, "age_months": age,
                         "weak_condition_share": round(weak, 3),
                         "default_lines": default_lines}}
