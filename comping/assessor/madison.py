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


class ArcGISParcelSource:
    """One paced ArcGIS layer query per property, cached per parcel or address.
    Subclasses set name, LAYER, FIELDS, SOURCE, LABEL, record_from and the
    where clauses."""

    name = "madison"
    LAYER, FIELDS, SOURCE, LABEL = LAYER, FIELDS, SOURCE, "Madison"
    Blocked = None                     # set below (MadisonBlocked)

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print,
                 fetch: Optional[Callable[[str, dict], dict]] = None, pause=PAUSE_S):
        self.dir = Path(data_dir) / "assessor" / self.name
        self.log = log
        self.fetch = fetch or _get_json
        self.pause = pause
        self.fetched = 0
        self._last = 0.0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    # -- per-source parts
    def record_from(self, attrs: dict) -> dict:
        return record_from(attrs)

    def parcel_key(self, parcel: Optional[str]) -> Optional[str]:
        p12 = digits(parcel)
        return p12 if len(p12) == 12 else None

    def parcel_where(self, key: str) -> str:
        return f"Parcel = '{key}'"

    def address_where(self, st: dict) -> str:
        where = f"HouseNbr = {int(st['num'])} AND UPPER(StreetName) = '{_q(st['name'])}'"
        if st["dir"]:
            where += f" AND UPPER(StreetDir) = '{st['dir']}'"
        return where

    def pick(self, rows: list[dict]) -> list[dict]:
        return [r for r in rows if not (r.get("Unit") or "").strip()] or rows

    def url_for(self, attrs: dict) -> Optional[str]:
        return ("https://www.cityofmadison.com/assessor/property/propertydata.cfm?ParcelN="
                f"{attrs.get('Parcel')}")

    # -- shared
    def _wait(self):
        lo, hi = self.pause
        gap = random.uniform(lo, hi) - (time.monotonic() - self._last)
        if self._last and gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()

    def _query(self, where: str) -> list[dict]:
        self._wait()
        self.fetched += 1
        try:
            d = self.fetch(self.LAYER, {"where": where, "outFields": ",".join(self.FIELDS),
                                        "returnGeometry": "false", "f": "json"})
        except AssessorBlocked:
            raise
        except Exception as e:           # network or HTTP error: stop, no retry loop
            raise MadisonBlocked(f"{self.LABEL} parcel layer request failed: {e}") from e
        if "error" in d:
            raise MadisonBlocked(f"{self.LABEL} parcel layer error: {d['error']}")
        return [f.get("attributes") or {} for f in d.get("features") or []]

    def _path(self, key: str) -> Path:
        return self.dir / (re.sub(r"[^A-Za-z0-9]+", "-", key).strip("-").lower() + ".json")

    def _rec(self, hit: dict) -> dict:
        rec = self.record_from(hit["attributes"])
        rec.update({k: hit[k] for k in ("found", "matched_by", "source", "url", "fetched")})
        return rec

    def lookup(self, parcel: Optional[str], address: str = "") -> Optional[dict]:
        pk = self.parcel_key(parcel)
        key = pk or address or digits(parcel)
        if not key:
            return None
        path = self._path(key)
        if path.exists():
            hit = json.loads(path.read_text())
            return self._rec(hit) if hit.get("found") else None
        rows, how = [], "parcel"
        if pk:
            rows = self._query(self.parcel_where(pk))
        if not rows:
            st = parse_street(address)
            how = "address"
            if st and st["num"].isdigit():
                rows = self._query(self.address_where(st))
                if len(rows) > 1:
                    rows = self.pick(rows)
        self.dir.mkdir(parents=True, exist_ok=True)
        if len(rows) != 1:
            if len(rows) > 1:
                self.log(f"assessor: {address or parcel!r} matches {len(rows)} "
                         f"{self.LABEL} parcels; skipped")
            else:
                self.log(f"assessor: no {self.LABEL} parcel for {address or parcel!r}")
            path.write_text(json.dumps({"found": False, "query": key,
                                        "fetched": date.today().isoformat()}))
            return None
        attrs = scrub(rows[0])
        hit = {"found": True, "matched_by": how, "source": self.SOURCE, "attributes": attrs,
               "url": self.url_for(attrs), "fetched": date.today().isoformat()}
        path.write_text(json.dumps(hit, indent=1))
        return self._rec(hit)


class MadisonSource(ArcGISParcelSource):
    """City of Madison: lookup(parcel, address) -> record or None (cache first)."""
