"""City of Waukesha assessor facts from the city's public Parcel Inquiry map.

The City Assessor's page (waukesha-wi.gov, "Property Record Cards") links a
public ArcGIS Experience app, "Parcel Inquiry", which needs no login. Its data
comes from the layer "Address Building Info" of Portal/ParcelInquiry/MapServer,
which the city publishes through an ArcGIS Online proxy (utility.arcgis.com);
the city's own server asks for a token, the proxy (the URL the public app
calls) does not. One paced query per property, 3 to 5 s apart, cached per tax
key or address. Only fact fields are requested; the layer's owner name and
mailing fields are never asked for, and common.scrub drops any that come back.

Field meanings (checked 2026-12-05 on residential rows):
* MAIN_LV_AREA = FIRST_FLOOR + SECOND_FLOOR + thirdFloor + HALF + ATTICArea
  + FN_BSMT_LV_L, so it includes finished basement living area. Above grade
  = MAIN_LV_AREA - FN_BSMT_LV_L (e.g. 1,316 first floor + 588 finished
  basement = 1,904).
* Finished basement = FN_BSMT_LV_L + FN_BSMT_RC_L (rec room).
* ATT_GAR_SF attached garage sq ft; DetGarage detached garage sq ft;
  BSMT_GAR_CAP basement (tuck-under) garage. Stalls are estimated at 240 sf.
* SLH_* = last sale (date, price), Sales_Valid = the assessor's Valid / not
  valid mark, SALE_TYPE (Land and Building, LAND ...).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

from comping.assessor.common import scrub
from comping.assessor.madison import ArcGISParcelSource, _q

LAYER = ("https://utility.arcgis.com/usrsvcs/servers/c01309476f98498da2cb38262bb5fbf1/"
         "rest/services/Portal/ParcelInquiry/MapServer/0/query")
SOURCE = "assessor (City of Waukesha Parcel Inquiry)"
APP = "https://experience.arcgis.com/experience/312df6b3c2854e9793df9d1e5df75cee"
STALL_SF = 240.0
FIELDS = ["TaxKey", "AddressFull", "StreetNumber", "PrefixDir", "RoadName", "RoadType",
          "City", "CONDO", "PROPCLASS", "LandUse", "YEAR_BUILT", "STYLE_DESC", "STORY_HEIGHT",
          "FIRST_FLOOR", "SECOND_FLOOR", "thirdFloor", "HALF", "ATTICArea", "MAIN_LV_AREA",
          "BASEMNT_AREA", "BASEMNT_TYPE", "FN_BSMT_LV_L", "FN_BSMT_RC_L", "TOTAL_ROOMS",
          "NUM_BEDROOMS", "FULL_BATHS", "HALF_BATHS", "ATT_GAR_SF", "DetGarage",
          "BSMT_GAR_CAP", "EXTERIOR_WALL", "AIRCONDITION", "NUM_FRPLC_WD", "SLH_PRICE",
          "SLH_SALE_DATE", "Sales_Valid", "SALE_TYPE", "TOTAL_ACRES", "AssessedTotalValue",
          "NEIGHBORHOOD", "Zoning"]


def _n(v) -> Optional[float]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v, zero_none: bool = True) -> Optional[int]:
    x = _n(v)
    if x is None or (zero_none and x == 0):
        return None
    return int(x)


def norm_taxkey(p: Optional[str]) -> Optional[str]:
    """'WAKC 1307305' / 'WAKC1307305' / '1307305' -> 'WAKC1307305'."""
    s = re.sub(r"[\s\-.]", "", str(p or "")).upper()
    if re.fullmatch(r"\d{7}(\d{3})?", s):
        s = "WAKC" + s
    return s if s.startswith("WAKC") else None


def record_from(a: dict) -> dict:
    a = scrub(a)
    total = _n(a.get("MAIN_LV_AREA"))
    fin = _n(a.get("FN_BSMT_LV_L")) or 0.0
    rec_room = _n(a.get("FN_BSMT_RC_L")) or 0.0
    floors = sum(_n(a.get(k)) or 0.0 for k in ("FIRST_FLOOR", "SECOND_FLOOR", "thirdFloor",
                                               "HALF", "ATTICArea"))
    above = (total - fin) if total else (floors or None)
    has_bldg = bool(above)
    att, det = _n(a.get("ATT_GAR_SF")) or 0.0, _n(a.get("DetGarage")) or 0.0
    tuck = _n(a.get("BSMT_GAR_CAP")) or 0.0
    gsf = att or det or tuck
    gtype = ("attached" if att or tuck else "detached" if det else
             ("none" if has_bldg else None))
    sale = []
    ms, price = a.get("SLH_SALE_DATE"), _n(a.get("SLH_PRICE"))
    if isinstance(ms, (int, float)) and ms > 0:
        d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date().isoformat()
        v = str(a.get("Sales_Valid") or "").strip().lower()
        sale.append({"date": d, "price": price or None,
                     "validity": "valid" if v == "valid" else ("invalid" if v else None),
                     "conveyance": None, "document": None,
                     "sale_type": a.get("SALE_TYPE") or None})
    style = a.get("STYLE_DESC") or ""
    acres = _n(a.get("TOTAL_ACRES"))
    return {
        "parcel": a.get("TaxKey"),
        "address": a.get("AddressFull"),
        "municipality": "City of Waukesha",
        "land_use": a.get("PROPCLASS") or None,
        "single_family": (a.get("PROPCLASS") or "").lower() == "residential"
                         and not re.search(r"duplex|apartment|unit|condo", style, re.I)
                         and not (a.get("CONDO") or "").strip().upper().startswith("Y"),
        "units": 2 if re.search(r"duplex", style, re.I) else None,
        "style": style or None,
        "stories": _n(a.get("STORY_HEIGHT")) or None,
        "year_built": _i(a.get("YEAR_BUILT")),
        "beds": _i(a.get("NUM_BEDROOMS"), zero_none=False) if has_bldg else None,
        "baths_full": _i(a.get("FULL_BATHS"), zero_none=False) if has_bldg else None,
        "baths_half": _i(a.get("HALF_BATHS"), zero_none=False) if has_bldg else None,
        "gla_sf": int(above) if above else None,
        "total_living_sf": int(total) if total else None,
        "bsmt_finished_sf": int(fin + rec_room) if has_bldg else None,
        "basement": a.get("BASEMNT_TYPE") or None,
        "basement_sf": _i(a.get("BASEMNT_AREA")),
        "garage_type": gtype,
        "garage_sf": gsf or None,
        "garage_stalls_est": max(1, int(gsf / STALL_SF + 0.5)) if gsf else (0 if gtype == "none" else None),
        "acres": round(acres, 4) if acres else None,
        "assessed_total": _n(a.get("AssessedTotalValue")),
        "neighborhood": a.get("NEIGHBORHOOD") or None,
        "sales": sale,
        "permits": [],
    }


class WaukeshaSource(ArcGISParcelSource):
    name = "waukesha"
    LAYER, FIELDS, SOURCE, LABEL = LAYER, FIELDS, SOURCE, "City of Waukesha"

    def record_from(self, attrs: dict) -> dict:
        return record_from(attrs)

    def parcel_key(self, parcel: Optional[str]) -> Optional[str]:
        return norm_taxkey(parcel)

    def parcel_where(self, key: str) -> str:
        return f"TaxKey = '{_q(key)}'"

    def address_where(self, st: dict) -> str:
        where = f"StreetNumber = '{int(st['num'])}' AND UPPER(RoadName) = '{_q(st['name'])}'"
        if st["dir"]:
            where += f" AND UPPER(PrefixDir) = '{st['dir']}'"
        return where

    def pick(self, rows: list[dict]) -> list[dict]:
        keys = {r.get("TaxKey") for r in rows}
        return rows[:1] if len(keys) == 1 else rows      # one parcel, several buildings rows

    def url_for(self, attrs: dict) -> Optional[str]:
        return APP
