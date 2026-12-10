"""Assessor records for every property in a saved PropStream capture.

Which properties: the subject, every captured candidate, and every area row
that is not plainly non-single-family (condos and commercial rows are
rejected anyway, so they are not looked up). Each lookup is cached on disk,
so re-running only fetches what is new.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date as _date
from pathlib import Path
from typing import Callable, Optional

from comping.assessor.accurate import AssessorBlocked
from comping.propstream import mapper

# PropStream postal city -> assessor source. Accurate Appraisal: a postal city
# whose name is a municipality on the portal's own list
# (accurate.municipality_names) uses it; POSTAL_ALIASES covers names the portal
# spells differently or splits into village and town (tried in order until a
# record is found). Milwaukee and Madison use the cities' own public data. A
# postal city can include parcels of a neighbouring town; those simply are not
# found and keep PropStream facts.
POSTAL_ALIASES = {"walworth": ["Walworth Village", "Walworth Town"],
                  "burlington": ["Burlington", "Burlington Town"],
                  "deerfield": ["Deerfield Village", "Deerfield"],
                  "oregon": ["Oregon Village", "Oregon"],
                  "cross plains": ["Cross Plains Village"]}
MUNICIPALITY_BY_CITY = {"elkhorn": "Elkhorn"}      # kept for callers; the portal list covers it
CITY_SOURCES = {"milwaukee": "milwaukee", "madison": "madison", "waukesha": "waukesha",
                # thin fallback: size and year built only
                "sun prairie": "assessordata", "pewaukee": "assessordata",
                "sheboygan": "assessordata"}
SOURCE_LABELS = {"accurate": "Accurate Appraisal portal",
                 "milwaukee": "City of Milwaukee MPROP + sales data (CC-BY)",
                 "madison": "City of Madison parcel layer",
                 "waukesha": "City of Waukesha Parcel Inquiry map",
                 "assessordata": "assessordata.org (size and year built only)"}


def accurate_municipalities(city: Optional[str], names: list[str]) -> list[str]:
    """Portal municipalities to try for a postal city, in order ([] = none)."""
    c = (city or "").strip().lower()
    have = {n.lower(): n for n in names}
    if c in POSTAL_ALIASES:
        return [have[x.lower()] for x in POSTAL_ALIASES[c] if x.lower() in have]
    if c in MUNICIPALITY_BY_CITY and MUNICIPALITY_BY_CITY[c].lower() in have:
        return [have[MUNICIPALITY_BY_CITY[c].lower()]]
    return [have[c]] if c in have else []


def source_for(city: Optional[str], municipality: Optional[str] = None,
               names: Optional[list] = None) -> Optional[tuple]:
    """(source name, [Accurate municipalities] or None) for a postal city, or
    None when no public assessor source is wired for it (PropStream facts alone)."""
    if municipality:
        return ("accurate", [municipality])
    c = (city or "").strip().lower()
    if c in CITY_SOURCES:
        return (CITY_SOURCES[c], None)
    if names is None:
        from comping.assessor.accurate import municipality_names
        names = municipality_names()
    munis = accurate_municipalities(c, names)
    return ("accurate", munis) if munis else None


def targets(capture: dict, subject_id: str) -> list[dict]:
    """[{pid, parcel, address, city}] in lookup order: subject, candidates, area rows."""
    capture = mapper.strip_pii(capture)
    details = mapper._details(capture)
    out, seen = [], set()
    sdet = details.get(str(subject_id)) or {}
    skind = mapper.subject_kind(mapper.classify_attachment(None, sdet, None)[0]) if sdet else "house"
    s_addr = (sdet.get("address") or {}).get("streetAddress") if isinstance(
        sdet.get("address"), dict) else None
    s_sub = str(sdet.get("subdivision") or "").strip().lower()

    kind = "subject"

    def add(pid, row, det):
        pid = str(pid)
        if pid in seen:
            return
        row, det = row or {}, det or {}
        if pid != str(subject_id) and mapper.is_same_kind(row or None, det or None, skind) is False:
            return
        parcel = mapper._first(det.get("apn"), row.get("apn"))
        addr = det.get("address") if isinstance(det.get("address"), dict) else {}
        street = mapper._first(addr.get("streetAddress"), row.get("streetAddress"))
        city = (mapper.municipality(det, row) if det.get("jurisdiction")
                else mapper._first(addr.get("cityName"), row.get("cityName")))
        if not parcel and not street:
            return
        seen.add(pid)
        has = set()
        if mapper._num(mapper._first(det.get("livingSquareFeet"), row.get("livingSquareFeet"),
                                     det.get("squareFeet"), row.get("squareFeet"))):
            has.add("gla_sf")
        if mapper._num(mapper._first(det.get("yearBuilt"), row.get("yearBuilt"))):
            has.add("year_built")
        k = kind
        if k == "area" and skind == "condo" and (
                mapper.same_building(street, parcel, s_addr, sdet.get("apn"))
                or (s_sub and str(mapper._first(det.get("subdivision"), row.get("subdivision"))
                                  or "").strip().lower() == s_sub)):
            k = "candidate"         # a condo in the subject's building or complex: a comp
        out.append({"pid": pid, "parcel": parcel, "address": street or "", "city": city or "",
                    "kind": k, "propstream_has": has})

    rows = mapper.dedupe_rows(mapper._all_rows(capture))
    by_pid = {mapper._pid(r, None): r for r in rows}
    kind = "subject"
    add(subject_id, by_pid.get(str(subject_id)), details.get(str(subject_id)))
    kind = "candidate"          # a captured detail: a comp candidate (or a twin anchor)
    for pid, det in details.items():
        add(pid, by_pid.get(pid), det)
    kind = "area"
    for r in rows:
        add(mapper._pid(r, None), r, details.get(mapper._pid(r, None)))
    return out


# what each source can tell us about a property; a source whose fields
# PropStream already has for an area sale adds nothing, so that sale is not
# looked up (subject and comp candidates always are: their record is a check)
SOURCE_FIELDS = {"assessordata": {"gla_sf", "year_built"}}


def adds_nothing(name: str, t: dict) -> bool:
    fields = SOURCE_FIELDS.get(name)
    return (t.get("kind") == "area" and fields is not None
            and fields <= set(t.get("propstream_has") or ()))


def _open(name: str, data_dir: Path, log):
    if name == "accurate":
        from comping.assessor import accurate
        return accurate.AccurateClient(data_dir, log=log).__enter__()
    if name == "milwaukee":
        from comping.assessor.milwaukee import MilwaukeeSource
        return MilwaukeeSource(data_dir, log=log)
    if name == "madison":
        from comping.assessor.madison import MadisonSource
        return MadisonSource(data_dir, log=log)
    if name == "assessordata":
        from comping.assessor.assessordata import AssessorDataSource
        return AssessorDataSource(data_dir, log=log)
    if name == "waukesha":
        from comping.assessor.waukesha import WaukeshaSource
        return WaukeshaSource(data_dir, log=log)
    raise ValueError(name)


MAX_RETRIES = 2                 # per source per run (round 4)
RETRY_BACKOFF_S = (15.0, 45.0)
_BLOCK = re.compile(r"captcha|log ?in|sign ?in|blocked|denied|forbidden|\b403\b|\b429\b|"
                    r"too many requests|unexpected page|returned an? [\w-]+ page", re.I)


def is_block(e: Exception) -> bool:
    """A block, CAPTCHA or sign-in page (stop, never retry) rather than an
    ordinary error (retry with backoff)."""
    return bool(_BLOCK.search(str(e)))


def gather(capture: dict, subject_id: str, data_dir: Path, municipality: Optional[str] = None,
           log: Callable[[str], None] = print, client=None, clients: Optional[dict] = None,
           scope: str = "all", sleep: Callable[[float], None] = time.sleep) -> dict:
    """{pid: record} for every target whose city has a source (records with
    found=False are kept so the caller can count misses). Each property's
    source is chosen from its postal city (source_for). Stops at the first
    block, CAPTCHA or sign-in page (raised). Any other error from a source is
    retried at most MAX_RETRIES times per source per run, with backoff; then
    the source is marked failed for the rest of the run ({"found": False,
    "failed": name}) and the run carries on. client: an Accurate client
    (tests); clients: {source name: client}."""
    from comping.assessor.accurate import municipality_names
    names = municipality_names(data_dir)
    tg = targets(capture, subject_id)
    recs: dict = {}
    given = dict(clients or {})
    if client is not None:
        given["accurate"] = client
    opened: dict = {}

    def get(name):
        if name in given:
            return given[name]
        if name not in opened:
            opened[name] = _open(name, data_dir, log)
        return opened[name]

    # decide first, so progress counts only what is fetched from a site
    plan, skipped, deferred, no_source = [], 0, 0, 0
    for t in tg:
        src = source_for(t["city"], municipality, names)
        if not src:
            no_source += 1
            log(f"assessor: no public assessor source for {t['city']!r}; "
                f"{t['pid']} keeps PropStream facts")
            continue
        if adds_nothing(src[0], t):
            skipped += 1
            continue
        try:
            cached = _is_cached(src[0], src[1], t, Path(data_dir))
        except Exception:
            cached = False
        if scope == "comps" and t["kind"] == "area" and not cached:
            deferred += 1
            continue
        plan.append((t, src, cached))
    new_n = sum(1 for p in plan if not p[2])
    parts = [f"assessor: {new_n} to look up"]
    if len(plan) - new_n:
        parts.append(f"{len(plan) - new_n} already saved")
    if skipped:
        parts.append(f"{skipped} area sales skipped (PropStream already has what this source gives)")
    if deferred:
        parts.append(f"{deferred} area sales left for later")
    log(", ".join(parts))
    done = 0
    errors: dict = {}           # source name -> errors this run
    failed: set = set()         # sources marked failed this run

    def look(t, name, muni):
        c = get(name)
        if name == "accurate":
            rec = None
            for m in muni:                       # village, then town ...
                # a Town's parcels carry a nearby city's postal name: match
                # them by parcel number only, never by street address
                kind = c.municipality_kind(m) if hasattr(c, "municipality_kind") else None
                if kind == "Town" and not t["parcel"]:
                    continue
                rec = c.lookup(m, t["parcel"], t["address"], parcel_only=True) \
                    if kind == "Town" else c.lookup(m, t["parcel"], t["address"])
                if rec is not None:
                    break
        elif name == "assessordata":
            rec = c.lookup(t["parcel"], t["address"], city=t["city"])
        else:
            rec = c.lookup(t["parcel"], t["address"])
        return rec

    try:
        for t, src, cached in plan:
            name, muni = src
            if name in failed:
                recs[t["pid"]] = {"found": False, "failed": name}
                continue
            while True:
                try:
                    rec = look(t, name, muni)
                    break
                except AssessorBlocked as e:
                    if is_block(e):          # a block, CAPTCHA or sign-in page: stop
                        raise
                    errors[name] = errors.get(name, 0) + 1
                    if errors[name] > MAX_RETRIES:
                        failed.add(name)
                        log(f"assessor: {SOURCE_LABELS.get(name, name)} failed "
                            f"{errors[name]} times this run ({e}); marked failed, the "
                            "remaining properties keep PropStream facts")
                        rec = {"found": False, "failed": name}
                        break
                    wait = RETRY_BACKOFF_S[errors[name] - 1]
                    log(f"assessor: {SOURCE_LABELS.get(name, name)} error ({e}); retry "
                        f"{errors[name]} of {MAX_RETRIES} in {wait:g} s")
                    sleep(wait)
            recs[t["pid"]] = rec if rec is not None else {"found": False}
            if rec is not None:
                rec.setdefault("source_name", name)
            if not cached:
                done += 1
                if done % 10 == 0:
                    log(f"assessor: {done}/{new_n} looked up")
    finally:
        for c in opened.values():
            c.__exit__(None, None, None)
    return recs


def coverage(capture: dict, subject_id: str, recs: dict,
             municipality: Optional[str] = None, data_dir: Optional[Path] = None) -> dict:
    """What the memo says about where property facts came from."""
    from comping.assessor.accurate import municipality_names
    tg = targets(capture, subject_id)
    subj = next((t for t in tg if t["pid"] == str(subject_id)), None)
    city = (subj or {}).get("city") or ""
    src = source_for(city, municipality, municipality_names(data_dir))
    found = {}
    for r in recs.values():
        if r.get("found"):
            n = r.get("source_name") or "accurate"
            found[n] = found.get(n, 0) + 1
    srec = recs.get(str(subject_id)) or {}
    if not src:
        note = (f"No public assessor source is wired for {city or 'this city'}: property "
                "facts are from PropStream alone (public record and MLS).")
    else:
        note = (f"Property facts from the {SOURCE_LABELS[src[0]]} for "
                f"{sum(found.values())} of {len(tg)} properties; PropStream for the rest.")
        if srec.get("failed"):
            note += (" The lookup failed for the subject (the source returned errors), so "
                     "its facts are from PropStream and the MLS.")
        elif not srec.get("found"):
            note += " The subject was not found there."
    bad = sorted({r["failed"] for r in recs.values() if r.get("failed")})
    if bad:
        note += (" Marked failed during this run after repeated errors: "
                 + ", ".join(SOURCE_LABELS.get(b, b) for b in bad) + ".")
    return {"subject_city": city, "subject_source": src[0] if src else None,
            "subject_found": bool(srec.get("found")), "looked_up": len(tg),
            "found_by_source": found, "failed_sources": bad, "note": note}


def fill_rates(deal: dict) -> dict:
    """Share of candidates and area sales with each fact known."""
    facts = ("gla_sf", "bsmt_finished_sf", "beds", "baths_full", "year_built", "garage_stalls")
    cands = [c.get("characteristics") or {} for c in deal.get("candidates") or []]
    area = deal.get("area_sales") or []
    return {"candidates": {f: f"{sum(1 for c in cands if c.get(f) is not None)}/{len(cands)}"
                           for f in facts},
            "area_sales": {f: f"{sum(1 for a in area if a.get(f) is not None)}/{len(area)}"
                           for f in facts}}


def subject_id_of(capture: dict) -> str:
    """The subject's PropStream id: the subjectPropertyId of the comparables pulls."""
    ids = {str((c.get("body") or {}).get("subjectPropertyId")) for c in capture.get("comparables") or []
           if (c.get("body") or {}).get("subjectPropertyId")}
    if len(ids) != 1:
        raise ValueError(f"cannot tell the subject from capture.json (ids: {sorted(ids)})")
    return ids.pop()


def rebuild(out: Path, *, premise: str, purpose: str, extra: dict, data_dir: Path,
            municipality: Optional[str] = None, effective_date: Optional[str] = None,
            log: Callable[[str], None] = print, scope: str = "all") -> dict:
    """Re-build <out>/deal.json from <out>/capture.json with assessor facts."""
    cap = json.loads((out / "capture.json").read_text())
    sid = subject_id_of(cap)                 # before the twin searches (other anchors) join
    tw = out / "capture_twins.json"          # a twin-home pull (capture twins), merged in
    if tw.exists():
        t = json.loads(tw.read_text())
        cap = {**cap, "details": {**(t.get("details") or {}), **(cap.get("details") or {})},
               "comparables": list(cap.get("comparables") or []) + list(t.get("comparables") or [])}
        log(f"merged {tw.name}: {len(t.get('details') or {})} details, "
            f"{len(t.get('comparables') or [])} searches")
    old = json.loads((out / "deal.json").read_text()) if (out / "deal.json").exists() else {}
    recs = gather(cap, sid, data_dir, municipality, log=log, scope=scope)
    eff = effective_date or old.get("effective_date") or _date.today().isoformat()
    photo_dir = out / "photos"
    deal = mapper.build_deal(cap, subject_property_id=sid, purpose=purpose, premise=premise,
                             effective_date=eff, photo_dir=str(photo_dir) if photo_dir.exists() else None,
                             extra=extra, assessor=recs)
    deal["fact_sources"] = coverage(cap, sid, recs, municipality, data_dir)
    (out / "deal.json").write_text(json.dumps(deal, indent=1, default=str))
    found = sum(1 for r in recs.values() if r.get("found"))
    log(f"assessor records: {found} of {len(recs)} properties found. "
        + deal["fact_sources"]["note"])
    return deal


# paced page loads one new lookup costs (3 to 5 s each): a search and a record
# page on the portals, one query on the ArcGIS parcel layers, none on the
# Milwaukee files (downloaded once)
REQUESTS_PER_LOOKUP = {"accurate": 2, "assessordata": 2, "madison": 1, "waukesha": 1,
                       "milwaukee": 0}


def _is_cached(name: str, muni, t: dict, data_dir: Path) -> bool:
    if name == "accurate":
        from comping.assessor.accurate import _cache_path
        key = t["parcel"] or t["address"]
        return bool(key) and any(_cache_path(data_dir, m, key).exists() for m in muni or [])
    if name in ("madison", "waukesha"):
        mod = __import__(f"comping.assessor.{name}", fromlist=["x"])
        src = (mod.MadisonSource if name == "madison" else mod.WaukeshaSource)(data_dir)
        key = src.parcel_key(t["parcel"]) or t["address"] or "".join(
            ch for ch in str(t["parcel"] or "") if ch.isdigit())
        return not key or src._path(key).exists()
    if name == "assessordata":
        from comping.assessor.assessordata import CITIES, AssessorDataSource
        conf = CITIES.get((t["city"] or "").strip().lower())
        street = (t["address"] or "").split(",")[0].strip()
        return not conf or not street or AssessorDataSource(data_dir)._path(conf[0], street).exists()
    return True


def lookup_estimate(capture: dict, data_dir: Path, municipality: Optional[str] = None,
                    scope: str = "all") -> dict:
    """{"targets", "new", "low_s", "high_s"}: how many properties the assessor
    step will look up that are not saved yet, and how long that takes at the
    3 to 5 second pace. Reads only the saved cache, never the network."""
    from comping.assessor.accurate import municipality_names
    names = municipality_names(data_dir)
    tg = targets(capture, subject_id_of(capture))
    new, reqs = 0, 0
    for t in tg:
        src = source_for(t["city"], municipality, names)
        if not src or adds_nothing(src[0], t):
            continue
        try:
            hit = _is_cached(src[0], src[1], t, Path(data_dir))
        except Exception:          # an estimate must never stop a run
            hit = False
        if not hit and scope == "comps" and t.get("kind") == "area":
            continue
        if not hit:
            new += 1
            reqs += REQUESTS_PER_LOOKUP.get(src[0], 1)
    return {"targets": len(tg), "new": new, "low_s": reqs * 3 + 5, "high_s": reqs * 5 + 15}
