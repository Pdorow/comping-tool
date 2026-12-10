"""Comp ranking and selection (KB 6.3, 6.4, 6.5). Pure: no I/O.

The score is additive and every part is reported, so a reviewer can see why a
comp ranked where it did:
- same subdivision: +2; a unit in the subject's own condo building: +3 more
- condition vs the premise's valued condition: same +3, one step +1, else -1
- each differing feature (GLA beyond 5%, full baths, half baths, finished
  basement sf, garage stalls): -1
- recency of contract date: <= 3 mo +2, <= 6 mo +1, <= 12 mo 0, older -1
- distance: <= 0.5 mi +2, <= 1 mi +1, <= 2 mi 0, farther -1, unknown 0
- verification: +0.5 each for known concessions, a stated (not estimated)
  contract date, and a non-empty verification log
- attachment (zero lot line vs detached) different from the subject's: -3,
  and rank() sorts every same-type comp ahead of every different-type comp
- neighborhood (neighborhood_parts): a related plat of the same subdivision
  (FIRST ADDITION TO FOXMOOR HILLS / FOXMOOR HILLS) +1.5, the same street +1,
  within 0.25 mi +1, built within 10 years of the subject +1 (more than 20
  years apart -1.5), a lot within 1.5x +0.5 (more than 2.5x apart -1)
- house style (comping.style) the same as the subject's +1, a different
  known style -1; unknown is neutral
- a condition known only from the assessor card or assumed typical counts a
  quarter as much (it must not outrank where, how big and how old a comp is);
  photo ratings, Paul's ratings and listing text keep their full influence
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from comping import sizes

from comping.compute import bracketing, effective_contract_date, months_between
from comping.models import CONDITIONS, Comp, Subject

GLA_SAME_BAND = 0.05
KNOWN_ATTACHMENT = ("detached", "zero_lot_line")
WEAK_CONDITION = ("assessor_prior", "assumed_typical")   # no photo, no listing, no owner
WEAK_CONDITION_SHARE = 0.25
NEAR_MI = 0.25
ERA_CLOSE, ERA_FAR = 10, 20
LOT_CLOSE, LOT_FAR = 1.5, 2.5

_ORD = r"(FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|\d+(ST|ND|RD|TH)?)"


def plat_root(name) -> str:
    """A subdivision name without its addition / replat / phase markers, so
    the additions of one neighborhood share a root."""
    s = re.sub(r"[^A-Z0-9 ]", " ", str(name or "").upper())
    s = re.sub(rf"^\s*{_ORD}\s+(ADDITION|ADD|REPLAT)\s+(TO\s+)?", "", s)
    s = re.sub(r"\b(REPLAT|ADDITION|ADD|PHASE|PH|NO|UNIT|SUBD?|SUBDIVISION|PLAT|OF)\b.*$", "", s)
    s = re.sub(r"\b([IVX]+|\d+)\s*$", "", s.strip())
    s = re.sub(r"\s+", " ", s).strip()
    if re.match(r"(CERTIFIED SURV|CSM|C S M|UNPLATTED|METES|ASSESSORS PLAT|SEC(TION)? )", s):
        return ""                        # a survey map or section, not a neighborhood
    return s


def street_of(address) -> str:
    m = re.match(r"\s*\d+[A-Za-z]?\s+([^,#]+)", str(address or ""))
    return re.sub(r"\s+", " ", m.group(1)).strip().lower() if m else ""


def neighborhood_parts(comp: Comp, subject: Subject, premise: str) -> dict:
    """The neighborhood-likeness parts of the score (see the module notes),
    each 0 when unknown. Exact same subdivision is scored separately."""
    parts: dict[str, float] = {}
    sch, cch = subject.valued_characteristics(premise), comp.characteristics
    if not comp.same_subdivision:
        a, b = plat_root(subject.subdivision), plat_root(comp.subdivision)
        if a and b and a == b:
            parts["related_plat"] = 1.5
    ss, cs = street_of(subject.address), street_of(comp.address)
    if ss and ss == cs:
        parts["same_street"] = 1.0
    if comp.distance_mi is not None and comp.distance_mi <= NEAR_MI:
        parts["very_near"] = 1.0
    if sch.year_built and cch.year_built:
        gap = abs(int(sch.year_built) - int(cch.year_built))
        if gap <= ERA_CLOSE:
            parts["same_era"] = 1.0
        elif gap > ERA_FAR:
            parts["different_era"] = -1.5
    if sch.style and cch.style:          # unknown style is neutral
        parts["same_style" if sch.style == cch.style else "different_style"] = (
            1.0 if sch.style == cch.style else -1.0)
    if (sch.lot_acres and cch.lot_acres and sch.attachment != "condo"
            and cch.attachment != "condo"):
        r = max(sch.lot_acres, cch.lot_acres) / min(sch.lot_acres, cch.lot_acres)
        if r <= LOT_CLOSE:
            parts["similar_lot"] = 0.5
        elif r > LOT_FAR:
            parts["different_lot"] = -1.0
    return parts


def attachment_mismatch(comp: Comp, subject: Subject, premise: str) -> bool:
    """True when both attachment types are known (detached / zero lot line) and
    differ, or one side is a condo and the other is not."""
    sa = subject.valued_characteristics(premise).attachment
    ca = comp.characteristics.attachment
    if (sa == "condo") != (ca == "condo") and sa and ca:
        return True                       # condo against a house: never the same kind
    return sa in KNOWN_ATTACHMENT and ca in KNOWN_ATTACHMENT and sa != ca


def score_comp(comp: Comp, subject: Subject, premise: str,
               effective_date: date, unadjusted: frozenset = frozenset()) -> tuple[float, dict]:
    parts: dict[str, float] = {}
    parts["same_subdivision"] = 2.0 if comp.same_subdivision else 0.0
    if getattr(comp, "same_building", False):
        parts["same_building"] = 3.0      # a unit in the subject's own condo building

    sc = subject.valued_condition(premise)
    if comp.condition in CONDITIONS and sc in CONDITIONS:
        steps = abs(CONDITIONS.index(comp.condition) - CONDITIONS.index(sc))
        parts["condition_match"] = 3.0 if steps == 0 else (1.0 if steps == 1 else -1.0)
        if comp.rating_status in WEAK_CONDITION:
            parts["condition_match"] *= WEAK_CONDITION_SHARE
    else:
        parts["condition_match"] = -1.0
    parts.update(neighborhood_parts(comp, subject, premise))

    sch, cch = subject.valued_characteristics(premise), comp.characteristics
    diff = 0
    s_sf, c_sf, _ = sizes.pair(sch, cch)
    if s_sf and c_sf is not None and abs(c_sf - s_sf) / s_sf > GLA_SAME_BAND:
        diff += 1
    for attr in ("baths_full", "baths_half", "bsmt_finished_sf", "garage_stalls"):
        sv, cv = getattr(sch, attr), getattr(cch, attr)
        if sv is not None and cv is not None and sv != cv:
            diff += 1
    parts["differing_features"] = -float(diff)
    parts["attachment"] = -3.0 if attachment_mismatch(comp, subject, premise) else 0.0
    if unadjusted:     # provisional: a difference that will not be adjusted costs one more
        attr_of = {"bath_full": "baths_full", "bath_half": "baths_half",
                   "bsmt_finish": "bsmt_finished_sf", "garage_stall": "garage_stalls"}
        u = 0
        for line in unadjusted:
            a = attr_of.get(line)
            if a and getattr(sch, a) is not None and getattr(cch, a) is not None \
                    and getattr(sch, a) != getattr(cch, a):
                u += 1
        parts["unadjusted_mismatch"] = -float(u)

    try:
        contract, est = effective_contract_date(comp)
        age = months_between(contract, effective_date)
    except ValueError:
        est, age = True, None
    if age is None:
        parts["recency"] = -1.0
    elif age <= 3:
        parts["recency"] = 2.0
    elif age <= 6:
        parts["recency"] = 1.0
    elif age <= 12:
        parts["recency"] = 0.0
    else:
        parts["recency"] = -1.0

    d = comp.distance_mi
    if d is None:
        parts["distance"] = 0.0
    elif d <= 0.5:
        parts["distance"] = 2.0
    elif d <= 1.0:
        parts["distance"] = 1.0
    elif d <= 2.0:
        parts["distance"] = 0.0
    else:
        parts["distance"] = -1.0

    v = 0.0
    if comp.concessions_usd is not None:
        v += 0.5
    if not est:
        v += 0.5
    if comp.verification_log:
        v += 0.5
    parts["verification"] = v
    return float(sum(parts.values())), parts


def rank(comps: list[Comp], subject: Subject, premise: str,
         effective_date: date, unadjusted: frozenset = frozenset()) -> list[tuple[Comp, float]]:
    """Comps sorted best first: same attachment type as the subject first, then
    score desc, then comp_id for a stable order."""
    scored = [(c, score_comp(c, subject, premise, effective_date, unadjusted)[0]) for c in comps]
    return sorted(scored, key=lambda t: (attachment_mismatch(t[0], subject, premise),
                                         -t[1], t[0].comp_id))


def select_used(ranked: list[tuple[Comp, float]], subject: Subject, premise: str, *,
                min_n: int = 3, max_n: int = 6) -> tuple[list[Comp], list[str]]:
    """Pick 3-6 comps: the top ``min_n``, then the best-ranked comp that brackets
    each unbracketed feature (KB 6.4), then any remaining comp tied with the
    weakest of the first picks. Returns (used, notes)."""
    notes: list[str] = []
    picks = [c for c, _ in ranked[:min_n]]
    rest = [(c, s) for c, s in ranked[min_n:]]
    if len(picks) < min_n:
        return picks, notes

    def bracket(cs):
        return bracketing(cs, subject, premise)

    for feature in ("gla", "condition", "baths", "garage", "bsmt_finish"):
        while len(picks) < max_n:
            b = bracket(picks)[feature]
            if b["bracketed"]:
                break
            found = None
            for c, s in rest:
                nb = bracket(picks + [c])[feature]
                if ((nb["superior"] and not b["superior"])
                        or (nb["inferior"] and not b["inferior"])):
                    found = c
                    break
            if found is None:
                notes.append(f"{feature} not bracketed: no candidate on the missing side")
                break
            picks.append(found)
            rest = [(x, y) for x, y in rest if x.comp_id != found.comp_id]
            notes.append(f"added {found.comp_id} to bracket {feature} (KB 6.4)")

    floor = min(s for c, s in ranked[:min_n])
    for c, s in rest:
        if len(picks) >= max_n:
            break
        if s >= floor:
            picks.append(c)
            notes.append(f"added {c.comp_id} (score {s:g} ties the top picks)")
    return picks, notes


# ------------------------------------------------------------ town and plat first

LOCAL_FIRST = False      # round 4: off (it changed no new house and hurt Delavan)
LOCAL_MI = 1.0


def town_of(address) -> str:
    parts = [p.strip() for p in str(address or "").split(",")]
    return parts[1].lower() if len(parts) >= 3 else ""


def is_local(comp: Comp, subject: Subject) -> bool:
    """In the subject's own town and either in its plat (same or related
    subdivision) or within LOCAL_MI miles."""
    st, ct = town_of(subject.address), town_of(comp.address)
    if st and ct and st != ct:
        return False
    if comp.same_subdivision or (comp.neighborhood or {}).get("related_plat"):
        return True
    return comp.distance_mi is not None and comp.distance_mi <= LOCAL_MI


def local_first(eligible: list[Comp], subject: Subject, min_n: int = 3
                ) -> tuple[list[Comp], list[Comp], Optional[str]]:
    """(kept, set_aside, note). With at least min_n comps in the subject's own
    town and plat (or within LOCAL_MI), only those are ranked; the rest wait as
    support. With fewer, every comp stays (the search widens rather than
    giving no value)."""
    if not LOCAL_FIRST:
        return eligible, [], None
    local = [c for c in eligible if is_local(c, subject)]
    if len(local) >= min_n and len(local) < len(eligible):
        rest = [c for c in eligible if c not in local]
        return local, rest, (f"{len(local)} comps in the subject's town and plat or within "
                             f"{LOCAL_MI:g} mi: used first; {len(rest)} farther or out-of-town "
                             "sales kept as support")
    return eligible, [], None
