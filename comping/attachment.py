"""Attachment type of a house: detached, zero_lot_line, condo or unknown.

A zero-lot-line home (twin home, half duplex, side-by-side) is one dwelling on
its own fee parcel that shares a wall with the house next door. It is not a
condominium (no unit in a condo plat) and not a duplex (one parcel, two units,
which screening rejects on the unit count). It sells to a different buyer pool
than a detached house, so comps are matched on it.

classify(row, detail, assessor) -> (type, source, evidence). Signals, strongest
first; the first that decides wins:

1. Condominium: PropStream land use "Condominium", a condo subdivision name
   ("... A CONDO"), a unit number in the address or a "UNIT n" legal
   description, or an assessor land use / style naming a condo.
2. Listing text: "zero lot line", "twin home", "half duplex", "side by side"
   (only next to duplex / twin / ranch / condo / unit / home, so a
   side-by-side refrigerator does not count).
3. Assessor style naming a twin, side-by-side, zero lot line or townhouse.
4. Assessor neighbourhood named "Condo" on a parcel PropStream calls single
   family: assessors (e.g. Elkhorn "34 Rendon Condo") group fee-simple twin
   homes this way.
5. Parcel pattern: a split lot (legal description "PT LOT" / "1/2 LOT", lot type
   "Portion of a lot", or a parcel number ending in a letter such as 00002A) on
   a small lot (at most 7,500 sf) built 1970 or later. Old split lots in town
   centres are mostly detached, hence the year.
6. Otherwise a single-family land use means detached, with no attachment signs;
   no land use at all means unknown.

Lot size alone never decides; it only backs the parcel pattern (5). Extra.yaml
(subject.characteristics.attachment) overrides all of this for the subject.
"""
from __future__ import annotations

import re
from typing import Optional

TYPES = ("detached", "zero_lot_line", "condo", "unknown")
SMALL_LOT_SF = 7500.0
SPLIT_LOT_MIN_YEAR = 1970

ZLL_TEXT = re.compile(
    r"zero[\s-]*lot(?:[\s-]*line)?|twin[\s-]*home|twin[\s-]*house|half[\s-]*(?:of\s+a\s+)?duplex|"
    r"side[\s-]*by[\s-]*side\s+(?:duplex|twin|ranch|condo|unit|home)|"
    r"(?:duplex|twin|ranch|condo|unit|home)s?,?\s+side[\s-]*by[\s-]*side(?!\s+(?:refrig|fridge|washer|w/d))",
    re.I)
ZLL_STYLE = re.compile(r"twin|side[\s-]*by[\s-]*side|zero[\s-]*lot|town\s*house|row\s*house", re.I)
CONDO = re.compile(r"condo", re.I)
SPLIT_LEGAL = re.compile(r"^\s*(?:PT|PRT|PART)\.?\s+(?:OF\s+)?LOT|\b[NSEW]\s*1/2\s+(?:OF\s+)?LOT|"
                         r"\b1/2\s+(?:OF\s+)?LOT", re.I)


def _get(d: Optional[dict], *keys):
    for k in keys:
        v = (d or {}).get(k)
        if v not in (None, ""):
            return v
    return None


def _num(v) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def text_hit(text: Optional[str]) -> Optional[str]:
    """The zero-lot-line phrase in listing text, else None."""
    m = ZLL_TEXT.search(text or "")
    return m.group(0).strip() if m else None


def condo_twin_evidence(row: dict, detail: dict, texts, unit, legal: str) -> Optional[str]:
    """Why a condo looks like a twin home (one unit of a side-by-side pair on
    its own small parcel), else None: twin wording in the listing, or a parcel
    of its own (no unit number) of at most SMALL_LOT_SF."""
    for src, text in texts:
        hit = text_hit(text)
        if hit:
            return f'{src} "{hit}"'
    lot_sf = _num(_get(row, "lotSquareFeet") or _get(detail, "lotSquareFeet"))
    if not unit and not re.match(r"\s*UNIT\s", legal or "", re.I) and lot_sf \
            and lot_sf <= SMALL_LOT_SF:
        return f"own {int(lot_sf):,} sf parcel, no unit number"
    return None


def is_condo_twin(source: Optional[str]) -> bool:
    return "condo-platted twin home" in (source or "")


def classify(row: Optional[dict] = None, detail: Optional[dict] = None,
             assessor: Optional[dict] = None, *, year_built: Optional[int] = None,
             lot_acres: Optional[float] = None) -> tuple[str, str, Optional[str]]:
    """(type, source, evidence) for one property. row: a PropStream result row;
    detail: the PropStream detail; assessor: an assessor record (found or not)."""
    row, detail = row or {}, detail or {}
    arec = assessor if (assessor or {}).get("found", True) else {}
    arec = arec or {}
    use = str(_get(row, "landUse") or _get(detail, "landUse") or "")
    sub = str(_get(row, "subdivision") or _get(detail, "subdivision") or "")
    addr = row.get("address") if isinstance(row.get("address"), dict) else {}
    daddr = detail.get("address") if isinstance(detail.get("address"), dict) else {}
    unit = _get(addr, "unitNumber") or _get(daddr, "unitNumber")
    legal = str(detail.get("legalDescription") or "")
    a_use, a_style = str(arec.get("land_use") or ""), str(arec.get("style") or "")
    nbhd = str(arec.get("neighborhood") or "")

    # 1. condominium (a condo-platted twin home is still a condo; see condo_twin)
    ml = detail.get("mlsListing") if isinstance(detail.get("mlsListing"), dict) else {}
    texts = (("listing remarks", detail.get("details")),
             ("MLS listing remarks", ml.get("details")),
             ("listing remarks", row.get("remarks")))
    condo = None
    if CONDO.search(use):
        condo = ("PropStream land use", use)
    elif re.search(r"\bcondo", sub, re.I):
        condo = ("subdivision name", sub)
    elif CONDO.search(a_use) or CONDO.search(a_style):
        condo = ("assessor land use / style", a_use or a_style)
    elif unit or re.match(r"\s*UNIT\s+\S+", legal, re.I):
        condo = ("unit number", f"unit {unit}" if unit else legal[:40])
    if condo:
        twin = condo_twin_evidence(row, detail, texts, unit, legal)
        if twin:
            return "condo", f"{condo[0]}; condo-platted twin home", f"{condo[1]}; {twin}"
        return "condo", condo[0], condo[1]

    # 2. listing text (PropStream detail remarks, MLS remarks)
    for src, text in texts:
        hit = text_hit(text)
        if hit:
            return "zero_lot_line", src, f'"{hit}"'

    # 3. assessor style
    if ZLL_STYLE.search(a_style):
        return "zero_lot_line", "assessor style", a_style

    sfr = bool(re.search(r"single|residential \(general\)", use, re.I)) or (
        not use and str(_get(detail, "propertyTypeCode") or "").upper() == "SFR")

    # 4. assessor neighbourhood named Condo on a single-family parcel
    if sfr and CONDO.search(nbhd):
        return "zero_lot_line", "assessor neighbourhood", nbhd

    # 5. split parcel on a small, newer lot (lot size is only a supporting hint)
    apn = str(_get(row, "apn") or _get(detail, "apn") or arec.get("parcel") or "")
    split = (SPLIT_LEGAL.search(legal) or
             re.search(r"portion of a lot", str(detail.get("lotType") or ""), re.I) or
             re.search(r"\d[A-Z]$", apn.strip()))
    lot_sf = _num(_get(row, "lotSquareFeet") or _get(detail, "lotSquareFeet"))
    if lot_sf is None:
        ac = _num(lot_acres if lot_acres is not None else arec.get("acres"))
        lot_sf = ac * 43560.0 if ac else None
    yb = year_built or arec.get("year_built") or _num(_get(row, "yearBuilt") or _get(detail, "yearBuilt"))
    if sfr and split and lot_sf and lot_sf <= SMALL_LOT_SF and yb and int(yb) >= SPLIT_LOT_MIN_YEAR:
        return ("zero_lot_line", "parcel pattern (weak)",
                f"split lot ({(split.group(0) if hasattr(split, 'group') else 'split')!s}), "
                f"{int(lot_sf):,} sf lot, built {int(yb)}")

    if sfr:
        return "detached", "single-family land use, no attachment signs", use or "SFR"
    return "unknown", "no attachment facts", None
