"""Pure mapping from captured PropStream payloads to comping models / deal file.

Field names come only from docs/propstream-notes.md. Epoch-millisecond dates are
converted to dates in US Central time. No I/O, no network.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from comping.attachment import classify as classify_attachment, is_condo_twin
from comping import sizes
from comping import style as house_style
from comping.models import Characteristics, Comp, Subject

CENTRAL = ZoneInfo("America/Chicago")
PII_KEY = re.compile(r"owner|mail|buyer|seller|grantee|lender|agent|office|phone|email|contact", re.I)
PHOTO_OK_PREFIX = "photos: qualifying image set"
MLS_ONLY_ISSUE = "price from MLS field only, no recorded deed yet"
MATCH_DAYS = 90
GARAGE_STALL_SF = 240.0
SUBJECT_KEYS = {"condition", "condition_confidence", "target_condition", "finish_tier",
                "rehab_scope", "post_rehab"}


# ------------------------------------------------------------------ helpers

def strip_pii(v: Any) -> Any:
    """Drop every dict key matching the PII regex, at any depth."""
    if isinstance(v, list):
        return [strip_pii(x) for x in v]
    if isinstance(v, dict):
        return {k: strip_pii(x) for k, x in v.items() if not PII_KEY.search(str(k))}
    return v


def to_date(v: Any) -> Optional[date]:
    """Epoch ms (int/float/numeric str) or ISO string -> date in US Central."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.astimezone(CENTRAL).date() if v.tzinfo else v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromtimestamp(float(v) / 1000.0, CENTRAL).date()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _pid(row: Optional[dict], detail: Optional[dict]) -> Optional[str]:
    for src in (row, detail):
        if src:
            for k in ("propertyId", "id"):
                if src.get(k) not in (None, ""):
                    return str(src[k])
    return None


def _first(*vals):
    for v in vals:
        if v is not None and v != "":
            return v
    return None


def haversine_mi(lat1, lon1, lat2, lon2) -> Optional[float]:
    if None in (lat1, lon1, lat2, lon2):
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * 3958.8 * math.asin(math.sqrt(a)), 3)


def _months_before(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + (d.month - 1) - months, 12)
    m += 1
    import calendar
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _scrub_text(t: Optional[str]) -> Optional[str]:
    """Remove phone numbers, emails and URLs from listing remarks (PII)."""
    if not t:
        return None
    t = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[removed]", t)
    t = re.sub(r"https?://\S+|www\.\S+", "[removed]", t)
    t = re.sub(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b", "[removed]", t)
    return t.strip() or None


# ------------------------------------------------------------ characteristics

def _baths(row: dict, detail: dict) -> tuple[Optional[int], Optional[int]]:
    total = _num(_first(detail.get("bathrooms"), row.get("bathrooms")))
    full = _num(_first(detail.get("fullBathrooms"), row.get("fullBathrooms")))
    if total is None:
        return (int(full) if full is not None else None), None
    if full is None:
        full = math.floor(total)
        return int(full), (1 if total - full > 1e-9 else 0)
    diff = total - full
    half = 0 if diff <= 1e-9 else math.ceil(diff - 1e-9)
    return int(full), int(half)


def _garage(row: dict, detail: dict) -> tuple[Optional[int], Optional[str]]:
    gtype_raw = str(_first(detail.get("garageType"), row.get("garageType")) or "").lower()
    gtype = None
    if gtype_raw:
        if re.search(r"\bno\b|none|^0$", gtype_raw):
            gtype = "none"
        elif "detach" in gtype_raw:
            gtype = "detached"
        elif "attach" in gtype_raw:
            gtype = "attached"
        elif "built" in gtype_raw or "basement" in gtype_raw:
            gtype = "built_in"
    spaces = _num(_first(detail.get("parkingSpaces"), row.get("parkingSpaces")))
    sf = _num(_first(detail.get("garageSquareFeet"), row.get("garageSquareFeet")))
    if spaces is not None and spaces > 0:
        return int(spaces), gtype
    if sf is not None and sf > 0:
        return max(1, int(round(sf / GARAGE_STALL_SF))), gtype
    if gtype == "none" or spaces == 0:
        return 0, gtype
    return None, gtype


_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4}
_CAR_GARAGE = re.compile(r"\b(\d|one|two|three|four)(?:\.5)?[\s-]*(?:\+\s*)?car\b"
                         r"([^.]{0,30}?)garage", re.I)


def garage_from_remarks(detail: Optional[dict]) -> Optional[tuple[int, Optional[str], str]]:
    """(stalls, type, source) from listing text such as "2 car attached garage"
    (detail `details`, else `mlsListing.details`); type also from
    `mlsListing.garageType`. None when the text gives no count."""
    detail = detail or {}
    ml = detail.get("mlsListing") if isinstance(detail.get("mlsListing"), dict) else {}
    for src, text in (("listing remarks", detail.get("details")),
                      ("MLS listing remarks", ml.get("details"))):
        m = _CAR_GARAGE.search(text or "")
        if not m:
            continue
        k = m.group(1).lower()
        stalls = int(k) if k.isdigit() else _WORDNUM[k]
        between = (m.group(2) or "").lower()
        gt = str(ml.get("garageType") or "").lower()
        gtype = ("detached" if "detach" in between or "detach" in gt else
                 "attached" if "attach" in between or "attach" in gt else None)
        return stalls, gtype, src
    return None


def characteristics_from(row: Optional[dict], detail: Optional[dict]) -> Characteristics:
    row, detail = row or {}, detail or {}
    full, half = _baths(row, detail)
    stalls, gtype = _garage(row, detail)
    if stalls is None:      # no public-record garage: the listing text, if it says
        g = garage_from_remarks(detail)
        if g:
            stalls, gtype = g[0], (gtype or g[1])
    lot_ac = _num(detail.get("lotAcres"))
    if lot_ac is None:
        lsf = _num(_first(detail.get("lotSquareFeet"), row.get("lotSquareFeet")))
        lot_ac = round(lsf / 43560.0, 4) if lsf else None
    beds = _num(_first(detail.get("bedrooms"), row.get("bedrooms")))
    yb = _num(_first(detail.get("yearBuilt"), row.get("yearBuilt")))
    liv = _num(_first(detail.get("livingSquareFeet"), row.get("livingSquareFeet")))
    sq = _num(_first(detail.get("mlsSquareFeet"), detail.get("squareFeet"),
                     row.get("squareFeet")))
    if liv:     # public-record living area: above grade; a bigger MLS size is a total
        gla, basis = liv, sizes.ABOVE
        tot = sq if sq and sq > liv * sizes.MLS_OVER else None
    else:       # an MLS size alone: its basis is settled per market (build_deal)
        gla, basis, tot = sq, ("mls" if sq else None), None
    sty, sty_src = house_style.style_of(detail=detail, row=row)
    return Characteristics(
        gla_sf=gla, gla_basis=basis, total_finished_sf=tot, style=sty, style_source=sty_src,
        beds=int(beds) if beds is not None else None,
        baths_full=full, baths_half=half,
        bsmt_total_sf=_num(_first(detail.get("basementSquareFeet"), row.get("basementSquareFeet"))),
        bsmt_finished_sf=None,           # not in PropStream data (notes, accuracy item 7)
        garage_stalls=stalls, garage_type=gtype,
        lot_acres=lot_ac,
        year_built=int(yb) if yb is not None else None,
    )


# listing words that make a sale no test of a single-family market price
COMP_ONLY = re.compile(r"\b(1|one)[- ]?party\b|for comp(arable)?s? purposes|comp purposes only|"
                       r"entered for comp", re.I)
MULTI_UNIT = re.compile(r"\bduplex\b|\btwo[- ]family\b|\b(two|2)[- ]units?\b|"
                        r"\b(two|2) (spacious |separate |rental )units\b|"
                        r"\bupper (and|&) lower (units?|flats?)\b", re.I)
# the listing says the lower level is finished living space
FINISHED_LOWER = re.compile(r"\b(finished|remodeled|updated|completed)\s+(lower[- ]level|basement|ll|bsmt)\b|"
                            r"\blower[- ]level\s+(family|rec(reation)?|living)\s+room\b|"
                            r"\bfinished\s+(lower|walk[- ]?out)\b", re.I)


def not_market_sale(detail: Optional[dict], closing: Optional[date] = None) -> Optional[str]:
    """Plain-words reason when the listing shows this is no single-family market
    sale: a listing entered only for comps (one-party, never offered), or a
    duplex / two-unit house. None otherwise, or when there is no listing text."""
    text = (detail or {}).get("details") or ""
    if not text:
        return None
    if COMP_ONLY.search(text):
        from comping.condition_fallback import listing_speaks_for_sale
        ld = to_date((detail or {}).get("mlsListingDate"))
        if closing is None or listing_speaks_for_sale(ld, closing):
            return "listing entered for comps only (never offered on the market)"
    if MULTI_UNIT.search(text):
        return "the listing says duplex or two units: not a single-family house"
    return None


SIZE_CONFLICT = 1.20    # assessor living area over the above-grade size by more than 20%
# round 5: the listing says the lower level holds finished living space ("full
# basement" alone is not enough: on the seen houses it was the unfinished kind)
BSMT_WORDS = re.compile(FINISHED_LOWER.pattern + r"|\brec(reation)?[- ]room\b|\bfamily room down\b|"
                        r"\b(finished|lower[- ]level)\s+(family|bonus|media|game)\s+room\b", re.I)
BSMT_CONFLICT = "the assessor shows no finished basement"


ASSESSOR_SOURCE = "assessor"
MERGE_FACTS = ("gla_sf", "bsmt_finished_sf", "beds", "baths_full", "baths_half",
               "year_built", "garage_stalls", "garage_type", "lot_acres")


def fact_conflicts(a: dict, have: dict, detail: dict, row: dict) -> list[tuple]:
    """Large disagreements between the assessor record (a) and PropStream (have)
    on lot, beds, full baths and year built: [(fact, value to use, source in
    plain words)]. The value consistent with the listing (MLS beds/baths) or
    with a believable house wins; otherwise the assessor's stays, flagged.
    Size is left to the size-basis rules (sizes.py)."""
    from comping.compute.rates import LOT_MIN_PLAUSIBLE
    out = []
    la, lp = _num(a.get("lot_acres")), _num(have.get("lot_acres"))
    if la and lp and max(la, lp) / min(la, lp) > 2:
        if la < LOT_MIN_PLAUSIBLE <= lp:
            out.append(("lot_acres", lp, f"PropStream (the assessor record says {la:.3f} acre, "
                        f"not believable for a house; PropStream says {lp:.2f})"))
        elif lp < LOT_MIN_PLAUSIBLE <= la:
            out.append(("lot_acres", la, f"{ASSESSOR_SOURCE} (PropStream says {lp:.3f} acre, "
                        "not believable for a house)"))
        else:
            out.append(("lot_acres", la, f"{ASSESSOR_SOURCE} (records disagree: PropStream "
                        f"says {lp:.2f} acre)"))
    mls = {"beds": _num(_first(detail.get("mlsBedrooms"), row.get("mlsBedrooms"))),
           "baths_full": _num(_first(detail.get("mlsBathrooms"), row.get("mlsBathrooms")))}
    for k, gap in (("beds", 2), ("baths_full", 2), ("year_built", 15)):
        va, vp = _num(a.get(k)), _num(have.get(k))
        if va is None or vp is None or abs(va - vp) < gap:
            continue
        m = mls.get(k)
        if m is not None and k == "baths_full":
            m = math.floor(m)
        if m is not None and abs(vp - m) < abs(va - m):
            out.append((k, vp, f"PropStream (matches the listing; the assessor record says {va:g})"))
        else:
            out.append((k, va, f"{ASSESSOR_SOURCE} (records disagree: PropStream says {vp:g})"))
    return out


def merge_facts(ch: Characteristics, row: Optional[dict], detail: Optional[dict],
                rec: Optional[dict]) -> tuple[Characteristics, dict]:
    """Each fact from the assessor record first, PropStream second, listing text
    third. Returns (characteristics, {fact: source}). A fact nobody has stays
    None with no source. (The user's extra.yaml, applied later, always wins.)"""
    row, detail = row or {}, detail or {}
    have = {k: getattr(ch, k) for k in MERGE_FACTS}
    ps_src = {k: "PropStream" for k, v in have.items() if v is not None}
    if have.get("garage_stalls") is not None and _garage(row, detail)[0] is None:
        g = garage_from_remarks(detail)
        if g:
            ps_src["garage_stalls"] = g[2]
            if have.get("garage_type") is not None and not _garage(row, detail)[1]:
                ps_src["garage_type"] = g[2]
    a = {}
    if rec and rec.get("found", True):
        a = {"gla_sf": rec.get("gla_sf"), "bsmt_finished_sf": rec.get("bsmt_finished_sf"),
             "beds": rec.get("beds"), "baths_full": rec.get("baths_full"),
             "baths_half": rec.get("baths_half"), "year_built": rec.get("year_built"),
             "garage_stalls": rec.get("garage_stalls_est"), "garage_type": rec.get("garage_type"),
             "lot_acres": rec.get("acres")}
        if rec.get("attachments") and not rec.get("garage_type"):
            a["garage_stalls"], a["garage_type"] = 0, "none"     # card lists no garage
    out, src = {}, {}
    for k in MERGE_FACTS:
        if a.get(k) is not None:
            out[k], src[k] = a[k], ASSESSOR_SOURCE
        elif have[k] is not None:
            out[k], src[k] = have[k], ps_src[k]
    for k, v, why in fact_conflicts(a, have, detail, row):
        out[k] = v
        src[k] = why
    for k in ("beds", "baths_full", "baths_half", "year_built", "garage_stalls"):
        if out.get(k) is not None:
            out[k] = int(out[k])
    merged = Characteristics(**{**ch.__dict__, **{k: out.get(k) for k in MERGE_FACTS}})
    if a:
        sty, sty_src = house_style.style_of(rec=rec, detail=detail, row=row)
        if sty:
            merged.style, merged.style_source = sty, sty_src
            src["style"] = ASSESSOR_SOURCE if sty_src.startswith("assessor") else sty_src
    if src.get("gla_sf") == ASSESSOR_SOURCE and merged.gla_sf is not None:
        # the assessor's size: above grade, unless it is the same figure as an
        # MLS size whose basis is not settled (then it shares that basis)
        same = (ch.gla_sf and abs(merged.gla_sf - ch.gla_sf) <= sizes.MATCH * ch.gla_sf)
        tot = ch.total_finished_sf
        if (ch.gla_basis == sizes.ABOVE and ch.gla_sf and tot
                and merged.gla_sf > ch.gla_sf * sizes.MLS_OVER
                and abs(merged.gla_sf - tot) < abs(merged.gla_sf - ch.gla_sf)):
            # nearer the MLS total than the public-record living area: this
            # assessor figure counts the finished lower level (2265 Innsbrooke:
            # 2,685 against 2,293 living and a 2,718 MLS total), so the living
            # area stays the above-grade size and the assessor figure is a total
            merged.total_finished_sf = max(merged.gla_sf, ch.total_finished_sf or 0)
            src["gla_sf"] = (f"{ps_src.get('gla_sf', 'PropStream')} above-grade size (the "
                             f"assessor's {merged.gla_sf:,.0f} counts the finished lower level)")
            merged.gla_sf, merged.gla_basis = ch.gla_sf, sizes.ABOVE
        elif (ch.gla_basis == sizes.ABOVE and ch.gla_sf
              and merged.gla_sf > ch.gla_sf * SIZE_CONFLICT
              and (FINISHED_LOWER.search(detail.get("details") or "")
                   or (tot and tot > ch.gla_sf * sizes.MLS_OVER))):
            # round 4: the assessor's living area is more than 20% over the
            # PropStream/MLS above-grade size and the listing (or the MLS total)
            # points to a finished lower level: keep the above-grade size and
            # count the rest as finished basement (1032 Stonehaven: 2,272
            # against 1,700, "recently finished lower level")
            extra_sf = merged.gla_sf - ch.gla_sf
            if ch.bsmt_total_sf:
                extra_sf = min(extra_sf, ch.bsmt_total_sf)
            src["gla_sf"] = (f"{ps_src.get('gla_sf', 'PropStream')} above-grade size (the "
                             f"assessor's {merged.gla_sf:,.0f} counts the finished lower level)")
            merged.total_finished_sf = max(merged.gla_sf, ch.total_finished_sf or 0)
            merged.gla_sf, merged.gla_basis = ch.gla_sf, sizes.ABOVE
            if not merged.bsmt_finished_sf:
                merged.bsmt_finished_sf = round(extra_sf)
                src["bsmt_finished_sf"] = ("assessor living area minus the above-grade size "
                                           "(size conflict over 20%)")
        elif not (ch.gla_basis == "mls" and same):
            merged.gla_basis = sizes.ABOVE
            if ch.gla_basis == "mls" and ch.gla_sf and ch.gla_sf > merged.gla_sf * sizes.MLS_OVER:
                merged.total_finished_sf = ch.gla_sf
    if (merged.bsmt_finished_sf is None and not a
            and merged.gla_basis == sizes.ABOVE and merged.gla_sf
            and merged.total_finished_sf
            and merged.total_finished_sf > merged.gla_sf * sizes.MLS_OVER):
        # round 4: no assessor record (the lookup failed, or no source):
        # finished basement = the MLS total finished size minus above grade
        b = merged.total_finished_sf - merged.gla_sf
        if merged.bsmt_total_sf:
            b = min(b, merged.bsmt_total_sf)
        merged.bsmt_finished_sf = round(b)
        src["bsmt_finished_sf"] = "MLS total finished size minus the above-grade size"
    elif (a and src.get("bsmt_finished_sf") == ASSESSOR_SOURCE and not merged.bsmt_finished_sf
          and merged.gla_basis == sizes.ABOVE and merged.gla_sf
          and merged.total_finished_sf
          and merged.total_finished_sf > merged.gla_sf * sizes.MLS_OVER
          and BSMT_WORDS.search(detail.get("details") or "")):
        # round 5: the assessor says no finished basement, but the MLS total is
        # more than 3% over the above-grade size and the listing says the lower
        # level is finished. Marked as a conflict (flag, grade cap, a point of
        # doubt); the figure stays the assessor's: using the MLS difference made
        # 5 seen values worse and fixed none (each MLS total was the above-grade
        # size plus the whole basement footprint, finished or not)
        b = merged.total_finished_sf - merged.gla_sf
        src["bsmt_finished_sf"] = (f"{ASSESSOR_SOURCE} (0); {BSMT_CONFLICT}, but the MLS total "
                                   f"is {b:,.0f} sq ft over the above-grade size and the listing "
                                   "says the lower level is finished: the records disagree")
    return merged, src


SUMMARY_ONLY_ISSUE = "recorded price from summary field only; transaction/deed not confirmed"


def assessor_sale_check(rec: Optional[dict], closing: Optional[date],
                        price: Optional[float] = None) -> Optional[dict]:
    """The assessor's record of this sale (date within 45 days, price-matched), or None."""
    if not rec or not closing:
        return None
    from comping.assessor.accurate import sale_for
    return sale_for(rec, closing, price=price)


def _address(detail: dict) -> str:
    a = detail.get("address") or {}
    street = a.get("streetAddress") or ""
    tail = " ".join(x for x in (a.get("stateCode"), a.get("zip")) if x)
    parts = [p for p in (street, a.get("cityName"), tail) if p]
    return ", ".join(parts)


def subject_from_detail(detail: dict) -> Subject:
    detail = detail or {}
    return Subject(
        address=_address(detail) or _address(row),
        parcel_id=_first(detail.get("apn"), detail.get("apnUnformatted")),
        lat=_num(detail.get("latitude")), lon=_num(detail.get("longitude")),
        subdivision=detail.get("subdivision") or None,
        characteristics=characteristics_from(None, detail),
    )


# ------------------------------------------------------------------- the sale

def _sale_obj_txn(o: Any) -> Optional[dict]:
    """The photo-viewer detail (m=G) has no transactions[]; its public-record
    sales are lastSale / priorSale objects. Shape them like a transaction."""
    if not isinstance(o, dict) or o.get("saleAmount") in (None, ""):
        return None
    return {"saleDate": o.get("saleDate"), "recordingDate": o.get("recordingDate"),
            "amount": o.get("saleAmount"),
            "amountEstimated": bool(o.get("amountEstimated") or o.get("saleAmountEstimated")),
            "documentNumber": o.get("documentNumber"), "documentType": o.get("documentType"),
            "transactionType": o.get("transactionType"),
            "purchaseMethod": o.get("purchaseMethod"),
            "interFamily": o.get("interFamily"), "foreclosure": o.get("foreclosure"),
            "reoSale": o.get("reoSale"), "multiParcel": o.get("multiParcel")}


def _transactions(detail: dict) -> list:
    tx = detail.get("transactions")
    if isinstance(tx, list) and tx:
        return tx
    return [t for t in (_sale_obj_txn(detail.get("lastSale")),
                        _sale_obj_txn(detail.get("priorSale"))) if t]


def _usable_txns(detail: dict) -> list[tuple[date, dict]]:
    out = []
    for t in _transactions(detail):
        if not isinstance(t, dict) or t.get("amountEstimated"):
            continue
        amt = _num(t.get("amount"))
        d = to_date(t.get("saleDate")) or to_date(t.get("recordingDate"))
        if amt and amt > 0 and d:
            out.append((d, t))
    return out


def _closest(target: date, txns: list[tuple[date, dict]]):
    best = None
    for d, t in txns:
        gap = abs((d - target).days)
        if gap <= MATCH_DAYS and (best is None or gap < best[0]):
            best = (gap, d, t)
    return best and (best[1], best[2])


def resolve_sale(row: Optional[dict], detail: Optional[dict]) -> Optional[dict]:
    """Decide price and closing date. Returns None when no honest price exists."""
    row, detail = row or {}, detail or {}
    notes: list[str] = []
    txns = _usable_txns(detail)
    n_est = sum(1 for t in _transactions(detail)
                if isinstance(t, dict) and t.get("amountEstimated"))
    if n_est:
        notes.append(f"{n_est} public-record transaction(s) with estimated amount ignored")

    status = detail.get("mlsListingStatus") or row.get("mlsListingStatus")
    mls_date = to_date(_first(detail.get("mlsSaleDate"), row.get("mlsSaleDate"))) \
        if (status is None or str(status).upper() == "SOLD") else None
    mls_amt = _num(_first(detail.get("mlsListingAmount"), row.get("mlsListingAmount")))

    if mls_date:
        m = _closest(mls_date, txns)
        if m:
            d, t = m
            if mls_amt and abs(mls_amt - float(t["amount"])) / float(t["amount"]) > 0.05:
                notes.append(f"MLS amount {mls_amt:.0f} differs from recorded {float(t['amount']):.0f}; "
                             "recorded used")
            return {"date": d, "price": float(t["amount"]), "txn": t, "unresolved": None,
                    "mls_date": mls_date, "notes": notes}
        if mls_amt and mls_amt > 0:
            return {"date": mls_date, "price": mls_amt, "txn": None,
                    "unresolved": MLS_ONLY_ISSUE, "mls_date": mls_date, "notes": notes}
        return None

    target = to_date(_first(row.get("lastSaleDate"), detail.get("lastSaleDate")))
    if txns:
        m = _closest(target, txns) if target else max(txns, key=lambda x: x[0])
        if m:
            d, t = m
            return {"date": d, "price": float(t["amount"]), "txn": t, "unresolved": None,
                    "mls_date": None, "notes": notes}
        return None
    if n_est:
        return None
    amt = _num(_first(row.get("lastSaleAmount"), detail.get("lastSaleAmount")))
    if target and amt and amt > 0:
        notes.append("recorded price from summary fields; transaction detail not seen")
        return {"date": target, "price": amt, "txn": None,
                "unresolved": SUMMARY_ONLY_ISSUE,
                "mls_date": None, "notes": notes}
    return None


def _classify(txn: Optional[dict], detail: dict) -> tuple[str, Optional[str], list[str]]:
    doc = (txn or {}).get("documentType")
    text = f"{doc or ''} {(txn or {}).get('transactionType') or ''}".lower()
    notes: list[str] = []
    if detail.get("flipper"):
        notes.append("flipper flag: investor resale, kept arms_length (KB 3.1)")
    if detail.get("distressed"):
        notes.append("distressed flag set")
    if (txn or {}).get("interFamily"):
        st = "related_party"
        notes.append("public record marks an inter-family transfer")
    elif "sheriff" in text:
        st = "other"
    elif re.search(r"non[- ]?arm", text):
        st = "other"
    elif "quit" in text:
        st = "other"
    elif re.search(r"personal rep|executor|administrator|estate", text):
        st = "estate"
    elif (detail.get("foreclosed") or (txn or {}).get("foreclosure") or (txn or {}).get("reoSale")
          or "foreclos" in text or re.search(r"\breo\b", text)):
        st = "reo"
    else:
        st = "arms_length"
    if st == "other":
        notes.append(f"deed/transaction type '{doc} / {(txn or {}).get('transactionType')}': "
                     "not a market sale")
    return st, doc, notes


# ---------------------------------------------------------------- image sets

# a set dated this few days after the closing still shows the house as sold:
# PropStream often dates the listing's set when the sale is posted, and no
# remodel fits in three weeks
AFTER_SALE_GRACE_DAYS = 21


LISTING_SALE_MATCH_DAYS = 90


def _listing_image_set(detail: Optional[dict], sale_date: date) -> list:
    """The searched property's own detail carries its MLS listing photos as
    `imageUrls` (no viewer imageSets). Use them as one set, dated by that
    listing's list date, only when that listing's sale is this sale."""
    d = detail or {}
    raw = d.get("imageUrls")
    urls = [u.strip() for u in (raw.split(",") if isinstance(raw, str) else raw or [])
            if isinstance(u, str) and u.strip() and "photo_coming_soon" not in u]
    if not urls:
        return []
    ml = d.get("mlsListing") if isinstance(d.get("mlsListing"), dict) else {}
    sold = to_date(d.get("mlsLastSaleDate") or ml.get("lastSaleDate"))
    listed = to_date(ml.get("lastSaleListingDate") or d.get("mlsListingDate"))
    if sold is None or listed is None or abs((sold - sale_date).days) > LISTING_SALE_MATCH_DAYS:
        return []
    return [{"date": listed.isoformat(), "images": [{"url": u} for u in urls]}]


def select_image_set(detail: Optional[dict], sale_date: Optional[date],
                     max_months_before: int = 12) -> tuple[Optional[dict], str]:
    """(set, note). A set qualifies when dated on or before the sale date (or at
    most AFTER_SALE_GRACE_DAYS after it) and within max_months_before months
    before it; the latest set on or before the sale wins, else the earliest in
    the grace window."""
    sets = (detail or {}).get("imageSets") or []
    if sale_date is None:
        return None, "no sale date; image sets cannot be matched to a sale"
    if not sets:
        sets = _listing_image_set(detail, sale_date)
    if not sets:
        return None, "no dated image sets in detail (primaryImagePath has no date)"
    floor = _months_before(sale_date, max_months_before)
    dated, undated = [], 0
    for i, s in enumerate(sets):
        d = to_date((s or {}).get("date"))
        if d is None:
            undated += 1
            continue
        urls = [im.get("url") for im in (s.get("images") or []) if isinstance(im, dict) and im.get("url")]
        dated.append((d, i, urls))
    ok = [x for x in dated if floor <= x[0] <= sale_date and x[2]]
    if ok:
        d, i, urls = max(ok, key=lambda x: x[0])
        return ({"date": d, "index": i, "urls": urls},
                f"image set dated {d} qualifies for sale {sale_date}")
    grace = sale_date + timedelta(days=AFTER_SALE_GRACE_DAYS)
    soon = [x for x in dated if sale_date < x[0] <= grace and x[2]]
    if soon:
        d, i, urls = min(soon, key=lambda x: x[0])
        return ({"date": d, "index": i, "urls": urls},
                f"image set dated {d} qualifies for sale {sale_date} "
                f"({(d - sale_date).days} days after it, too soon for work to change the house)")
    parts = []
    after = [x[0] for x in dated if x[0] > sale_date]
    old = [x[0] for x in dated if x[0] < floor]
    if after:
        parts.append(f"{len(after)} set(s) dated after the sale ({max(after)})")
    if old:
        parts.append(f"{len(old)} set(s) older than {max_months_before} months before the sale "
                     f"(newest {max(old)})")
    if undated:
        parts.append(f"{undated} set(s) without a date")
    if any(floor <= x[0] <= sale_date and not x[2] for x in dated):
        parts.append("qualifying-date set has no images")
    return None, (f"no image set qualifies for sale {sale_date}: " + "; ".join(parts))


def pick_image_set(detail: Optional[dict], sale_date: Optional[date],
                   max_months_before: int = 12) -> Optional[dict]:
    return select_image_set(detail, sale_date, max_months_before)[0]


# ------------------------------------------------------------------ listed or deed only

LISTED_MATCH_DAYS = 60       # a listing's sale date this close to the recorded sale: the same sale
LISTED_BACK_DAYS = 365       # a listing this long before the sale can be the one that sold it


def listing_status(row: Optional[dict], detail: Optional[dict], closing: Optional[date],
                   price: Optional[float] = None) -> tuple[Optional[bool], Optional[str]]:
    """(listed, note) for the sale on ``closing``.

    listed True: the sale went through a listing (an MLS row, days on market,
    or the listing's sale date matches); False: a deed-only transfer (public
    record only: family, estate, off-market) whose price the market never
    tested; None: not enough data to tell. The note says so in plain words and,
    when a deed-only price is below the house's own earlier listed sale, says
    that too ("below its earlier listed sale")."""
    row, detail = row or {}, detail or {}
    if closing is None:
        return None, None
    types = str(row.get("type") or "")
    md = to_date(_first(detail.get("mlsSaleDate"), detail.get("mlsLastSaleDate")))
    ld = to_date(_first(row.get("mlsListingDate"), detail.get("mlsListingDate")))
    if "M" in types.split("+") or (md and abs((md - closing).days) <= LISTED_MATCH_DAYS) \
            or (row.get("daysOnMarket") and ld and 0 <= (closing - ld).days <= LISTED_BACK_DAYS):
        return True, None
    if not types and not detail:
        return None, None
    note = "deed-only transfer: no listing for this sale, so the market never tested its price"
    prior = _num(detail.get("mlsLastSaleAmount"))
    if md and prior and price and md < closing and price < 0.97 * prior:
        note += (f"; below its earlier listed sale ({prior:,.0f} on {md.isoformat()}), "
                 "not a market price")
    return False, note


# ------------------------------------------------------------------ the comp

def comp_from(row: Optional[dict], detail: Optional[dict],
              subject: Optional[Subject] = None,
              assessor: Optional[dict] = None) -> Optional[Comp]:
    """Map one captured sale to a Comp, or None when no honest price/date exists."""
    if not row and not detail:
        return None
    row, detail = row or {}, detail or {}
    pid = _pid(row, detail)
    sale = resolve_sale(row, detail)
    if pid is None or sale is None:
        return None
    closing = sale["date"]
    txn = sale["txn"]
    sale_type, deed_type, snotes = _classify(txn, detail)
    log = list(sale["notes"]) + snotes
    if row.get("flipLength"):
        log.append(f"flipLength {row['flipLength']}")
    if sale["unresolved"] == MLS_ONLY_ISSUE:
        log.append("sale date is MLS sale date; no matching public-record transaction within 90 days")
    elif txn:
        log.append(f"price and closing date from public-record transaction"
                   f"{' ' + str(txn.get('documentNumber')) if txn.get('documentNumber') else ''}")

    listed, lnote = listing_status(row, detail, closing, sale["price"])
    if lnote:
        log.append(lnote)
        if "below its earlier listed sale" in lnote and sale_type == "arms_length":
            sale_type = "other"
            log.append("not arm's length: a deed-only transfer below the house's own "
                       "earlier listed sale is left out as a comp")

    bad = not_market_sale(detail, closing)
    if bad:
        log.append(f"left out as a comp: {bad}")
        if sale_type == "arms_length":
            sale_type = "other"

    iset, note = select_image_set(detail, closing)
    log.append(f"{PHOTO_OK_PREFIX} {iset['date']} ({len(iset['urls'])} images)" if iset
               else f"photos: {note}")

    ch = characteristics_from(row, detail)
    if _garage(row, detail)[0] is None and ch.garage_stalls is not None:
        log.append(f"garage stalls {ch.garage_stalls} from {garage_from_remarks(detail)[2]} "
                   "(no public-record garage data)")
    if assessor is not None:
        ch, src = merge_facts(ch, row, detail, assessor)
        if src:
            log.append("fact sources: " + ", ".join(f"{k}={v}" for k, v in src.items()))
        if assessor.get("found", True):
            log.append(f"assessor card: grade {assessor.get('grade') or '?'}, kitchen "
                       f"{assessor.get('kitchen_condition') or '?'}, bath "
                       f"{assessor.get('bath_condition') or '?'}, inspected "
                       f"{assessor.get('inspection_date') or '?'}")
        a_sale = assessor_sale_check(assessor, closing, sale["price"])
        if a_sale:
            log.append(f"assessor sale {a_sale['date']} doc {a_sale.get('document')}: "
                       f"{a_sale.get('validity') or '?'} ({a_sale.get('conveyance') or '?'})")
            if a_sale.get("validity") == "invalid" and sale_type == "arms_length":
                sale_type = "other"
                log.append("not arm's length: the assessor marks this sale Invalid")
            elif (a_sale.get("validity") == "valid" and sale["unresolved"] == SUMMARY_ONLY_ISSUE
                  and a_sale.get("price") and sale["price"]
                  and abs(a_sale["price"] - sale["price"]) <= 0.01 * sale["price"]):
                sale["unresolved"] = None
                log.append(f"summary-field price confirmed by the assessor's valid sale "
                           f"(doc {a_sale.get('document')}, {a_sale['price']:,.0f})")
            elif a_sale.get("validity") == "valid" and sale_type != "arms_length":
                log.append(f"note: assessor marks this sale Valid; kept as {sale_type} "
                           "from the deed type")
        elif assessor.get("found", True):
            log.append("assessor lists no sale within 45 days of this closing")
    if ch.gla_sf is None:
        log.append("GLA unknown: no assessor, public-record or MLS square footage")
    att, att_src, att_ev = classify_attachment(row, detail, assessor,
                                               year_built=ch.year_built, lot_acres=ch.lot_acres)
    ch.attachment = att
    ch.condo_twin = True if is_condo_twin(att_src) else None
    log.append(f"attachment: {att} ({att_src}{': ' + att_ev if att_ev else ''})")
    lat = _num(_first(detail.get("latitude"), row.get("latitude")))
    lon = _num(_first(detail.get("longitude"), row.get("longitude")))
    sub = _first(detail.get("subdivision"), row.get("subdivision"))
    same = bool(subject and subject.subdivision and sub
                and str(sub).strip().lower() == str(subject.subdivision).strip().lower())
    bldg = bool(subject and subject.characteristics.attachment == "condo" and same_building(
        _address(detail) or _address(row), _first(detail.get("apn"), row.get("apn")),
        subject.address, subject.parcel_id))
    return Comp(
        comp_id=f"ps{pid}-{closing.isoformat()}",
        source_ids={"propstream_id": pid,
                    "listing_id": _first(detail.get("mlsListingId")),
                    "parcel": _first(detail.get("apn"), row.get("apn")),
                    "retr_doc": (txn or {}).get("documentNumber")},
        address=_address(detail) or _address(row),
        lat=lat, lon=lon, subdivision=sub or None,
        sale_price=sale["price"], closing_date=closing,
        contract_date=None, contract_date_estimated=True,
        sale_type=sale_type, concessions_usd=None,
        characteristics=ch,
        distance_mi=haversine_mi(subject.lat, subject.lon, lat, lon) if subject else None,
        same_subdivision=same,
        same_building=bldg,
        deed_type=deed_type,
        multi_parcel=bool(_first(detail.get("multiParcel"), row.get("multiParcel"))),
        remarks=_scrub_text(detail.get("details")),
        remarks_date=(lambda d: d.isoformat() if d else None)(to_date(detail.get("mlsListingDate"))),
        listed=listed,
        unresolved_issue=sale["unresolved"],
        verification_log=log,
    )


# ------------------------------------------------------------ rows and dedupe

def _row_date(r: dict) -> Optional[date]:
    return to_date(_first(r.get("lastSaleDate"), r.get("mlsListingDate")))


def dedupe_rows(rows: list[dict]) -> list[dict]:
    """Merge M and P rows of the same property and sale (dates within 90 days).
    The M row is the base; missing fields are filled from the other row."""
    groups: list[list[dict]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        pid, d = _pid(r, None), _row_date(r)
        for g in groups:
            if _pid(g[0], None) != pid:
                continue
            gd = _row_date(g[0])
            if (gd is None and d is None) or (gd and d and abs((gd - d).days) <= MATCH_DAYS):
                g.append(r)
                break
        else:
            groups.append([r])
    out = []
    for g in groups:
        g = sorted(g, key=lambda r: 0 if r.get("type") == "M" else 1)
        merged = dict(g[0])
        for other in g[1:]:
            for k, v in other.items():
                if merged.get(k) in (None, "") and v not in (None, ""):
                    merged[k] = v
        types = sorted({r.get("type") for r in g if r.get("type")})
        if types:
            merged["type"] = "+".join(types)
        out.append(merged)
    return out


def reserve_candidates(capture: dict, subject_property_id: str, subject: Subject,
                       attachment: Optional[str], assessor: Optional[dict] = None,
                       exclude: Optional[set] = None, town: Optional[str] = None) -> list[Comp]:
    """Sales of the subject's own kind from the saved pulls whose photo viewer
    was not opened: the run's reserve when too few candidates qualify (best
    effort widens into them by age, size and distance). Same kind only: a
    detached subject gets detached sales, a twin home twin homes, a condo
    condos; never another kind. Other towns are left out (no location
    adjustment). Facts from the row and the assessor; no listing text or photos."""
    details = _details(capture)
    find_town = town_finder(details)
    assessor = assessor or {}
    exclude = exclude or set()
    kind = subject_kind(attachment)
    best: dict[str, dict] = {}
    for r in dedupe_rows(_all_rows(capture)):
        pid = _pid(r, None)
        if pid is None or pid == str(subject_property_id) or pid in details:
            continue
        if pid not in best or (_row_date(r) or date.min) > (_row_date(best[pid]) or date.min):
            best[pid] = r
    out = []
    for pid, r in best.items():
        arec = assessor.get(pid) or {}
        found = arec if arec.get("found") else None
        if is_same_kind(r, None, kind, found) is not True:
            continue
        if kind != "condo" and found and (arec.get("units") or 0) > 1:
            continue
        c = comp_from(r, None, subject, assessor=assessor.get(pid))
        if c is None or c.comp_id in exclude:
            continue
        if kind != "condo" and c.characteristics.attachment != attachment:
            continue
        if not _same_town(find_town(details.get(pid), r), town):
            continue
        c.from_reserve = True
        c.verification_log.append("reserve sale from the saved area pull: photo viewer not "
                                  "opened, no listing text or photos captured")
        out.append(c)
    out.sort(key=lambda c: (c.distance_mi if c.distance_mi is not None else 99, c.comp_id))
    return out


def _all_rows(capture: dict, tag_window: bool = False) -> list[dict]:
    """Every comparables row of every pull. With tag_window, each row (a copy)
    carries "_pull_window": (saleDateMin, saleDateMax) of the search it came from."""
    rows: list[dict] = []
    for c in capture.get("comparables") or []:
        r = c.get("rows") if isinstance(c, dict) else None
        if not isinstance(r, list):
            continue
        win = None
        if tag_window:
            body = c.get("body") or {}
            lo, hi = to_date(body.get("saleDateMin")), to_date(body.get("saleDateMax"))
            win = (lo, hi) if (lo or hi) else None
        for x in r:
            if isinstance(x, dict):
                rows.append({**x, "_pull_window": win} if tag_window else x)
    return rows


def _details(capture: dict) -> dict:
    out = {}
    for k, v in (capture.get("details") or {}).items():
        if isinstance(v, dict):
            v = dict(v)
            v.setdefault("propertyId", str(k))
            out[str(k)] = v
    return out


NON_SFR = re.compile(r"condo|commercial|vacant|land\b|county owned|duplex|triplex|"
                     r"multi|apartment|mobile|manufactured|industrial|agricult|farm|exempt",
                     re.I)


def is_single_family(row: Optional[dict], detail: Optional[dict] = None) -> Optional[bool]:
    """True / False from landUse or propertyTypeCode; None when neither is given."""
    row, detail = row or {}, detail or {}
    code = str(_first(detail.get("propertyTypeCode"), row.get("propertyTypeCode")) or "")
    use = str(_first(row.get("landUse"), detail.get("landUse")) or "")
    if use:
        if NON_SFR.search(use):
            return False
        return bool(re.search(r"single|residential \(general\)", use, re.I))
    if code:
        return code.upper() == "SFR"
    return None


def is_condo(row: Optional[dict], detail: Optional[dict] = None,
             assessor: Optional[dict] = None) -> bool:
    """A condominium unit (PropStream land use, condo subdivision, assessor
    style, a unit in a condo plat). Commercial, land and the like never are."""
    row, detail = row or {}, detail or {}
    use = str(_first(row.get("landUse"), detail.get("landUse")) or "")
    if use and NON_SFR.search(use) and not re.search(r"condo", use, re.I):
        return False
    code = str(_first(detail.get("propertyTypeCode"), row.get("propertyTypeCode")) or "")
    if not use and code.upper() == "CONDO":
        return True
    return classify_attachment(row, detail, assessor)[0] == "condo"


def subject_kind(attachment: Optional[str]) -> str:
    """'condo' for a condo subject, else 'house' (detached or twin home)."""
    return "condo" if attachment == "condo" else "house"


def is_same_kind(row: Optional[dict], detail: Optional[dict], kind: str,
                 assessor: Optional[dict] = None) -> Optional[bool]:
    """Whether a sale is the subject's kind of property. Houses and twin homes:
    single-family by land use (unchanged; None when unknown). Condos: a condo."""
    if kind == "condo":
        return is_condo(row, detail, assessor)
    return is_single_family(row, detail)


def kind_reason(row: Optional[dict], detail: Optional[dict], kind: str) -> str:
    use = _first((row or {}).get("landUse"), (detail or {}).get("landUse")) or "?"
    return f"not a condo ({use})" if kind == "condo" else f"not single-family ({use})"


_DIRS = {"n", "s", "e", "w", "north", "south", "east", "west", "ne", "nw", "se", "sw"}
_SUFFIX = {"rd": "road", "road": "road", "st": "street", "street": "street", "ave": "avenue",
           "av": "avenue", "avenue": "avenue", "dr": "drive", "drive": "drive", "ln": "lane",
           "lane": "lane", "ct": "court", "court": "court", "cir": "circle", "circle": "circle",
           "blvd": "boulevard", "boulevard": "boulevard", "pl": "place", "place": "place",
           "ter": "terrace", "terrace": "terrace", "way": "way", "trl": "trail", "trail": "trail",
           "pkwy": "parkway", "parkway": "parkway", "hwy": "highway", "mnr": "manor",
           "manor": "manor"}


def building_key(address: Optional[str]) -> Optional[str]:
    """'210 E Remer Rd #205, Elkhorn' -> '210 remer road': street number and name
    without unit, directionals or suffix spelling, so units of one building match
    (also '210 E REMER RD 205', the assessor's way of writing the unit)."""
    street = str(address or "").split(",")[0].lower()
    street = re.sub(r"\s*(?:#|\bunit\b|\bapt\b|\bste\b|\bsuite\b)\s*\S+$", "", street)
    toks = re.findall(r"[a-z0-9]+", street)
    if len(toks) >= 3 and toks[-1].isdigit() and toks[-2] in _SUFFIX:
        toks = toks[:-1]
    if len(toks) < 2 or not toks[0].isdigit():
        return None
    num, rest = toks[0], [t for t in toks[1:] if t not in _DIRS]
    rest = [_SUFFIX.get(t, t) for t in rest]
    return " ".join([num] + rest) if rest else None


def plat_key(parcel: Optional[str]) -> Optional[str]:
    """Condo plat prefix of a parcel number ('YJCV1 00205' -> 'yjcv1')."""
    p = str(parcel or "").strip().lower()
    m = re.match(r"^([a-z]+\d*)\s+\d+$", p)
    return m.group(1) if m else None


def same_building(address: Optional[str], parcel: Optional[str],
                  s_address: Optional[str], s_parcel: Optional[str]) -> bool:
    a, b = building_key(address), building_key(s_address)
    if a and b and a == b:
        return True
    pa, pb = plat_key(parcel), plat_key(s_parcel)
    return bool(pa and pb and pa == pb)


def _in_window(d: date, win: Optional[tuple]) -> bool:
    lo, hi = win
    return (lo is None or d >= lo) and (hi is None or d <= hi)


def area_sales_split(rows: list[dict], details: Optional[dict] = None,
                     assessor: Optional[dict] = None, kind: str = "house") -> tuple[list, list]:
    """(area_sales, rejected) from sold rows (any radius). Same price rules as
    comp_from. Left out, each with a reason in `rejected`: no honest price,
    not single-family (condo, commercial, land ... by landUse), non-arms-length
    (quit claim, sheriff, estate, REO, related party ...),
    multi-parcel, more than one residential unit, and a sale date outside every
    pull window the row came from (e.g. an old public-record sale on a row the
    app returned for a recent MLS sale). Duplicate sales collapse.

    Each area sale carries date, price, gla_sf, beds, baths, garage stalls,
    year_built, lot_acres and units; finished basement and condition are
    unknown (None)."""
    details = {str(k): v for k, v in (details or {}).items()}
    assessor = {str(k): v for k, v in (assessor or {}).items()}
    find_town = town_finder(details)
    windows: dict = {}
    for r in rows:
        if isinstance(r, dict) and r.get("_pull_window"):
            windows.setdefault(_pid(r, None), []).append(r["_pull_window"])
    seen, out, rej = set(), [], []

    def reject(pid, d, reason):
        rej.append({"property_id": pid, "sale_date": d.isoformat() if d else None,
                    "reason": reason})

    for r in dedupe_rows(rows):
        pid = _pid(r, None)
        c = comp_from(r, details.get(pid), assessor=assessor.get(pid))
        if c is None:
            reject(pid, _row_date(r), "no honest price or sale date")
            continue
        key = (pid, c.closing_date)
        if key in seen:
            continue
        seen.add(key)
        units = _num(_first(r.get("residentialUnits"), (details.get(pid) or {}).get("residentialUnits")))
        arec = assessor.get(pid) or {}
        if arec.get("found") and arec.get("units") is not None:
            units = float(arec["units"])          # the assessor's unit count wins
        sfr = is_same_kind(r, details.get(pid), kind, arec or None)
        if kind == "condo":
            units = None                  # a condo row counts the units of its building
        if sfr is False:
            reject(pid, c.closing_date, kind_reason(r, details.get(pid), kind))
        elif c.sale_type != "arms_length":
            why = ("assessor: Invalid sale" if any("assessor marks this sale Invalid" in x
                                                   for x in c.verification_log) else c.sale_type)
            reject(pid, c.closing_date, f"not arm's length ({why})")
        elif c.multi_parcel:
            reject(pid, c.closing_date, "multi-parcel sale")
        elif units is not None and units > 1:
            reject(pid, c.closing_date, f"more than one residential unit ({int(units)})")
        elif windows.get(pid) and not any(_in_window(c.closing_date, w) for w in windows[pid]):
            reject(pid, c.closing_date, "sale date outside the pull window")
        else:
            ch = c.characteristics
            out.append({"date": c.closing_date.isoformat(), "price": c.sale_price,
                        "gla_sf": ch.gla_sf, "gla_basis": ch.gla_basis,
                        "total_finished_sf": ch.total_finished_sf, "style": ch.style,
                        "beds": ch.beds, "baths_full": ch.baths_full,
                        "baths_half": ch.baths_half, "garage_stalls": ch.garage_stalls,
                        "bsmt_finished_sf": ch.bsmt_finished_sf, "condition": None,
                        "year_built": ch.year_built, "lot_acres": ch.lot_acres,
                        "units": int(units) if units is not None else None,
                        "attachment": ch.attachment,
                        "attachment_source": next((x.split(" (", 1)[1].rstrip(")")
                                                   for x in c.verification_log
                                                   if x.startswith("attachment: ")), None),
                        "address": c.address or None,
                        "town": find_town(details.get(pid), r),
                        "facts_from": ("assessor" if (assessor.get(pid) or {}).get("found")
                                       else "propstream")})
    return out, rej


def area_sales_from(rows: list[dict], details: Optional[dict] = None) -> list[dict]:
    """area_sales records only (see area_sales_split for the rules)."""
    return area_sales_split(rows, details)[0]


def reject_summary(rejected: list[dict]) -> dict:
    """{reason (without the detail in brackets): count}."""
    out: dict = {}
    for r in rejected or []:
        k = re.sub(r"\s*\(.*\)$", "", str(r.get("reason") or "?"))
        out[k] = out.get(k, 0) + 1
    return out


# ----------------------------------------------------------------- the deal

def _candidates(capture: dict, subject_property_id: str, subject: Subject,
                rejected: Optional[list] = None,
                assessor: Optional[dict] = None) -> list[Comp]:
    """Comps for every captured detail except the subject. Non-single-family
    properties (condo ...) and sales with no honest price go to `rejected`
    with a reason when a list is given."""
    details = _details(capture)
    by_pid: dict[str, list[dict]] = {}
    for r in dedupe_rows(_all_rows(capture)):
        by_pid.setdefault(_pid(r, None), []).append(r)
    comps = []
    for pid, det in details.items():
        if pid == str(subject_property_id):
            continue
        rows = sorted(by_pid.get(pid, []), key=lambda r: _row_date(r) or date.min, reverse=True)
        row = rows[0] if rows else None
        c = comp_from(row, det, subject, assessor=(assessor or {}).get(pid))
        if c is None:
            if rejected is not None:
                rejected.append({"comp_id": f"ps{pid}", "address": _address(det) or None,
                                 "reason": "no honest price or sale date"})
            continue
        arec = (assessor or {}).get(pid) or {}
        kind = subject_kind(subject.characteristics.attachment if subject else None)
        same = is_same_kind(row, det, kind, arec if arec.get("found") else None)
        if same is False and not (kind == "house" and c.characteristics.condo_twin):
            if rejected is not None:
                rejected.append({"comp_id": c.comp_id, "address": c.address or None,
                                 "reason": kind_reason(row, det, kind)})
            continue
        if kind != "condo" and arec.get("found") and (arec.get("units") or 0) > 1:
            if rejected is not None:
                rejected.append({"comp_id": c.comp_id, "address": c.address or None, "reason":
                                 f"assessor record: {arec['units']} dwelling units "
                                 f"({arec.get('land_use') or '?'})"})
            continue
        mu = _listing_multi_unit(det, c.closing_date)
        if mu:
            if rejected is not None:
                rejected.append({"comp_id": c.comp_id, "address": c.address or None,
                                 "reason": f"listing text says multi-unit (\"{mu}\")"})
            continue
        comps.append(c)
    return comps


def _row_candidates(capture: dict, subject_property_id: str, subject: Subject,
                    attachment: Optional[str], assessor: Optional[dict] = None) -> list[Comp]:
    """Candidates built from sold rows whose detail was not captured (the photo
    viewer was not opened), only when the subject's attachment type is rare
    (zero lot line): every same-type sale, and every condo-platted twin home
    (support only); for a condo subject, every condo sale. Facts come from the row and the assessor; there is no
    listing text and no photos, so condition is the assessor prior at best."""
    if attachment not in ("zero_lot_line", "condo"):
        return []
    details = _details(capture)
    assessor = assessor or {}
    best: dict[str, dict] = {}
    for r in dedupe_rows(_all_rows(capture)):
        pid = _pid(r, None)
        if pid is None or pid == str(subject_property_id) or pid in details:
            continue
        if pid not in best or (_row_date(r) or date.min) > (_row_date(best[pid]) or date.min):
            best[pid] = r
    out = []
    for pid, r in best.items():
        arec = assessor.get(pid) or {}
        if attachment != "condo" and arec.get("found") and (arec.get("units") or 0) > 1:
            continue
        if attachment == "condo" and not is_condo(r, None, arec if arec.get("found") else None):
            continue
        c = comp_from(r, None, subject, assessor=assessor.get(pid))
        if c is None:
            continue
        ch = c.characteristics
        if attachment == "condo" or ch.attachment == attachment or ch.condo_twin:
            c.verification_log.append("candidate built from the sold row: photo viewer not "
                                      "opened, no listing text or photos captured")
            out.append(c)
    return out


def _listing_multi_unit(detail: Optional[dict], closing: Optional[date]) -> Optional[str]:
    """The multi-unit phrase from the listing for this sale (duplex, ...), else None."""
    from comping.condition_fallback import listing_speaks_for_sale, says_multi_unit
    detail = detail or {}
    ld = to_date(detail.get("mlsListingDate"))
    if not listing_speaks_for_sale(ld, closing):
        return None
    return says_multi_unit(detail.get("details"))


def condition_fallbacks(capture: dict, comps: list[dict], assessor: Optional[dict]) -> dict:
    """{comp_id: low-confidence condition at sale} from listing text, permits,
    age and the assessor card (comping.condition_fallback). Used by the run
    only for comps with no photo rating."""
    from comping.condition_fallback import rate_condition
    details = _details(capture)
    assessor = {str(k): v for k, v in (assessor or {}).items()}
    out = {}
    for c in comps:
        pid = str((c.get("source_ids") or {}).get("propstream_id"))
        det = details.get(pid) or {}
        rec = assessor.get(pid) if (assessor.get(pid) or {}).get("found") else None
        r = rate_condition(det.get("details"), listing_date=to_date(det.get("mlsListingDate")),
                           sale_date=c.get("closing_date"),
                           year_built=(c.get("characteristics") or {}).get("year_built"),
                           assessor=rec)
        if r["condition"]:
            out[c["comp_id"]] = r
    return out


def sale_matches(capture: dict, subject_property_id: Optional[str] = None) -> list[dict]:
    """[{comp_id, property_id, sale_date}] for every candidate comp in a capture."""
    capture = strip_pii(capture)
    details = _details(capture)
    subj = None
    if subject_property_id is not None and str(subject_property_id) in details:
        subj = subject_from_detail(details[str(subject_property_id)])
    out = []
    for c in _candidates(capture, str(subject_property_id), subj):
        out.append({"comp_id": c.comp_id, "property_id": c.source_ids["propstream_id"],
                    "sale_date": c.closing_date})
    return out


MUNICIPALITY = True      # round 5: the town from the parcel record, not the postal city
# Settled after round 5: the parcel's town chooses the assessor source only.
# Comps and area sales group by the postal city as before round 5 (the parcel
# town split West Allis from Milwaukee and Town from City of Delavan, cost two
# fresh houses 6 and 11 points, and helped none).
COMP_TOWN_FROM_PARCEL = False


def comp_town(detail: Optional[dict], row: Optional[dict] = None) -> Optional[str]:
    """The town used to group comps and area sales: the postal city, unless
    COMP_TOWN_FROM_PARCEL is on (then the parcel record's municipality)."""
    if COMP_TOWN_FROM_PARCEL:
        return municipality(detail, row)
    detail, row = detail or {}, row or {}
    a = detail.get("address") if isinstance(detail.get("address"), dict) else {}
    ra = row.get("address") if isinstance(row.get("address"), dict) else {}
    return _first(a.get("cityName"), ra.get("cityName"), row.get("cityName"))


def municipality(detail: Optional[dict], row: Optional[dict] = None) -> Optional[str]:
    """The municipality from the parcel record (PropStream's jurisdiction:
    "WEST ALLIS", "CITY OF MADISON", "TOWN OF DELAVAN"), else the postal city.
    A Milwaukee mailing address in West Allis is West Allis (round 5)."""
    detail, row = detail or {}, row or {}
    a = detail.get("address") if isinstance(detail.get("address"), dict) else {}
    ra = row.get("address") if isinstance(row.get("address"), dict) else {}
    postal = _first(a.get("cityName"), ra.get("cityName"), row.get("cityName"))
    j = str(detail.get("jurisdiction") or row.get("jurisdiction") or "").strip()
    if not MUNICIPALITY or not j:
        return postal
    j = re.sub(r"^(CITY|VILLAGE) OF\s+", "", j, flags=re.I).strip()
    name = " ".join(w.capitalize() if w.lower() != "of" else "of" for w in j.split())
    return name or postal


TOWN_NEAR_MI = 0.75      # nearest record-backed neighbours used for a row's town


def town_finder(details: Optional[dict]):
    """A function (detail, row) -> municipality. Search rows carry only the
    postal city; their municipality is the one most of the 3 nearest opened
    properties (within TOWN_NEAR_MI) carry on the parcel record, else the
    postal city."""
    import math
    pts = []
    for d in (details or {}).values():
        if isinstance(d, dict) and d.get("jurisdiction") and d.get("latitude") and d.get("longitude"):
            pts.append((float(d["latitude"]), float(d["longitude"]), municipality(d)))

    def find(detail: Optional[dict], row: Optional[dict] = None) -> Optional[str]:
        if not (MUNICIPALITY and COMP_TOWN_FROM_PARCEL):
            return comp_town(detail, row)
        if (detail or {}).get("jurisdiction") or not pts:
            return municipality(detail, row)
        src = row or detail or {}
        lat, lon = _num(src.get("latitude")), _num(src.get("longitude"))
        if lat is None or lon is None:
            return municipality(detail, row)
        k = math.cos(math.radians(lat))
        near = sorted((math.hypot(la - lat, (lo - lon) * k) * 69.0, m) for la, lo, m in pts)[:3]
        near = [m for dmi, m in near if dmi <= TOWN_NEAR_MI]
        if near:
            top = max(set(near), key=near.count)
            if near.count(top) * 2 > len(near):
                return top
        return municipality(detail, row)
    return find


def _same_town(a: Optional[str], b: Optional[str]) -> bool:
    """Unknown towns count as the subject's (rows without a city name)."""
    return not a or not b or a.strip().lower() == b.strip().lower()


def size_pairs(capture: dict) -> list[tuple[float, float]]:
    """(public-record living area, PropStream size) for every sale with both."""
    details = _details(capture)
    out = []
    for r in dedupe_rows(_all_rows(capture)):
        d = details.get(_pid(r, None)) or {}
        liv = _num(_first(d.get("livingSquareFeet"), r.get("livingSquareFeet")))
        sq = _num(_first(d.get("mlsSquareFeet"), d.get("squareFeet"), r.get("squareFeet")))
        if liv and sq:
            out.append((liv, sq))
    return out


def settle_size_basis(deal: dict, capture: dict, sdetail: dict, owner_ch: dict) -> None:
    """Decide from the data whether this market's MLS sizes (a PropStream size
    with no public-record living area beside it) count the finished lower
    level (comping.sizes.mls_totals_evidence), and mark every such size: total
    when they do, above-grade when they do not. The owner's size is above
    grade. Records the decision in deal["size_basis"]."""
    ps = _num(_first(sdetail.get("mlsSquareFeet"), sdetail.get("squareFeet")))
    og, of = _num(owner_ch.get("gla_sf")), _num(owner_ch.get("bsmt_finished_sf"))
    hit, why = sizes.mls_totals_evidence(size_pairs(capture), (og, of, ps))
    to = sizes.TOTAL if hit else sizes.ABOVE

    def fix(ch: dict) -> None:
        if isinstance(ch, dict) and ch.get("gla_basis") == "mls":
            ch["gla_basis"] = to

    sch = (deal.get("subject") or {}).get("characteristics") or {}
    if og:
        sch["gla_basis"] = sizes.ABOVE          # the owner's figure is above ground
        if hit and ps and ps > og * sizes.MLS_OVER:
            sch["total_finished_sf"] = ps if not of else sch.get("total_finished_sf")
    fix(sch)
    for c in (deal.get("candidates") or []) + (deal.get("reserve_candidates") or []):
        fix(c.get("characteristics"))
    for a in deal.get("area_sales") or []:
        fix(a)
    deal["size_basis"] = {"mls_sizes_are_totals": hit, "evidence": why}


def build_deal(capture: dict, *, subject_property_id, purpose: str, premise: str,
               effective_date, photo_dir: Optional[str] = None,
               extra: Optional[dict] = None, assessor: Optional[dict] = None) -> dict:
    """Capture -> deal file dict (docs/SPEC.md section 4).

    assessor: {propstream property id: assessor record} (comping.assessor).
    Facts come from the assessor first, PropStream second, listing text third;
    extra (the user) always wins. The source of every subject fact is in
    deal["subject_fact_sources"]; where the user's value differs from the
    assessor's, deal["subject_record_differences"] lists both. An assessor
    Invalid mark on a sale screens it out as not arm's length.

    candidates: every property whose detail was captured (the photo viewer was
    opened), other than the subject. area_sales: every sold row from every pull.
    extra: user keys merged in. Subject-level keys (condition, condition_confidence,
    target_condition, finish_tier, rehab_scope, post_rehab, or extra["subject"]) go
    into the subject; everything else (mao, interior_seen, time_series, actives, ...)
    goes to the top level. interior_seen defaults to False.
    """
    capture = strip_pii(capture)
    sid = str(subject_property_id)
    details = _details(capture)
    if sid not in details:
        raise ValueError(f"no detail captured for subject property {sid}")
    assessor = {str(k): v for k, v in (assessor or {}).items()}
    subject = subject_from_detail(details[sid])
    srec = assessor.get(sid)
    subject.characteristics, fact_sources = merge_facts(subject.characteristics, None,
                                                        details[sid], srec)
    att, att_src, att_ev = classify_attachment(
        None, details[sid], srec, year_built=subject.characteristics.year_built,
        lot_acres=subject.characteristics.lot_acres)
    subject.characteristics.attachment = att
    fact_sources["attachment"] = f"{att_src}{': ' + att_ev if att_ev else ''}"
    subj = subject.to_dict()
    extra = dict(strip_pii(extra or {}))
    xs = dict(extra.pop("subject", None) or {})
    xch = xs.pop("characteristics", None)
    a_src = dict(fact_sources)
    for k in (xch if isinstance(xch, dict) else {}):
        fact_sources[k] = "user (--extra)"
    for k in (set(xs) | set(extra)) & (SUBJECT_KEYS | {"post_rehab"}):
        fact_sources[k] = "user (--extra)"
    notes = xs.pop("fact_notes", None)     # e.g. {year_built: "owner-stated (believes)"}
    for k, v in (notes if isinstance(notes, dict) else {}).items():
        fact_sources[k] = f"user (--extra): {v}"
    diffs = []
    if isinstance(xch, dict) and xch.get("style") in house_style.STYLES:
        xch["style_source"] = "your entry"
    elif isinstance(xch, dict):
        xch.pop("style", None)                     # not one of the plain choices
    if isinstance(xch, dict):      # merge, so PropStream's other facts are kept
        for k, v in xch.items():
            if str(a_src.get(k) or "").startswith(ASSESSOR_SOURCE) and subj["characteristics"].get(k) != v:
                diffs.append({"fact": k, "user": v, "assessor": subj["characteristics"].get(k)})
        subj["characteristics"] = {**(subj.get("characteristics") or {}), **xch}
    xpr = xs.pop("post_rehab", None)
    if isinstance(xpr, dict):      # what changes after the scope; the rest as today
        subj["post_rehab"] = {**(subj.get("characteristics") or {}), **xpr}
    subj.update(xs)
    for k in list(extra):
        if k in SUBJECT_KEYS:
            subj[k] = extra.pop(k)
    eff = to_date(effective_date)
    cand_rej: list = []
    town = comp_town(details[sid])
    kind = subject_kind(att)
    area, area_rej = area_sales_split(
        [r for r in _all_rows(capture, tag_window=True) if _pid(r, None) != sid], details,
        assessor, kind)
    deal: dict = {
        "subject": subj, "purpose": purpose, "premise": premise,
        "effective_date": eff.isoformat(),
        "candidates": [c.to_dict() for c in _candidates(capture, sid, subject, cand_rej,
                                                         assessor)],
        "candidates_rejected": cand_rej,
        "area_sales": [a for a in area if _same_town(a.get("town"), town)],
        "area_sales_rejected": area_rej,
        "actives": [],
        "interior_seen": False,
    }
    deal["subject_fact_sources"] = fact_sources
    est = _num(details[sid].get("estimatedValue"))
    if est:
        deal["subject_estimate"] = {"value": est, "source": "PropStream estimated value"}
    other = [a for a in area if not _same_town(a.get("town"), town)]
    if other:       # a wider pull (other towns): used only for the attachment study
        deal["attachment_sales"] = other
        deal["area_sales"] = [dict(a, town=a.get("town") or town) for a in deal["area_sales"]]
    extra_c = _row_candidates(capture, sid, subject,
                              (subj.get("characteristics") or {}).get("attachment"), assessor)
    have = {c["comp_id"] for c in deal["candidates"]}
    deal["candidates"] += [c.to_dict() for c in extra_c if c.comp_id not in have]
    find_town = town_finder(details)
    for c in deal["candidates"]:            # another town: no location adjustment exists
        parts = [x.strip() for x in str(c.get("address") or "").split(",")]
        m = re.match(r"ps(\d+)-", str(c.get("comp_id") or ""))
        if m and MUNICIPALITY and COMP_TOWN_FROM_PARCEL and len(parts) >= 3:
            parts[1] = find_town(details.get(m.group(1)), {"cityName": parts[1]}) or parts[1]
        if len(parts) >= 3 and not _same_town(parts[1], town):
            c["crosses_boundary"] = True
            c.setdefault("verification_log", []).append(
                f"different town ({parts[1]}; subject in {town}): no supported location "
                "adjustment")
    have = {c["comp_id"] for c in deal["candidates"]}
    reserve = [c.to_dict() for c in reserve_candidates(
        capture, sid, subject, (subj.get("characteristics") or {}).get("attachment"),
        assessor, have, town)]
    if reserve:
        deal["reserve_candidates"] = reserve
    deal["condition_fallbacks"] = condition_fallbacks(capture, deal["candidates"] + reserve,
                                                      assessor)
    settle_size_basis(deal, capture, details[sid], xch if isinstance(xch, dict) else {})
    if diffs:
        deal["subject_record_differences"] = diffs
    if srec and srec.get("found", True):
        deal["subject_assessor"] = {k: srec.get(k) for k in (
            "source", "parcel", "inspection_date", "grade", "kitchen_condition",
            "bath_condition", "interior_condition", "basement", "gla_sf", "bsmt_finished_sf",
            "garage_type", "garage_sf", "garage_stalls_est", "year_built", "sales", "url")}
    deal.update(extra)
    if photo_dir:
        from comping.propstream.photos import attach_photos
        attach_photos(deal, photo_dir)
    return deal
