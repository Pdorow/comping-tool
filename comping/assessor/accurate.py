"""Accurate Appraisal public property records (accurateassessor.powerappsportals.com).

Accurate is the contract assessor for about 110 Wisconsin municipalities
(Elkhorn, Delavan, Whitewater, Williams Bay, Sheboygan Falls, Glendale, Cudahy,
Monona, McFarland, Stoughton, ...). Its public portal shows the assessor's
building card: year built, stories, grade, kitchen/bath condition, beds,
full/half baths, finished basement, living area by floor, attachments (garage
by code and sq ft) and every recorded sale with a Valid/Invalid mark.

Rules (kept deliberately strict):
  * public pages only, no login; the portal's ordinary search URL;
  * 3 to 5 seconds between requests; one browser, one page;
  * every record is cached on disk (<data dir>/assessor/accurate/), so a
    parcel is fetched once;
  * any CAPTCHA, block page, HTTP error or unknown page stops the batch with
    AssessorBlocked; nothing is retried in a loop;
  * owner names and mailing addresses are never stored.

The page-reading part (parse_record) is pure and tested on saved text; the
browser part (AccurateClient) is thin.
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

BASE = "https://accurateassessor.powerappsportals.com"
SEARCH = BASE + "/RealEstateSearch/"
PAUSE_S = (3.0, 5.0)
STALL_SF = 240.0               # one garage stall ~ 12 x 20 ft
SOURCE = "assessor (Accurate Appraisal)"
CACHE_VERSION = 2              # 2: page text kept (owner block removed) so records re-parse

# Labels on the record page, in page order. A value is on the label's line
# (after the colon) or on the following non-empty lines up to the next label.
LABELS = [
    "Parcel Number", "Physical Address", "Municipality", "Legal Description",
    "Land Use", "Date of Inspection", "Neighborhood", "Property Photograph",
    "Property Sketch", "Building Description", "Year Built", "Building Type/Style",
    "Story Height", "Grade", "CDU/Overall Condition", "Interior Condition",
    "Kitchen Condition", "Bath Condition", "Exterior Wall", "Bedrooms", "Full Baths",
    "Half Baths", "Room Count", "Basement Description", "Heating", "Type of Fuel",
    "Type of System", "Square Footage / Attachments", "Finished Basement Living Area",
    "First Story", "Second Story", "Third Story", "Additional Story", "Upper Story",
    "Half Story", "Attic", "Finished Attic", "Basement Feature Rec. Room Area",
    "Total Living Area", "Attachment Description(s)", "Area", "Feature Description(s)",
    "Permit / Construction History", "Date of Permit", "Permit Number", "Permit Amount",
    "Details of Permit", "Date of Sale", "Sale Document", "Purchase Amount",
    "Sale Validity", "Conveyance Type", "Sale Type", "Land Data - Land Item",
    "Land Class", "Pricing / Unit of Measure", "Square Footage", "Depth", "Land Value",
    "Land Sub-Class", "Acreage", "Frontage", "Width", "Total Improvement Value",
    "Total Land Value", "Total Assessed Value",
    "Detached Improvement Type", "Detached Improvement Class",
    "Detached Improvement Condition", "Detached Improvement", "Height", "Square Feet",
]
_LABEL_RE = re.compile(r"^(%s)\s*:?\s*(.*)$" % "|".join(re.escape(x) for x in
                                                        sorted(LABELS, key=len, reverse=True)))
_BLOCK = re.compile(r"captcha|unusual traffic|access denied|are you a robot|"
                    r"verify you are (a )?human|request blocked|forbidden", re.I)
_ORDINAL = {"1st": "FIRST", "2nd": "SECOND", "3rd": "THIRD", "4th": "FOURTH",
            "5th": "FIFTH", "6th": "SIXTH", "7th": "SEVENTH", "8th": "EIGHTH",
            "9th": "NINTH", "10th": "TENTH"}


# Dropdown entries that are not residential municipalities.
NOT_RESIDENTIAL = {"demonstration", "test city", "test town", "test village",
                   "waukesha comm", "eau clarie - comm only"}
SNAPSHOT = Path(__file__).with_name("accurate_municipalities.json")


def municipality_names(data_dir: Optional[Path] = None) -> list[str]:
    """The portal's municipality names: the copy saved the last time the
    portal's search page was read (<data>/assessor/accurate/municipalities.json),
    else the snapshot shipped with the code (read from the portal 2026-12-05).
    Test and commercial-only entries are left out."""
    p = Path(data_dir) / "assessor" / "accurate" / "municipalities.json" if data_dir else None
    src = p if (p is not None and p.exists()) else SNAPSHOT
    names = json.loads(src.read_text()).get("names") or []
    return [n for n in names if n.strip().lower() not in NOT_RESIDENTIAL]


class AssessorBlocked(RuntimeError):
    """The portal showed a CAPTCHA, a block page, an error or a page we do not know."""


# ------------------------------------------------------------- pure helpers

def norm_parcel(p: Optional[str]) -> str:
    """'YRE2  00002A' -> 'YRE200002A' (comparison key)."""
    return re.sub(r"[\s\-.]", "", str(p or "")).upper()


def query_parcel(p: str) -> str:
    """PropStream APN -> the portal's spelling ('YRE2  00002A' -> 'YRE2 00002A')."""
    return re.sub(r"\s+", " ", str(p).strip()).upper()


def street_query(address: str) -> str:
    """'418 E 3rd Ave' -> '418 E THIRD' (house number, direction, street name)."""
    toks = re.sub(r"#.*$", "", address or "").upper().split()
    out = []
    for t in toks[:3]:
        out.append(_ORDINAL.get(t.lower(), t))
    if len(out) == 3 and out[1] not in {"N", "S", "E", "W", "NE", "NW", "SE", "SW"}:
        out = out[:2]
    return " ".join(out)


def _num(s: Optional[str]) -> Optional[float]:
    if s is None:
        return None
    m = re.search(r"-?[\d,]*\.?\d+", str(s))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _int(s: Optional[str]) -> Optional[int]:
    v = _num(s)
    return int(v) if v is not None else None


def _date(s: Optional[str]) -> Optional[str]:
    try:
        return datetime.strptime(str(s).strip(), "%m/%d/%Y").date().isoformat()
    except (TypeError, ValueError):
        return None


def _blocks(lines: list[str]) -> list[tuple[str, list[str]]]:
    """[(label, [values...])] in page order; repeated labels kept."""
    out: list[tuple[str, list[str]]] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        m = _LABEL_RE.match(line)
        if m and (line.startswith(m.group(1) + ":") or line == m.group(1)
                  or m.group(1).endswith(")")):
            out.append((m.group(1), [m.group(2).strip()] if m.group(2).strip() else []))
        elif out:
            out[-1][1].append(line)
    return out


def scrub_text(text: str) -> str:
    """Page text without the owner block: the owner name and mailing address
    sit between the Municipality value and 'Legal Description'. Any line
    mentioning an owner is dropped too."""
    out, state = [], "keep"          # keep -> muni (await value) -> skip -> keep
    for raw in text.splitlines():
        s = raw.strip()
        if state == "muni":
            if s:
                out.append(raw)
                state = "skip"
            continue
        if state == "skip":
            if not s.startswith("Legal Description"):
                continue
            state = "keep"
        if s.startswith("Municipality"):
            out.append(raw)
            state = "skip" if s.split(":", 1)[-1].strip() else "muni"
            continue
        if re.search(r"owner", s, re.I):
            continue
        out.append(raw)
    return "\n".join(out)


def garage_from_attachments(atts: list[dict]) -> tuple[Optional[str], Optional[float]]:
    """(garage type, total garage sq ft) from assessor attachment codes, e.g.
    '13-AFG' (attached frame garage) 484 sf. A?G = attached, D?G = detached,
    B?G / 'BUILT' = built-in. Carports are not garages."""
    gtype, sf = None, 0.0
    for a in atts:
        code = str(a.get("code") or "").upper()
        tail = code.split("-", 1)[-1].strip()
        is_gar = bool(re.fullmatch(r"[ADB][A-Z]?G", tail)) or "GARAGE" in tail
        if not is_gar or "CARPORT" in tail:
            continue
        t = ("attached" if tail.startswith("A") or "ATTACHED" in tail else
             "detached" if tail.startswith("D") or "DETACHED" in tail else "built_in")
        gtype = gtype or t
        sf += a.get("sf") or 0.0
    return gtype, (sf or None)


def stalls_from_sf(sf: Optional[float]) -> Optional[int]:
    """Estimated stalls from garage sq ft (240 sf a stall): 484 -> 2, 720 -> 3."""
    if not sf:
        return None
    return max(1, int(sf / STALL_SF + 0.5))


def parse_record(text: str) -> dict:
    """Assessor record page text -> facts. Missing fields are None. Only the
    first building is read; `buildings` says how many the card lists."""
    blocks = _blocks(text.splitlines())

    def first(label, default=None):
        for k, v in blocks:
            if k == label:
                return v[0] if v else default
        return default

    def all_vals(label):
        for k, v in blocks:
            if k == label:
                return v
        return []

    nbld = sum(1 for k, _ in blocks if k == "Building Description") or (1 if first("Year Built") else 0)
    # attachments: codes in 'Attachment Description(s)', areas in the next 'Area'
    codes, areas = [], []
    for i, (k, v) in enumerate(blocks):
        if k == "Attachment Description(s)":
            codes = v
            if i + 1 < len(blocks) and blocks[i + 1][0] == "Area":
                areas = blocks[i + 1][1]
            break
    atts = [{"code": c, "sf": _num(areas[j]) if j < len(areas) else None}
            for j, c in enumerate(codes)]
    gtype, gsf = garage_from_attachments(atts)
    # detached improvements (outbuildings): 'Detached Improvement Type' then 'Square Feet'
    detached = []
    for i, (k, v) in enumerate(blocks):
        if k == "Detached Improvement Type" and v:
            sf = None
            for k2, v2 in blocks[i + 1:]:
                if k2 == "Detached Improvement Type":
                    break
                if k2 == "Square Feet":
                    sf = _num(v2[0]) if v2 else None
                    break
            detached.append({"type": v[0], "sf": sf})
    dsf = sum(d["sf"] or 0 for d in detached if "garage" in d["type"].lower())
    if dsf:
        gtype = gtype or "detached"
        gsf = (gsf or 0) + dsf

    dates = all_vals("Date of Sale")
    docs = all_vals("Sale Document")
    prices = all_vals("Purchase Amount")
    valid = all_vals("Sale Validity")
    conv = all_vals("Conveyance Type")
    stype = all_vals("Sale Type")
    sales = []
    for j, d in enumerate(dates):
        iso = _date(d)
        if not iso:
            continue
        v = valid[j] if j < len(valid) else None
        sales.append({"date": iso,
                      "document": docs[j] if j < len(docs) else None,
                      "price": _num(prices[j]) if j < len(prices) else None,
                      "validity": v.lower() if v else None,
                      "conveyance": conv[j] if j < len(conv) else None,
                      "sale_type": stype[j] if j < len(stype) else None})

    pdates, pdet = all_vals("Date of Permit"), all_vals("Details of Permit")
    permits = [{"date": _date(d), "details": pdet[j] if j < len(pdet) else None}
               for j, d in enumerate(pdates) if _date(d)]

    yb = first("Year Built")
    yb_m = re.search(r"(\d{4})\s*$", yb or "")
    total = _num(first("Total Living Area"))
    fin_b = _num(first("Finished Basement Living Area"))
    rec_room = _num(first("Basement Feature Rec. Room Area"))
    # 'Total Living Area' = above grade + finished basement living area (the card
    # lists only the first story; upper floors are in the total). Rec-room area is
    # basement finish outside the total. Checked on Elkhorn cards: 1-story 1,116 +
    # finished basement 1,116 -> total 2,232; rec room 850 -> total 1,556.
    above = (total - (fin_b or 0)) if total else (_num(first("First Story")) or 0)
    muni = first("Municipality")
    nb = re.search(r"Neighborhood:[ \t\xa0]*([^\n]+)", text)
    return {
        "neighborhood": (nb.group(1).strip() or None) if nb else None,
        "parcel": first("Parcel Number"),
        "address": first("Physical Address"),
        "municipality": muni,
        "land_use": first("Land Use"),
        "inspection_date": _date(first("Date of Inspection")),
        "buildings": nbld,
        "year_built": int(yb_m.group(1)) if yb_m else None,
        "style": first("Building Type/Style"),
        "stories": _num(first("Story Height")),
        "grade": first("Grade"),
        "overall_condition": first("CDU/Overall Condition"),
        "interior_condition": first("Interior Condition"),
        "kitchen_condition": first("Kitchen Condition"),
        "bath_condition": first("Bath Condition"),
        "exterior_wall": first("Exterior Wall"),
        "beds": _int(first("Bedrooms")),
        "baths_full": _int(first("Full Baths")),
        "baths_half": _int(first("Half Baths")),
        "rooms": _int(first("Room Count")),
        "basement": first("Basement Description"),
        "bsmt_finished_sf": (fin_b or 0) + (rec_room or 0) if (fin_b is not None or rec_room is not None) else None,
        "gla_sf": above or total,          # above-grade living area
        "total_living_sf": total,
        "attachments": atts,
        "detached": detached,
        "garage_type": gtype,
        "garage_sf": gsf,
        "garage_stalls_est": stalls_from_sf(gsf),
        "acres": _num(first("Acreage")),
        "assessed_total": _num(first("Total Assessed Value")),
        "sales": sales,
        "permits": permits,
    }


def classify_page(status: Optional[int], text: str) -> str:
    """'ok' | 'blocked' | 'unknown' for a portal page."""
    if status is not None and status >= 400:
        return "blocked"
    if _BLOCK.search(text or ""):
        return "blocked"
    if "Property Search" in (text or "") or "Property Information" in (text or ""):
        return "ok"
    return "unknown"


def sale_for(record: Optional[dict], sale_date, days: int = 45,
             price: Optional[float] = None) -> Optional[dict]:
    """The assessor sale that is this sale: within `days` of `sale_date`; one
    whose price is within 2% of `price` wins; $0 instruments (terminations of
    a decedent's interest, corrections ...) are not sales and are used only
    when nothing else is in the window; then the closest date."""
    if not record or not sale_date:
        return None
    d0 = sale_date if isinstance(sale_date, date) else date.fromisoformat(str(sale_date)[:10])
    near = [(abs((date.fromisoformat(s["date"]) - d0).days), s)
            for s in record.get("sales") or []]
    near = [(g, s) for g, s in near if g <= days]
    if not near:
        return None
    if price:
        same = [(g, s) for g, s in near if s.get("price") and abs(s["price"] - price) <= 0.02 * price]
        if same:
            return min(same, key=lambda t: t[0])[1]
    priced = [(g, s) for g, s in near if s.get("price")]
    return min(priced or near, key=lambda t: t[0])[1]


# ------------------------------------------------------------------ cache

def cache_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "assessor" / "accurate"


def _cache_path(data_dir: Path, municipality: str, parcel: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", municipality.lower()).strip("-")
    key = re.sub(r"[^A-Za-z0-9]", "_", norm_parcel(parcel))   # Whitewater keys start with '/'
    return cache_dir(data_dir) / slug / f"{key}.json"


def kind_of(municipality_value: Optional[str]) -> Optional[str]:
    """'Delavan, Town of' -> 'Town'; 'Elkhorn, City of' -> 'City'."""
    m = re.search(r"\b(Town|City|Village)\b", municipality_value or "", re.I)
    return m.group(1).title() if m else None


def _muni_file(data_dir: Path) -> Path:
    return cache_dir(data_dir) / "municipalities.json"


def saved_kinds(data_dir: Optional[Path] = None) -> dict:
    """{portal name: Town|City|Village} learned from records (data copy over snapshot)."""
    kinds = dict(json.loads(SNAPSHOT.read_text()).get("kinds") or {})
    p = _muni_file(data_dir) if data_dir else None
    if p is not None and p.exists():
        kinds.update(json.loads(p.read_text()).get("kinds") or {})
    return kinds


KIND_QUERIES = ("MAIN", "LAKE", "COUNTY", "PARK", "MILL")


def cached(data_dir: Path, municipality: str, parcel: str) -> Optional[dict]:
    p = _cache_path(data_dir, municipality, parcel)
    return json.loads(p.read_text()) if p.exists() else None


def _store(data_dir: Path, municipality: str, parcel: str, rec: dict) -> None:
    p = _cache_path(data_dir, municipality, parcel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, indent=1))


# ------------------------------------------------------------------ browser

class AccurateClient:
    """One headless browser page; paced; stops on anything unexpected."""

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print,
                 pause: tuple = PAUSE_S, headless: bool = True):
        self.data_dir = Path(data_dir)
        self.log = log
        self.pause = pause
        self.headless = headless
        self._pw = self._browser = self.page = None
        self._cities: dict[str, str] = {}
        self._last = 0.0
        self.fetched = 0

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        self.page = self._browser.new_page()
        return self

    def __exit__(self, *exc):
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    def _wait(self):
        gap = random.uniform(*self.pause) - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)

    def _goto(self, url: str) -> str:
        self._wait()
        resp = self.page.goto(url, wait_until="networkidle", timeout=45000)
        self._last = time.monotonic()
        text = self.page.inner_text("body")
        kind = classify_page(resp.status if resp else None, text)
        if kind != "ok":
            raise AssessorBlocked(f"Accurate portal returned a {kind} page at {url} "
                                  f"(HTTP {resp.status if resp else '?'}); stopped")
        return text

    def city_id(self, municipality: str) -> str:
        if not self._cities:
            self._goto(SEARCH)
            opts = self.page.locator("#city option").all()
            self._cities = {o.inner_text().strip().lower(): o.get_attribute("value") for o in opts}
            names = [o.inner_text().strip() for o in opts if (o.get_attribute("value") or "").strip()]
            if names:                    # keep the portal's own list for source_for
                p = _muni_file(self.data_dir)
                old = json.loads(p.read_text()) if p.exists() else {}
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({**old, "fetched": date.today().isoformat(),
                                         "source": SEARCH, "names": names}, indent=1))
        cid = self._cities.get(municipality.strip().lower())
        if not cid:
            raise ValueError(f"{municipality!r} is not on the Accurate portal")
        return cid

    def municipality_kind(self, municipality: str) -> Optional[str]:
        """Town, City or Village, read from the Municipality line of one record
        in that portal municipality (the dropdown says only 'Delavan'). Cached
        in municipalities.json; a few page loads the first time."""
        kinds = saved_kinds(self.data_dir)
        if municipality in kinds:
            return kinds[municipality]
        kind = None
        for q in KIND_QUERIES:
            rows = self._search(municipality, q)
            if rows:
                text = scrub_text(self._goto(BASE + rows[0]["href"]))
                kind = kind_of(parse_record(text).get("municipality"))
                break
        p = _muni_file(self.data_dir)
        d = json.loads(p.read_text()) if p.exists() else {}
        d.setdefault("kinds", {})[municipality] = kind
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=1))
        return kind

    def _search(self, municipality: str, query: str) -> list[dict]:
        url = f"{SEARCH}?city={self.city_id(municipality)}&query={urllib.parse.quote(query)}"
        self._goto(url)
        rows = []
        for tr in self.page.locator("tr").filter(has=self.page.locator("a[href*='RealEstate?id=']")).all():
            a = tr.locator("a[href*='RealEstate?id=']").first
            cells = [c.strip() for c in tr.inner_text().split("\t")]
            rows.append({"parcel": a.get_attribute("title") or cells[0],
                         "address": cells[1] if len(cells) > 1 else "",
                         "href": a.get_attribute("href")})
        return rows

    def lookup(self, municipality: str, parcel: Optional[str], address: str = "",
               parcel_only: bool = False) -> Optional[dict]:
        """The parsed record for a parcel (cache first). Search by parcel, then
        by house number and street (not when parcel_only and a parcel is
        given: used for towns, whose parcels share a city's postal name).
        None when the portal has no match."""
        key = parcel or address
        hit = cached(self.data_dir, municipality, key)
        if hit is not None and (not hit.get("found", True) or "text" in hit):
            if hit.get("found", True):           # re-parse saved text with today's parser
                rec = parse_record(hit["text"])
                hit.update(rec)
            return hit if hit.get("found", True) else None
        rows = self._search(municipality, query_parcel(parcel)) if parcel else []
        row = next((r for r in rows if norm_parcel(r["parcel"]) == norm_parcel(parcel)), None)
        how = "parcel"
        if row is None and address and not (parcel_only and parcel):
            q = street_query(address)
            rows = self._search(municipality, q)
            row = next((r for r in rows if r["address"].upper().startswith(q.split()[0] + " ")
                        and all(t in r["address"].upper() for t in q.split()[1:])), None)
            how = "address"
        if row is None:
            _store(self.data_dir, municipality, key, {"found": False, "query": key,
                                                      "fetched": date.today().isoformat()})
            self.log(f"assessor: no Accurate record for {key} in {municipality}")
            return None
        text = scrub_text(self._goto(BASE + row["href"]))
        rec = parse_record(text)
        rec.update({"found": True, "matched_by": how, "source": SOURCE, "text": text,
                    "version": CACHE_VERSION,
                    "url": BASE + row["href"], "fetched": date.today().isoformat()})
        _store(self.data_dir, municipality, key, rec)
        self.fetched += 1
        return rec
