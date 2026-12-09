"""Finished basement of a comp when the records do not show it.

Best effort only. Evidence, in order: the owner's own figure (always wins),
the record (unless it says 0 and the listing describes a finished lower
level), a square footage the listing states, what the listing says (finished,
partly finished, unfinished, none), then a read of the saved listing photos.
A finished basement with no stated size is estimated at a share of the
footprint; the estimate is marked so the run can down-weight the comp and widen
the range. Nothing here is used in strict mode except the owner's figure.
"""
from __future__ import annotations

import re
from typing import Optional

from comping.models import Comp

FINISHED_SHARE = 0.60      # finished lower level: about 60% of the footprint is finished
PARTLY_SHARE = 0.35        # "partially finished"
ESTIMATE_SPREAD = 0.40     # an estimate may be off by about 40% of itself
MIN_STATED, MAX_STATED = 100, 3000

KINDS = ("finished", "partly_finished", "unfinished", "none")
_PHOTO_KINDS = KINDS + ("not_shown",)

_LL = r"(?:lower[- ]level|basement|bsmt|ll)"

# a listing that describes a finished lower level
FINISHED_LOWER = re.compile(
    r"(?<!un)(?<!un-)\bfinished (?:lower(?:[- ]level)?|basement|bsmt|ll)\b"
    r"|\brec(?:reation)? ?room\b"
    r"|\b(?:family|living|great|media) room (?:in|on) the (?:lower level|basement)\b"
    r"|\b(?:lower[- ]level|basement) (?:rec\.?|recreation|family|living|media|bonus|game|play)"
    r"(?:\s*[/&]\s*(?:rec\.?|recreation|family|living|media|game|play))* ?room\b"
    r"|\b(?:carpet(?:ing|ed)?|lvp|flooring) (?:in|on) the (?:lower level|basement)\b"
    r"|\b(?:lower[- ]level|basement) (?:bedroom|den|wet bar)\b"
    r"|\b(?:lower level|basement|ll) (?:is |was )?(?:fully |partially |nicely |beautifully )?finished\b",
    re.I)
PARTLY = re.compile(
    rf"\bpartial(?:ly)?[- ]finished {_LL}\b|\b{_LL} (?:is |was )?partial(?:ly)?[- ]finished\b"
    rf"|\bpart(?:ly)?[- ]finished {_LL}\b", re.I)
UNFINISHED = re.compile(
    rf"\bunfinished {_LL}\b|\b{_LL} (?:is |was )?(?:left )?unfinished\b"
    rf"|\bready[- ]to[- ]finish\b|\b{_LL}[^.]{{0,40}}\bready (?:to|for) (?:be )?finish"
    rf"|\bfuture (?:rec room|family room|living space|finishing)\b", re.I)
NO_BASEMENT = re.compile(
    r"\bno basement\b|\bslab[- ]on[- ]grade\b|\b(?:on a|concrete) slab\b|\bslab (?:foundation|home|ranch)\b"
    r"|\bcrawl ?space\b|\bbasement[- ]?less\b", re.I)
ANY_BASEMENT = re.compile(rf"\b{_LL}\b", re.I)
_NUM = r"(\d{1,2},\d{3}|\d{3,4})"
_SQFT = r"\s*\+?\s*(?:sq\.?\s*ft\b\.?|sqft\b|square feet\b|sf\b)"
STATED_BEFORE = re.compile(rf"{_NUM}{_SQFT}[^.;]{{0,40}}?\b{_LL}\b", re.I)
STATED_AFTER = re.compile(rf"\b{_LL}\b[^.;]{{0,50}}?{_NUM}{_SQFT}", re.I)
TOTAL_FINISHED = re.compile(
    rf"\btotal (?:finished )?(?:living )?(?:area|space|sq\.? ?ft\.?|square feet|square footage)"
    rf"(?: of)?[^\d.;]{{0,15}}{_NUM}", re.I)


def _n(s: str) -> int:
    return int(s.replace(",", ""))


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9])|\n+", text or "") if s.strip()]


def stated_sqft(remarks: Optional[str], gla: Optional[float] = None) -> tuple[Optional[int], str]:
    """A finished lower-level size the listing states, or total finished area
    minus the above-ground size. Returns (sq ft or None, the words it came from)."""
    m = TOTAL_FINISHED.search(remarks or "")
    if m and gla:
        extra = _n(m.group(1)) - float(gla)
        if MIN_STATED <= extra <= MAX_STATED:
            return int(round(extra)), m.group(0).strip()
    top = min(MAX_STATED, float(gla) * 1.1) if gla else MAX_STATED
    for s in _sentences(remarks or ""):
        if not re.search(r"(?<!un)finished", s, re.I) or TOTAL_FINISHED.search(s):
            continue
        for rx in (STATED_BEFORE, STATED_AFTER):
            m = rx.search(s)
            if m and MIN_STATED <= _n(m.group(1)) <= top:
                return _n(m.group(1)), m.group(0).strip()
    return None, ""


def read_listing(remarks: Optional[str], gla: Optional[float] = None) -> Optional[dict]:
    """What the listing says about the lower level: {"kind", "stated_sf",
    "evidence"} or None when it says nothing."""
    t = remarks or ""
    if not t.strip():
        return None
    sf, words = stated_sqft(t, gla)
    m = PARTLY.search(t)
    if m:
        return {"kind": "partly_finished", "stated_sf": sf, "evidence": words or m.group(0)}
    m = FINISHED_LOWER.search(t)
    if m:
        return {"kind": "finished", "stated_sf": sf, "evidence": words or m.group(0)}
    m = UNFINISHED.search(t)
    if m:
        return {"kind": "unfinished", "stated_sf": None, "evidence": m.group(0)}
    m = NO_BASEMENT.search(t)
    if m and not ANY_BASEMENT.search(t.replace(m.group(0), "")):
        return {"kind": "none", "stated_sf": None, "evidence": m.group(0)}
    return None


def stories(style: Optional[str]) -> float:
    s = (style or "").lower().replace("_", " ")
    if re.search(r"(?:\b|^)(?:1\.5|1 1/2|one and a half|story and a half|cape)\b", s):
        return 1.5
    if re.search(r"\b(?:2|two)[- ]?(?:story|stories|sty)\b|\bcolonial\b|\b2\.0\b", s):
        return 2.0
    return 1.0


def footprint(c: Comp) -> Optional[float]:
    ch = c.characteristics
    if ch is None:
        return None
    if ch.bsmt_total_sf:
        return float(ch.bsmt_total_sf)
    if not ch.gla_sf:
        return None
    return float(ch.gla_sf) / stories(ch.style)


def _round50(x: float) -> int:
    return int(round(x / 50.0) * 50)


def photo_read(rating: Optional[dict]) -> Optional[dict]:
    """The basement part of a stored photo rating, or None."""
    b = (rating or {}).get("basement") if isinstance(rating, dict) else None
    if not isinstance(b, dict) or b.get("status") not in _PHOTO_KINDS:
        return None
    share = b.get("finished_share")
    try:
        share = float(share) if share is not None else None
    except (TypeError, ValueError):
        share = None
    if share is not None and not 0.0 < share <= 1.0:
        share = None
    return {"status": b["status"], "finished_share": share}


def _src(basis: str, sf: Optional[float], how: str, **extra) -> dict:
    if sf is None:
        note = f"Finished basement not known ({how}): not adjusted"
    elif sf == 0:
        note = f"No finished basement, {how}"
    elif basis == "estimate":
        note = f"Finished basement about {sf:,.0f} sq ft, {how}"
    else:
        note = f"Finished basement {sf:,.0f} sq ft, {how}"
    return {"basis": basis, "sf": sf, "note": note, **extra}


def mls_lower_level(ch) -> Optional[float]:
    """Finished lower level implied by an MLS total beside a public-record
    above-ground size, or None."""
    t, g = getattr(ch, "total_finished_sf", None), ch.gla_sf
    if t and g and getattr(ch, "gla_basis", None) == "above_grade" and t > g * 1.03:
        return float(t - g)
    return None


def typical_features(area_sales: list, attachment: Optional[str]) -> dict:
    """What is typical for the area, for a comp whose record, listing and
    photos say nothing: the most common finished-basement status and garage
    size among area sales that show them (at least 5); with no such data, a
    detached house is taken as an unfinished basement and a 2-car garage.
    {"bsmt_sf", "bsmt_why", "garage", "garage_why"}; None where nothing fits."""
    out = {"bsmt_sf": None, "bsmt_why": "", "garage": None, "garage_why": ""}
    sales = [a for a in area_sales or [] if isinstance(a, dict)]
    fin = [float(a["bsmt_finished_sf"]) for a in sales if a.get("bsmt_finished_sf") is not None]
    if len(fin) >= 5:
        done = sorted(v for v in fin if v > 0)
        if len(done) * 2 > len(fin):
            out["bsmt_sf"] = float(_round50(done[len(done) // 2]))
        else:
            out["bsmt_sf"] = 0.0
        out["bsmt_why"] = f"most common among {len(fin)} area sales that show it"
    elif attachment == "detached":
        out["bsmt_sf"], out["bsmt_why"] = 0.0, "no area data; the usual default"
    st = [int(a["garage_stalls"]) for a in sales if a.get("garage_stalls") is not None]
    if len(st) >= 5:
        out["garage"] = max(set(st), key=lambda v: (st.count(v), v))
        out["garage_why"] = f"most common among {len(st)} area sales that show it"
    elif attachment == "detached":
        out["garage"], out["garage_why"] = 2, "no area data; the usual default"
    return out


def infer_garage(c: Comp, typical: Optional[dict], *, best_effort: bool = True) -> dict:
    """The comp's garage stalls with their source: the record (or listing text,
    already read by the mapper), else typical for the area (best effort only),
    which sets c.characteristics.garage_stalls. Stored on c.garage_source."""
    ch = c.characteristics
    prev = getattr(c, "garage_source", None) or {}
    if prev.get("basis") == "assumed":
        return prev
    if ch.garage_stalls is not None:
        src = {"basis": "record", "stalls": ch.garage_stalls, "note": None}
    elif best_effort and typical and typical.get("garage") is not None:
        n = int(typical["garage"])
        ch.garage_stalls = n
        src = {"basis": "assumed", "stalls": n,
               "note": f"Garage not on record; assumed {n}-car ({typical.get('garage_why')})"}
    else:
        src = {"basis": "unknown", "stalls": None, "note": "Garage not known: not adjusted"}
    c.garage_source = src
    return src


def infer(c: Comp, *, owner_sf: Optional[float] = None, photos: Optional[dict] = None,
          best_effort: bool = True, typical: Optional[dict] = None) -> dict:
    """The comp's finished basement figure with its source. Sets
    c.characteristics.bsmt_finished_sf (only where the evidence allows) and
    returns the source dict (also stored on c.bsmt_source).

    basis: owner | record | stated | listing | photos | estimate | unknown.
    Only "estimate" is down-weighted and widens the range."""
    ch = c.characteristics
    rec = ch.bsmt_finished_sf
    if owner_sf is not None:
        ch.bsmt_finished_sf = float(owner_sf)
        src = _src("owner", float(owner_sf), "your figure")
        c.bsmt_source = src
        return src
    if not best_effort:
        src = _src("record", rec, "from the records") if rec is not None else \
            _src("unknown", None, "no record")
        c.bsmt_source = src
        return src
    lst = read_listing(c.remarks, ch.gla_sf)
    says_finished = bool(lst and lst["kind"] in ("finished", "partly_finished"))
    if rec is not None and not (rec == 0 and says_finished):
        src = _src("record", rec, "from the records")
        c.bsmt_source = src
        return src
    contradicted = rec == 0
    fp = footprint(c)
    pr = photo_read(photos)
    if lst and lst.get("stated_sf"):
        sf = float(lst["stated_sf"])
        if fp:
            sf = min(sf, fp)
        src = _src("stated", sf, "stated in the listing", evidence=lst["evidence"])
    elif mls_lower_level(ch) is not None:
        # the MLS total less the public-record above-ground size is the finished
        # lower level the listing counted
        sf = mls_lower_level(ch)
        if fp:
            sf = min(sf, fp)
        src = _src("stated", float(_round50(sf)),
                   f"MLS total {ch.total_finished_sf:,.0f} sq ft less "
                   f"{ch.gla_sf:,.0f} above ground")
    elif says_finished:
        share = (pr["finished_share"] if pr and pr["status"] in ("finished", "partly_finished")
                 and pr["finished_share"] else
                 FINISHED_SHARE if lst["kind"] == "finished" else PARTLY_SHARE)
        how = ("estimated from the listing description and photos"
               if pr and pr["finished_share"] and pr["status"] in ("finished", "partly_finished")
               else "estimated from the listing description")
        if fp:
            src = _src("estimate", float(_round50(share * fp)), how, evidence=lst["evidence"],
                       share=share)
        else:
            src = _src("unknown", None, "the listing says finished but the size is unknown",
                       evidence=lst["evidence"])
    elif lst and lst["kind"] in ("unfinished", "none"):
        src = _src("listing", 0.0, "the listing says " + lst["evidence"].lower(),
                   evidence=lst["evidence"])
    elif pr and pr["status"] in ("unfinished", "none"):
        src = _src("photos", 0.0, "per the listing photos")
    elif pr and pr["status"] in ("finished", "partly_finished") and fp:
        share = pr["finished_share"] or (FINISHED_SHARE if pr["status"] == "finished"
                                         else PARTLY_SHARE)
        src = _src("estimate", float(_round50(share * fp)), "estimated from listing photos",
                   share=share)
    elif typical and typical.get("bsmt_sf") is not None:
        t = float(typical["bsmt_sf"])
        src = {"basis": "assumed", "sf": t, "note":
               ("Finished basement not on record; assumed none" if t == 0 else
                f"Finished basement not on record; assumed about {t:,.0f} sq ft")
               + f" ({typical.get('bsmt_why')})"}
    else:
        src = _src("unknown", None, "no record and nothing in the listing or photos")
    if contradicted:
        src["record_said"] = 0
        src["note"] += " (the property card's 0 looks out of date)"
    ch.bsmt_finished_sf = src["sf"]
    c.bsmt_source = src
    return src


def needs_photo_read(c: Comp, photos: Optional[dict]) -> bool:
    """A comp whose basement is still unknown, has saved photos and no basement
    read yet: worth one low-cost photo look."""
    src = getattr(c, "bsmt_source", None) or {}
    if src.get("basis") not in ("unknown", "assumed", None) and not (
            src.get("basis") == "estimate" and "photos" not in src.get("note", "")):
        return False
    return bool(c.photo_paths) and photo_read(photos) is None
