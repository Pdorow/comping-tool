"""Assessor records for every property in a saved PropStream capture.

Which properties: the subject, every captured candidate, and every area row
that is not plainly non-single-family (condos and commercial rows are
rejected anyway, so they are not looked up). Each lookup is cached on disk,
so re-running only fetches what is new.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

from comping.propstream import mapper

# PropStream postal city -> Accurate municipality, when they differ. Most
# Walworth "Elkhorn" addresses with a 'Y' tax key are the City of Elkhorn.
MUNICIPALITY_BY_CITY = {"elkhorn": "Elkhorn"}


def targets(capture: dict, subject_id: str) -> list[dict]:
    """[{pid, parcel, address, city}] in lookup order: subject, candidates, area rows."""
    capture = mapper.strip_pii(capture)
    details = mapper._details(capture)
    out, seen = [], set()

    def add(pid, row, det):
        pid = str(pid)
        if pid in seen:
            return
        row, det = row or {}, det or {}
        if pid != str(subject_id) and mapper.is_single_family(row or None, det or None) is False:
            return
        parcel = mapper._first(det.get("apn"), row.get("apn"))
        addr = det.get("address") if isinstance(det.get("address"), dict) else {}
        street = mapper._first(addr.get("streetAddress"), row.get("streetAddress"))
        city = mapper._first(addr.get("cityName"), row.get("cityName"))
        if not parcel and not street:
            return
        seen.add(pid)
        out.append({"pid": pid, "parcel": parcel, "address": street or "", "city": city or ""})

    rows = mapper.dedupe_rows(mapper._all_rows(capture))
    by_pid = {mapper._pid(r, None): r for r in rows}
    add(subject_id, by_pid.get(str(subject_id)), details.get(str(subject_id)))
    for pid, det in details.items():
        add(pid, by_pid.get(pid), det)
    for r in rows:
        add(mapper._pid(r, None), r, details.get(mapper._pid(r, None)))
    return out


def gather(capture: dict, subject_id: str, data_dir: Path, municipality: Optional[str] = None,
           log: Callable[[str], None] = print, client=None) -> dict:
    """{pid: record} for every target (records with found=False are kept so
    the caller can count misses). Stops at the first AssessorBlocked (raised)."""
    from comping.assessor import accurate
    tg = targets(capture, subject_id)
    recs: dict = {}
    own = client is None
    if own:
        client = accurate.AccurateClient(data_dir, log=log).__enter__()
    try:
        for i, t in enumerate(tg, 1):
            muni = municipality or MUNICIPALITY_BY_CITY.get(t["city"].strip().lower())
            if not muni:
                log(f"assessor: no Accurate municipality for {t['city']!r}; skipped {t['pid']}")
                continue
            rec = client.lookup(muni, t["parcel"], t["address"])
            recs[t["pid"]] = rec if rec is not None else {"found": False}
            if i % 10 == 0:
                log(f"assessor: {i}/{len(tg)} looked up ({client.fetched} fetched from the portal)")
    finally:
        if own:
            client.__exit__(None, None, None)
    return recs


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
            log: Callable[[str], None] = print) -> dict:
    """Re-build <out>/deal.json from <out>/capture.json with assessor facts."""
    cap = json.loads((out / "capture.json").read_text())
    old = json.loads((out / "deal.json").read_text()) if (out / "deal.json").exists() else {}
    sid = subject_id_of(cap)
    recs = gather(cap, sid, data_dir, municipality, log=log)
    eff = effective_date or old.get("effective_date")
    photo_dir = out / "photos"
    deal = mapper.build_deal(cap, subject_property_id=sid, purpose=purpose, premise=premise,
                             effective_date=eff, photo_dir=str(photo_dir) if photo_dir.exists() else None,
                             extra=extra, assessor=recs)
    (out / "deal.json").write_text(json.dumps(deal, indent=1, default=str))
    found = sum(1 for r in recs.values() if r.get("found"))
    log(f"assessor records: {found} of {len(recs)} properties found")
    return deal
