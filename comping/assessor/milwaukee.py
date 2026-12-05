"""City of Milwaukee assessor facts from the city's open data (data.milwaukee.gov).

Two public files, downloaded once and cached under <data>/assessor/milwaukee/:

* MPROP, the Master Property File (one row per tax key, ~160k rows, ~90 MB):
  finished area, beds, baths, powder rooms, year built, stories, style,
  units, basement, garage type, lot, land use, last conveyance.
* Property Sales Data, one CSV per year of the sales the City Assessor
  judged valid arm's-length sales (date, price, finished sq ft ...).

Both are published by the City of Milwaukee under Creative Commons
Attribution (CC-BY): "Contains data from the City of Milwaukee Open Data
Portal" (docs/sources.md). No login, no scraping: CKAN's package_show says
where the files are, then the files are fetched, 3 seconds apart.

Owner names: MPROP carries owner name and mailing columns. They are dropped
while the download is converted to a slim CSV, and the raw file is deleted,
so no owner name is ever kept on disk. The sales files carry none.

Field caveats (checked 2026-12-05 on the 2026 roll):
* BLDG_AREA ("total useable floor area") equals the sales file's FinishedSqft
  for 91% of 2026 single-family sales. Neither file has a finished-basement
  field, so it is treated as above-grade living area and bsmt_finished_sf is
  unknown (None), not 0.
* PARKING_TYPE is filled on ~10% of single-family rows (A = attached,
  D = detached); blank means unknown. PARKING_SPACES is no longer kept by
  the city (blank or 999), so garage stalls are unknown.
* BATHS = full baths; POWDER_ROOMS = half baths.
* The sales files list only sales the assessor calls valid; a sale missing
  from them is not marked invalid (files lag a few weeks).
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from comping.assessor.common import digits, parse_street, street_key, street_type

CKAN = "https://data.milwaukee.gov/api/3/action/package_show?id="
MPROP_PKG = "mprop"
SALES_PKG = "property-sales-data"
SOURCE = "assessor (City of Milwaukee MPROP + sales data)"
ATTRIBUTION = ("Contains data from the City of Milwaukee Open Data Portal "
               "(data.milwaukee.gov), Creative Commons Attribution (CC-BY).")
PAUSE_S = 3.0
REFRESH_DAYS = 30              # MPROP and the current year's sales are re-fetched after this
SALES_YEARS = 3                # this year's sales file and the 3 before it
UA = "comping-tool/1.0 (residential comp research)"

MPROP_KEEP = ["TAXKEY", "HOUSE_NR_LO", "HOUSE_NR_HI", "HOUSE_NR_SFX", "SDIR", "STREET",
              "STTYPE", "YR_ASSMT", "C_A_CLASS", "C_A_TOTAL", "CONVEY_DATE", "CONVEY_TYPE",
              "CONVEY_FEE", "NEIGHBORHOOD", "BLDG_TYPE", "NR_STORIES", "BASEMENT", "ATTIC",
              "NR_UNITS", "BLDG_AREA", "YR_BUILT", "FIREPLACE", "AIR_CONDITIONING",
              "BEDROOMS", "BATHS", "POWDER_ROOMS", "PARKING_SPACES", "PARKING_TYPE",
              "LOT_AREA", "ZONING", "LAND_USE", "GEO_ZIP_CODE"]

STYLES = {"01": "Ranch", "02": "Bi-level", "03": "Split-level", "04": "Cape Cod",
          "05": "Colonial", "06": "Tudor", "07": "Townhouse", "08": "Residence old style",
          "09": "Mansion", "10": "Cottage", "11": "Duplex old style", "12": "Duplex new style",
          "13": "Duplex cottage", "15": "Triplex", "16": "Apartment 4-6 units",
          "17": "Townhouse apartment", "18": "Milwaukee bungalow", "19": "Apartment 7-9 units",
          "22": "Bungalow old style"}
LAND_USES = {"8810": "single family", "8811": "condominium", "8820": "two family",
             "8830": "multi-family", "8880": "vacant lot", "8899": "mixed residential/commercial"}
GARAGE = {"A": "attached", "D": "detached", "AD": "attached"}   # AD: both; attached counts


def _f(v) -> Optional[float]:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x


def _i(v, zero_none: bool = False) -> Optional[int]:
    x = _f(v)
    if x is None or (zero_none and x == 0):
        return None
    return int(x)


def _iso(v) -> Optional[str]:
    s = str(v or "").strip()
    if not s:
        return None
    for fmt, part in (("%Y-%m-%d", s[:10]), ("%m/%d/%Y", s.split()[0])):
        try:
            return datetime.strptime(part, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def norm_taxkey(p: Optional[str]) -> str:
    """Milwaukee tax keys are 10 digits (an 11th is a check digit)."""
    d = digits(p)
    if len(d) == 11:
        d = d[:10]
    return d.zfill(10) if d and len(d) <= 10 else d


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _get(url: str) -> bytes:
    """GET, following redirects by hand: the portal sends file downloads to a
    pre-signed S3 URL written with ':443', and the signature fails unless the
    default port is dropped from the host."""
    opener = urllib.request.build_opener(_NoRedirect)
    for _ in range(5):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with opener.open(req, timeout=600) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            if not loc:
                raise
            url = urllib.parse.urljoin(url, loc).replace(".amazonaws.com:443/", ".amazonaws.com/")
    raise RuntimeError(f"too many redirects for {url}")


def slim_mprop(raw: bytes) -> str:
    """The MPROP CSV with only MPROP_KEEP columns (owner columns dropped)."""
    text = raw.decode("utf-8-sig", errors="replace")
    rd = csv.DictReader(io.StringIO(text, newline=""))
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=MPROP_KEEP, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for row in rd:
        w.writerow({k: (row.get(k) or "").strip() for k in MPROP_KEEP})
    return out.getvalue()


def record_from(m: dict, sales: list[dict]) -> dict:
    """An assessor record (the shape comping.propstream.mapper.merge_facts reads)
    from one slim MPROP row and its sales-file rows."""
    lu = (m.get("LAND_USE") or "").strip()
    gtype = GARAGE.get((m.get("PARKING_TYPE") or "").strip().upper())
    area = _i(m.get("BLDG_AREA"), zero_none=True)
    lot = _f(m.get("LOT_AREA"))
    out_sales = []
    for s in sales:
        d = _iso(s.get("Sale_date"))
        if d:
            out_sales.append({"date": d, "price": _f(s.get("Sale_price")), "validity": "valid",
                              "conveyance": None, "document": None,
                              "sale_type": "City Assessor valid arm's-length sales list",
                              "finished_sf": _i(s.get("FinishedSqft"), zero_none=True)})
    # MPROP's last conveyance; its price is implied by the 0.3% transfer fee
    cd, fee = _iso(m.get("CONVEY_DATE")), _f(m.get("CONVEY_FEE"))
    if cd and not any(abs((date.fromisoformat(cd) - date.fromisoformat(s["date"])).days) <= 45
                      for s in out_sales):
        out_sales.append({"date": cd, "price": round(fee / 0.003, -2) if fee else None,
                          "validity": None, "conveyance": (m.get("CONVEY_TYPE") or None),
                          "document": None, "sale_type": "last conveyance (MPROP)",
                          "price_from": "transfer fee" if fee else None})
    out_sales.sort(key=lambda s: s["date"], reverse=True)
    lo, hi = (m.get("HOUSE_NR_LO") or "").strip(), (m.get("HOUSE_NR_HI") or "").strip()
    addr = " ".join(x for x in (lo if lo == hi or not hi else f"{lo}-{hi}",
                                m.get("SDIR"), m.get("STREET"), m.get("STTYPE")) if x)
    bsmt = (m.get("BASEMENT") or "").strip().upper()
    return {
        "parcel": norm_taxkey(m.get("TAXKEY")),
        "address": addr,
        "municipality": "City of Milwaukee",
        "assessment_year": _i(m.get("YR_ASSMT")),
        "land_use": f"{lu} {LAND_USES.get(lu, '')}".strip(),
        "single_family": lu == "8810",
        "units": _i(m.get("NR_UNITS"), zero_none=True),
        "style": STYLES.get((m.get("BLDG_TYPE") or "")[:2]),
        "stories": _f(m.get("NR_STORIES")) or None,
        "year_built": _i(m.get("YR_BUILT"), zero_none=True),
        "beds": _i(m.get("BEDROOMS")) if area else None,
        "baths_full": _i(m.get("BATHS")) if area else None,
        "baths_half": _i(m.get("POWDER_ROOMS")) if area else None,
        "gla_sf": area,
        "total_living_sf": area,
        "bsmt_finished_sf": None,       # not in MPROP (see module notes)
        "basement": {"Y": "yes", "F": "full", "P": "partial", "C": "crawl space",
                     "N": "none"}.get(bsmt),
        "attic": (m.get("ATTIC") or None),
        "fireplace": (m.get("FIREPLACE") or "").strip() == "1",
        "central_air": (m.get("AIR_CONDITIONING") or "").strip().startswith("1"),
        "parking_type": (m.get("PARKING_TYPE") or None),
        "garage_type": gtype,           # blank PARKING_TYPE: unknown, not "none"
        "garage_sf": None,
        "garage_stalls_est": None,      # PARKING_SPACES is no longer kept by the city
        "acres": round(lot / 43560.0, 4) if lot else None,
        "lot_sf": lot,
        "zoning": m.get("ZONING") or None,
        "neighborhood": m.get("NEIGHBORHOOD") or None,
        "assessed_total": _f(m.get("C_A_TOTAL")),
        "sales": out_sales,
        "permits": [],
    }


class MilwaukeeSource:
    """lookup(parcel, address) -> record or None, from the cached city files."""

    name = "milwaukee"

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print,
                 fetch: Optional[Callable[[str], bytes]] = None,
                 refresh_days: int = REFRESH_DAYS, today: Optional[date] = None):
        self.dir = Path(data_dir) / "assessor" / "milwaukee"
        self.log = log
        self.fetch = fetch or _get
        self.refresh_days = refresh_days
        self.today = today or date.today()
        self.fetched = 0
        self._last = 0.0
        self._by_key: Optional[dict] = None
        self._by_addr: dict = {}
        self._sales: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    # ---------------------------------------------------------- files
    def _pause(self):
        wait = PAUSE_S - (time.monotonic() - self._last)
        if self._last and wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _download(self, url: str) -> bytes:
        from comping.assessor.accurate import AssessorBlocked
        self._pause()
        self.fetched += 1
        try:
            return self.fetch(url)
        except Exception as e:      # network error, HTTP error page: stop, do not retry
            raise AssessorBlocked(f"Milwaukee open data download failed ({url}): {e}") from e

    def _meta(self) -> dict:
        p = self.dir / "meta.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def _stale(self, when: Optional[str]) -> bool:
        return not when or (self.today - date.fromisoformat(when)) > timedelta(days=self.refresh_days)

    def _resources(self, pkg: str) -> list[dict]:
        d = json.loads(self._download(CKAN + pkg))
        return [r for r in d["result"]["resources"] if (r.get("format") or "").upper() == "CSV"]

    def ensure_files(self) -> dict:
        """Download what is missing or stale; return meta."""
        self.dir.mkdir(parents=True, exist_ok=True)
        meta = self._meta()
        mp = self.dir / "mprop_slim.csv"
        if not mp.exists() or self._stale(meta.get("mprop_fetched")):
            res = self._resources(MPROP_PKG)
            r = next(x for x in res if "mprop" in (x.get("url") or "").lower())
            self.log("assessor: downloading Milwaukee MPROP (~90 MB, owner columns dropped)")
            mp.write_text(slim_mprop(self._download(r["url"])), encoding="utf-8")
            meta.update({"mprop_fetched": self.today.isoformat(), "mprop_url": r["url"]})
        years = {str(self.today.year - k) for k in range(SALES_YEARS + 1)}
        sales_meta = meta.setdefault("sales", {})
        need = [y for y in sorted(years)
                if not (self.dir / f"sales_{y}.csv").exists()
                or (y == str(self.today.year) and self._stale(sales_meta.get(y)))]
        if need:
            res = {(x.get("name") or "").strip(): x for x in self._resources(SALES_PKG)}
            for y in need:
                if y not in res:
                    self.log(f"assessor: no Milwaukee sales file for {y} yet")
                    continue
                self.log(f"assessor: downloading Milwaukee {y} sales")
                (self.dir / f"sales_{y}.csv").write_bytes(self._download(res[y]["url"]))
                sales_meta[y] = self.today.isoformat()
        meta["attribution"] = ATTRIBUTION
        (self.dir / "meta.json").write_text(json.dumps(meta, indent=1))
        return meta

    def _load(self):
        if self._by_key is not None:
            return
        self.ensure_files()
        self._by_key = {}
        with open(self.dir / "mprop_slim.csv", newline="", encoding="utf-8") as f:
            for m in csv.DictReader(f):
                k = norm_taxkey(m.get("TAXKEY"))
                if k in self._by_key:
                    continue
                self._by_key[k] = m
                lo, hi = _i(m.get("HOUSE_NR_LO")), _i(m.get("HOUSE_NR_HI"))
                if lo is None:
                    continue
                for n in {lo, hi or lo}:
                    self._by_addr.setdefault(street_key(n, m.get("SDIR"), m.get("STREET")),
                                             []).append(k)
        for p in sorted(self.dir.glob("sales_*.csv")):
            with open(p, newline="", encoding="utf-8-sig") as f:
                for s in csv.DictReader(f):
                    self._sales.setdefault(norm_taxkey(s.get("taxkey")), []).append(s)

    def lookup(self, parcel: Optional[str], address: str = "") -> Optional[dict]:
        self._load()
        k = norm_taxkey(parcel) if parcel else ""
        how = "taxkey"
        if k not in self._by_key:
            k, how = "", "address"
            st = parse_street(address)
            if st:
                keys = self._by_addr.get(street_key(st["num"], st["dir"], st["name"])) or []
                if len(keys) > 1 and st["type"]:
                    keys = [x for x in keys
                            if street_type(self._by_key[x].get("STTYPE")) == st["type"]] or keys
                if len(keys) > 1:      # a garage or land parcel at the same address
                    keys = [x for x in keys if _i(self._by_key[x].get("BLDG_AREA"), True)
                            and (self._by_key[x].get("LAND_USE") or "").startswith("88")] or keys
                if len(keys) > 1:      # the house number itself, not inside a range
                    keys = [x for x in keys
                            if str(_i(self._by_key[x].get("HOUSE_NR_LO"))) == st["num"]] or keys
                if len(keys) == 1:
                    k = keys[0]
                elif len(keys) > 1:
                    self.log(f"assessor: {address!r} matches {len(keys)} Milwaukee tax keys; skipped")
        if not k:
            return None
        rec = record_from(self._by_key[k], self._sales.get(k, []))
        rec.update({"found": True, "matched_by": how, "source": SOURCE,
                    "url": "https://data.milwaukee.gov/dataset/mprop",
                    "attribution": ATTRIBUTION})
        return rec
