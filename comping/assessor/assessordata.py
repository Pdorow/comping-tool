"""Thin fallback: building size and year built from assessordata.org.

AssessorData (Real Property Data) publishes the assessment summary of
municipalities that use its Market Drive software. Public pages, no login:
search by county + street address (a form POST that sets a session cookie),
then one detail page per property. The detail page holds building
description (stories, style), size, year built, date of last building permit,
assessed values; no beds, baths, basement or garage, and no owner names.
Its help page says sizes come from outside measurements, so they run a little
higher than inside measurements; treated as above-grade living area.

Used only for postal cities with no richer source (CITIES). 3 to 5 s between
requests, every answer (hits and misses) cached per county + address under
<data>/assessor/assessordata/. A non-200 answer or a page that is not an
AssessorData page stops the run (AssessorBlocked), no retry loop.

The site also offers a "View Full Report" PDF (the property record card);
it is not fetched.
"""
from __future__ import annotations

import html
import http.cookiejar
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
from comping.assessor.common import digits, parse_street

BASE = "https://assessordata.org"
SOURCE = "assessor (assessordata.org, size and year built only)"
PAUSE_S = (3.0, 5.0)
UA = "Mozilla/5.0 (comping-tool; residential comp research)"
# postal city -> (county on the site, municipality names accepted on result rows)
CITIES = {"sun prairie": ("Dane", ("City of Sun Prairie",)),
          "pewaukee": ("Waukesha", ("City of Pewaukee", "Village of Pewaukee")),
          "sheboygan": ("Sheboygan", ("City of Sheboygan",))}


def flatten(page: str) -> list[str]:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def parse_results(page: str) -> list[dict]:
    """[{address, municipality, tax_key, id}] from a search results page."""
    out = []
    for m in re.finditer(r"Property Address:(.*?)Assessment\?id=(\d+)", page, re.S):
        lines = flatten(m.group(1))
        tk = next((lines[i + 1] for i, x in enumerate(lines)
                   if x.startswith("Tax Key Number") and i + 1 < len(lines)), None)
        out.append({"address": lines[0] if lines else "",
                    "municipality": re.sub(r",\s*WI$", "", lines[1]) if len(lines) > 1 else "",
                    "tax_key": tk, "id": m.group(2)})
    return out


def _after(lines: list[str], label: str) -> Optional[str]:
    for i, x in enumerate(lines):
        if x.rstrip(":").lower() == label.lower() and i + 1 < len(lines):
            return lines[i + 1]
    return None


def parse_detail(page: str) -> dict:
    lines = flatten(page)
    desc = _after(lines, "Building 1 description") or ""
    size = re.sub(r"[^\d]", "", _after(lines, "Size") or "")
    yb = re.search(r"\d{4}", _after(lines, "Year built") or "")
    st = re.match(r"([\d.]+)\s*story", desc, re.I)
    permit = _after(lines, "Date of last building permit") or ""
    pm = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", permit)
    acres = _after(lines, "Acres (county records)")
    try:
        ac = float(acres) if acres else None
    except ValueError:
        ac = None
    return {
        "tax_key": _after(lines, "Tax Key Number"),
        "municipality": next((x for x in lines if re.match(r"(City|Village|Town) of ", x)), None),
        "style": desc or None,
        "stories": float(st.group(1)) if st else None,
        "gla_sf": int(size) if size else None,
        "year_built": int(yb.group(0)) if yb else None,
        "acres": ac or None,
        "assessment_year": _after(lines, "Assessment year"),
        "permits": ([{"date": f"{pm.group(3)}-{int(pm.group(1)):02d}-{int(pm.group(2)):02d}",
                      "details": "building permit (type not given)"}] if pm else []),
    }


def record_from(d: dict, row: dict) -> dict:
    return {
        "parcel": row.get("tax_key") or d.get("tax_key"),
        "address": row.get("address"),
        "municipality": row.get("municipality") or d.get("municipality"),
        "land_use": None, "single_family": None, "units": None,
        "style": d.get("style"), "stories": d.get("stories"),
        "year_built": d.get("year_built"),
        "beds": None, "baths_full": None, "baths_half": None,
        "gla_sf": d.get("gla_sf"), "total_living_sf": d.get("gla_sf"),
        "bsmt_finished_sf": None, "basement": None,
        "garage_type": None, "garage_sf": None, "garage_stalls_est": None,
        "acres": d.get("acres"), "sales": [], "permits": d.get("permits") or [],
    }


class AssessorDataSource:
    name = "assessordata"

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print,
                 fetch: Optional[Callable[[str, Optional[dict]], tuple]] = None, pause=PAUSE_S):
        self.dir = Path(data_dir) / "assessor" / "assessordata"
        self.log = log
        self.pause = pause
        self.fetched = 0
        self._last = 0.0
        if fetch is None:
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

            def fetch(url, form=None):
                data = urllib.parse.urlencode(form).encode() if form is not None else None
                req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
                with opener.open(req, timeout=60) as r:
                    return r.status, r.read().decode("utf-8", errors="replace")
        self.fetch = fetch

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def _get(self, url: str, form: Optional[dict] = None) -> str:
        lo, hi = self.pause
        gap = random.uniform(lo, hi) - (time.monotonic() - self._last)
        if self._last and gap > 0:
            time.sleep(gap)
        self.fetched += 1
        try:
            status, page = self.fetch(url, form)
        except Exception as e:
            raise AssessorBlocked(f"assessordata.org request failed ({url}): {e}") from e
        finally:
            self._last = time.monotonic()
        if status != 200 or "AssessorData" not in page or re.search(
                r"captcha|access denied|unusual traffic", page, re.I):
            raise AssessorBlocked(f"assessordata.org returned an unexpected page at {url} "
                                  f"(HTTP {status}); stopped")
        return page

    def _path(self, county: str, key: str) -> Path:
        return self.dir / (re.sub(r"[^a-z0-9]+", "-", f"{county} {key}".lower()).strip("-")
                           + ".json")

    def lookup(self, parcel: Optional[str], address: str = "",
               city: str = "") -> Optional[dict]:
        conf = CITIES.get((city or "").strip().lower())
        st = parse_street(address)
        if not conf or not st:
            return None
        county, munis = conf
        street = address.split(",")[0].strip()
        path = self._path(county, street)
        if path.exists():
            hit = json.loads(path.read_text())
            return {**record_from(hit["detail"], hit["row"]), **hit["meta"]} if hit.get("found") else None
        page = self._get(BASE + "/", {"County": county, "PropertyAddress": street,
                                      "TaxKeyNumber": "", "searchCounty": "Search"})
        rows = [r for r in parse_results(page)
                if r["municipality"] in munis and (p := parse_street(r["address"]))
                and p["num"] == st["num"] and p["name"] == st["name"]
                and (not st["dir"] or p["dir"] == st["dir"])]
        if parcel and len(rows) > 1:
            rows = [r for r in rows if digits(r["tax_key"]) == digits(parcel)] or rows
        self.dir.mkdir(parents=True, exist_ok=True)
        if len(rows) != 1:
            self.log(f"assessor: assessordata.org has {len(rows)} matches for {street!r} "
                     f"in {county} County; skipped")
            path.write_text(json.dumps({"found": False, "fetched": date.today().isoformat()}))
            return None
        url = f"{BASE}/Assessment?id={rows[0]['id']}&p=1"
        detail = parse_detail(self._get(url))
        meta = {"found": True, "matched_by": "address", "source": SOURCE, "url": url,
                "fetched": date.today().isoformat()}
        path.write_text(json.dumps({"found": True, "row": rows[0], "detail": detail,
                                    "meta": meta}, indent=1))
        return {**record_from(detail, rows[0]), **meta}
