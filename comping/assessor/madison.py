"""City of Madison assessor facts from the city's public ArcGIS parcel layer.

Layer: maps.cityofmadison.com/arcgis/rest/services/Public/Property_Lookup/
MapServer/9 (Parcels). One query per property, by parcel number (12 digits,
the Dane County parcel without dashes) and then by house number and street.
No login. Requests are 3 to 5 seconds apart and every answer (hits and
misses) is cached under <data>/assessor/madison/<parcel or address>.json,
so a property is fetched once.

Only fact fields are requested (FIELDS); the layer's owner name and mailing
fields are never asked for, and common.scrub drops any that come back.

Field caveats (checked 2026-12-05):
* TotalLivingArea = FirstFloor + SecondFloor + ThirdFloor + AboveThirdFloor +
  FinishedAttic: above-grade living area. FinishedBasement is separate and
  is not in the total (e.g. 1913 Manley St: 906 total, 906 first floor,
  386 finished basement).
* No garage and no sales history in this layer: garage comes from PropStream
  and sale validity is not checked for Madison properties.
* LotSize is in square feet.
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from comping.assessor.accurate import AssessorBlocked
from comping.assessor.common import digits, parse_street, scrub

LAYER = ("https://maps.cityofmadison.com/arcgis/rest/services/Public/Property_Lookup/"
         "MapServer/9/query")
SOURCE = "assessor (City of Madison parcel layer)"
PAUSE_S = (3.0, 5.0)
UA = "comping-tool/1.0 (residential comp research)"
FIELDS = ["Parcel", "Address", "HouseNbr", "StreetDir", "StreetName", "StreetType", "Unit",
          "PropertyClass", "PropertyUse", "HomeStyle", "DwellingUnits", "TotalDwellingUnits",
          "MoreThanOneBuild", "Stories", "YearBuilt", "Bedrooms", "FullBaths", "HalfBaths",
          "TotalLivingArea", "FirstFloor", "SecondFloor", "ThirdFloor", "AboveThirdFloor",
          "FinishedAttic", "Basement", "FinishedBasement", "ExteriorWall1", "Fireplaces",
          "CentralAir", "CurrentTotal", "LotSize", "Zoning1", "AssessmentArea", "AreaName"]


class MadisonBlocked(AssessorBlocked):
    """The layer answered with an error page or an ArcGIS error."""


def _get_json(url: str, params: dict) -> dict:
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    try:
        return json.loads(body)
    except ValueError as e:
        raise MadisonBlocked(f"Madison parcel layer did not answer with JSON: {body[:120]!r}") from e


def _n(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) else None


def _i(v, zero_none: bool = True) -> Optional[int]:
    x = _n(v)
    if x is None or (zero_none and x == 0):
        return None
    return int(x)


def record_from(a: dict) -> dict:
    """An assessor record (mapper.merge_facts shape) from one layer feature."""
    a = scrub(a)
    tla = _i(a.get("TotalLivingArea"))
    fin_b = _n(a.get("FinishedBasement"))
    lot = _n(a.get("LotSize"))
    units = _i(a.get("DwellingUnits")) or _i(a.get("TotalDwellingUnits"))
    use = a.get("PropertyUse") or ""
    has_bldg = bool(tla)
    return {
        "parcel": a.get("Parcel"),
        "address": " ".join(x for x in (a.get("Address"), a.get("Unit")) if x),
        "municipality": "City of Madison",
        "land_use": f"{a.get('PropertyClass') or ''} / {use}".strip(" /"),
        "single_family": bool(re.search(r"single family", use, re.I)),
        "units": units,
        "buildings": "more than one" if (a.get("MoreThanOneBuild") or "").upper() == "YES" else None,
        "style": a.get("HomeStyle") or None,
        "stories": _n(a.get("Stories")) or None,
        "year_built": _i(a.get("YearBuilt")),
        "beds": _i(a.get("Bedrooms"), zero_none=False) if has_bldg else None,
        "baths_full": _i(a.get("FullBaths"), zero_none=False) if has_bldg else None,
        "baths_half": _i(a.get("HalfBaths"), zero_none=False) if has_bldg else None,
        "gla_sf": tla,                                  # above grade (module notes)
        "total_living_sf": tla,
        "basement_sf": _i(a.get("Basement")),
        "bsmt_finished_sf": int(fin_b) if (fin_b is not None and has_bldg) else None,
        "basement": ("none" if has_bldg and not _i(a.get("Basement")) else
                     (f"{_i(a.get('Basement'))} sf" if _i(a.get("Basement")) else None)),
        "exterior_wall": a.get("ExteriorWall1") or None,
        "fireplace": bool(_i(a.get("Fireplaces"))),
        "central_air": (a.get("CentralAir") or "").upper().startswith("Y"),
        "garage_type": None,            # not in this layer
        "garage_sf": None,
        "garage_stalls_est": None,
        "acres": round(lot / 43560.0, 4) if lot else None,
        "lot_sf": lot,
        "zoning": a.get("Zoning1") or None,
        "neighborhood": a.get("AreaName") or None,
        "assessed_total": _n(a.get("CurrentTotal")),
        "sales": [],                    # not in this layer
        "permits": [],
    }


def _q(s: str) -> str:
    return s.replace("'", "''")


class MadisonSource:
    """lookup(parcel, address) -> record or None (cache first)."""

    name = "madison"

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print,
                 fetch: Optional[Callable[[str, dict], dict]] = None, pause=PAUSE_S):
        self.dir = Path(data_dir) / "assessor" / "madison"
        self.log = log
        self.fetch = fetch or _get_json
        self.pause = pause
        self.fetched = 0
        self._last = 0.0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def _wait(self):
        lo, hi = self.pause
        gap = random.uniform(lo, hi) - (time.monotonic() - self._last)
        if self._last and gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()

    def _query(self, where: str) -> list[dict]:
        self._wait()
        self.fetched += 1
        d = self.fetch(LAYER, {"where": where, "outFields": ",".join(FIELDS),
                               "returnGeometry": "false", "f": "json"})
        if "error" in d:
            raise MadisonBlocked(f"Madison parcel layer error: {d['error']}")
        return [f.get("attributes") or {} for f in d.get("features") or []]

    def _path(self, key: str) -> Path:
        return self.dir / (re.sub(r"[^A-Za-z0-9]+", "-", key).strip("-").lower() + ".json")

    def lookup(self, parcel: Optional[str], address: str = "") -> Optional[dict]:
        p12 = digits(parcel)
        key = p12 if len(p12) == 12 else (address or p12)
        if not key:
            return None
        path = self._path(key)
        if path.exists():
            hit = json.loads(path.read_text())
            if not hit.get("found"):
                return None
            rec = record_from(hit["attributes"])
            rec.update({k: hit[k] for k in ("found", "matched_by", "source", "url", "fetched")})
            return rec
        rows, how = [], "parcel"
        if len(p12) == 12:
            rows = self._query(f"Parcel = '{p12}'")
        if not rows:
            st = parse_street(address)
            how = "address"
            if st and st["num"]:
                where = f"HouseNbr = {int(st['num'])} AND UPPER(StreetName) = '{_q(st['name'])}'"
                if st["dir"]:
                    where += f" AND UPPER(StreetDir) = '{st['dir']}'"
                rows = self._query(where)
                if len(rows) > 1:
                    rows = [r for r in rows if not (r.get("Unit") or "").strip()] or rows
        self.dir.mkdir(parents=True, exist_ok=True)
        if len(rows) != 1:
            if len(rows) > 1:
                self.log(f"assessor: {address or parcel!r} matches {len(rows)} Madison parcels; skipped")
            else:
                self.log(f"assessor: no Madison parcel for {address or parcel!r}")
            path.write_text(json.dumps({"found": False, "query": key,
                                        "fetched": date.today().isoformat()}))
            return None
        attrs = scrub(rows[0])
        hit = {"found": True, "matched_by": how, "source": SOURCE, "attributes": attrs,
               "url": f"https://www.cityofmadison.com/assessor/property/propertydata.cfm?ParcelN={attrs.get('Parcel')}",
               "fetched": date.today().isoformat()}
        path.write_text(json.dumps(hit, indent=1))
        rec = record_from(attrs)
        rec.update({k: hit[k] for k in ("found", "matched_by", "source", "url", "fetched")})
        return rec
