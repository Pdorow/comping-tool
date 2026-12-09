"""One size basis for every comparison.

A property's size is known as above-grade living area (public record,
assessor card, the owner), as a total finished size (an MLS size that also
counts the finished lower level), or both. Comparing one house's above-grade
size with another's total makes the second look far bigger than it is, so
every comparison (screening, ranking, the widened search, the size line in the
grid) goes through ``pair``: above-grade against above-grade when both are
known, otherwise total against total (subject total = above-grade + finished
basement). On totals the finished basement is inside the size, so its own line
is not adjusted for that comp (no double counting).

Pure: no I/O.
"""
from __future__ import annotations

from typing import Optional

ABOVE = "above_grade"
TOTAL = "total"
MLS_OVER = 1.03     # an MLS size above the public-record living area by more than 3%
MATCH = 0.04        # sizes within 4% are the same figure


def above(ch) -> Optional[float]:
    """Above-grade living area, or None when only a total is known."""
    if ch is None or ch.gla_sf is None:
        return None
    return None if getattr(ch, "gla_basis", None) == TOTAL else float(ch.gla_sf)


def total(ch) -> Optional[float]:
    """Total finished size (above-grade + finished lower level), or None."""
    if ch is None:
        return None
    if getattr(ch, "gla_basis", None) == TOTAL and ch.gla_sf is not None:
        return float(ch.gla_sf)
    t = getattr(ch, "total_finished_sf", None)
    if t:
        return float(t)
    if ch.gla_sf is not None and ch.bsmt_finished_sf is not None:
        return float(ch.gla_sf) + float(ch.bsmt_finished_sf)
    return None


def pair(sch, cch) -> tuple[Optional[float], Optional[float], Optional[str]]:
    """(subject size, comp size, basis) on one basis; basis None when the
    comp's size cannot be put on the subject's basis (size unknown)."""
    a_s, a_c = above(sch), above(cch)
    t_s, t_c = total(sch), total(cch)
    lower = {"bi_level", "split_level"} & {getattr(sch, "style", None), getattr(cch, "style", None)}
    if lower and t_s is not None and t_c is not None:
        # a bi-level or split carries much of its living area in the lower
        # level: its above-ground size undersells it, so compare totals
        return t_s, t_c, TOTAL
    if a_s is not None and a_c is not None:
        return a_s, a_c, ABOVE
    if t_s is not None and t_c is not None:
        return t_s, t_c, TOTAL
    return (a_s if a_s is not None else t_s), None, None


def on_totals(sch, cch) -> bool:
    return pair(sch, cch)[2] == TOTAL


def describe(ch) -> Optional[str]:
    """The size in plain words, saying which basis it is."""
    if ch is None or ch.gla_sf is None:
        return None
    if getattr(ch, "gla_basis", None) == TOTAL:
        return f"{ch.gla_sf:,.0f} sq ft including finished lower level"
    return f"{ch.gla_sf:,.0f} sq ft above ground"


def mls_totals_evidence(pairs: list[tuple[float, float]],
                        subject: Optional[tuple] = None) -> tuple[bool, str]:
    """Do this market's MLS sizes count the finished lower level?

    pairs: (public-record living area, PropStream size) for sales that have
    both. subject: (owner above-grade, owner finished basement, PropStream
    size) when known. True when at least 10 sales have both and at least 20%
    of them show the PropStream size above the living area by more than 3%,
    or when the subject's PropStream size matches the owner's above-grade plus
    finished basement (and not the above-grade alone)."""
    n = len(pairs)
    over = sum(1 for liv, sq in pairs if liv and sq and sq > liv * MLS_OVER)
    why = []
    hit = False
    if n >= 10 and over / n >= 0.20:
        hit = True
        why.append(f"{over} of {n} sales with both figures show the PropStream size above "
                   "the public-record living area")
    elif n:
        why.append(f"only {over} of {n} sales with both figures show the PropStream size "
                   "above the public-record living area")
    if subject:
        ag, fin, ps = subject
        if ag and fin and ps and ps > ag * (1 + 2 * MATCH) and abs(ps - (ag + fin)) <= MATCH * (ag + fin):
            hit = True
            why.append(f"this house's PropStream size {ps:,.0f} sq ft equals your "
                       f"{ag:,.0f} above ground plus {fin:,.0f} finished below")
    return hit, "; ".join(why) or "no sales show both figures"
