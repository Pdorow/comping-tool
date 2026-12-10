"""Grade honesty (round 4): general rules that cap the confidence grade when
the value rests on weak ground, whatever the comps' spread says.

Back-test round 3 showed the grade did not track accuracy (C missed by 13%
at the median, D by 7.5%). The C-graded misses had these in common:
- the listing words overrode the photo rating of the house itself;
- the records disagreed on the house's size;
- the house sat outside the comp set (a lot several times every comp's lot);
- three comps or fewer, one of them carrying more than half the weight while
  the others point somewhere else (more than 5% apart).
Each is a property of the evidence, not of any one house, and each caps the
grade (a cap never raises a grade). Being outside the comp set also widens
the range: a value with no comparable sale is less certain than the comps'
agreement suggests.
"""
from __future__ import annotations

from typing import Optional

LOT_OUTSIDE = 3.0        # subject lot more than 3x every used comp's lot
SIZE_OUTSIDE = 1.4       # subject size more than 40% above / below every used comp
OUTSIDE_BAND = 0.15      # range at least +/-15% when outside the comp set
ONE_SALE_SHARE = 0.5     # one comp carrying more than half the weight ...
ONE_SALE_MAX_N = 3       # ... of three comps or fewer ...
ONE_SALE_APART = 0.05    # ... and its adjusted value more than 5% from the others' average
SIZE_CONFLICT_MARK = "counts the finished lower level"
BSMT_CONFLICT_MARK = "the assessor shows no finished basement"


def outside_comp_set(sch, comps) -> list[str]:
    """Plain-words reasons the house is far outside the comps used (lot or
    size); [] when it is not."""
    out = []
    lot = getattr(sch, "lot_acres", None)
    lots = [c.characteristics.lot_acres for c in comps if c.characteristics.lot_acres]
    if lot and len(lots) >= 2 and lot > LOT_OUTSIDE * max(lots):
        out.append(f"this house's lot ({lot:.2f} acres) is more than {LOT_OUTSIDE:g} times "
                   f"every comp's lot (largest {max(lots):.2f} acres)")
    gla = getattr(sch, "gla_sf", None)
    glas = [c.characteristics.gla_sf for c in comps if c.characteristics.gla_sf]
    if gla and len(glas) >= 2:
        if gla > SIZE_OUTSIDE * max(glas):
            out.append(f"this house ({gla:,.0f} sq ft) is more than 40% bigger than every "
                       f"comp (largest {max(glas):,.0f} sq ft)")
        elif gla * SIZE_OUTSIDE < min(glas):
            out.append(f"this house ({gla:,.0f} sq ft) is more than 40% smaller than every "
                       f"comp (smallest {min(glas):,.0f} sq ft)")
    return out


def honesty_caps(sch, comps, weights: dict, *, adjusted: Optional[dict] = None,
                 condition_conflict: Optional[str] = None,
                 fact_sources: Optional[dict] = None) -> tuple[Optional[str], list[str], list[str], bool]:
    """(cap grade or None, grade reasons, plain-words flags, widen range)."""
    caps, reasons, flags = [], [], []
    outside = outside_comp_set(sch, comps)
    for why in outside:
        caps.append("D")
        reasons.append(f"outside the comp set: {why}: cap D")
        flags.append(f"no comparable sale: {why}, so the range is widened and confidence "
                     "lowered")
    if condition_conflict:
        caps.append("D")
        reasons.append("the listing words overrode the photo rating of this house "
                       f"({condition_conflict}): cap D")
        flags.append("the photos and the listing words disagree on this house's condition: "
                     "confidence lowered")
    gsrc = str((fact_sources or {}).get("gla_sf") or "")
    if SIZE_CONFLICT_MARK in gsrc:
        caps.append("C")
        reasons.append(f"the records disagree on this house's size by more than 20% ({gsrc}): "
                       "cap C")
    bsrc = str((fact_sources or {}).get("bsmt_finished_sf") or "")
    if BSMT_CONFLICT_MARK in bsrc:
        caps.append("C")
        reasons.append(f"the records disagree on this house's finished basement ({bsrc}): cap C")
        flags.append("the assessor shows no finished basement but the MLS total and the "
                     "listing count one; the assessor's figure is used: confidence lowered")
    if 1 < len(weights) <= ONE_SALE_MAX_N and max(weights.values()) > ONE_SALE_SHARE and adjusted:
        top = max(weights, key=weights.get)
        rest = [adjusted[k] for k in weights if k != top and k in adjusted]
        if top in adjusted and rest:
            avg = sum(rest) / len(rest)
            apart = abs(adjusted[top] - avg) / avg if avg else 0.0
            if apart > ONE_SALE_APART:
                caps.append("D")
                reasons.append(f"{len(weights)} comps, one carrying {weights[top]:.0%} of the "
                               f"weight and {apart:.0%} away from the others: the value rests "
                               "mostly on one sale: cap D")
    cap = max(caps, key="ABCD".index) if caps else None
    return cap, reasons, flags, bool(outside)
