"""Back-test scorecard from saved result.json files (pilot + tuning houses)."""
from __future__ import annotations

import json
import re
import statistics
from pathlib import Path


def load(roots) -> list[dict]:
    out = []
    for root in roots:
        sel = {}
        sp = Path(root) / "selection.json"
        if sp.exists():
            for a in json.loads(sp.read_text()).get("areas") or []:
                if a.get("folder"):
                    sel[a["folder"]] = a
        for f in sorted(Path(root).glob("*/result.json")):
            r = json.loads(f.read_text())
            a = sel.get(f.parent.name) or {}
            ans = json.loads((f.parent / "answer.json").read_text())
            r["folder"], r["stage"] = f.parent.name, Path(root).name
            r["area"] = ans.get("area") or a.get("area")
            r["capture_minutes"] = a.get("capture_minutes")
            out.append(r)
    return out


def area_group(name: str) -> str:
    for k in ("Madison", "Milwaukee", "Waukesha", "Elkhorn", "Sheboygan"):
        if k.lower() in (name or "").lower():
            return k
    return name or "?"


def stats(rows: list[dict]) -> dict:
    m = [r["miss_pct"] for r in rows if isinstance(r.get("miss_pct"), (int, float))]
    if not m:
        return {"n": 0}
    a = [abs(x) for x in m]
    n = len(m)
    inr = [r for r in rows if r.get("inside_range") is not None]
    return {"n": n, "median_abs": round(statistics.median(a), 1),
            "median_signed": round(statistics.median(m), 1),
            "within_5": f"{sum(x <= 5 for x in a)}/{n}",
            "within_10": f"{sum(x <= 10 for x in a)}/{n}",
            "within_15": f"{sum(x <= 15 for x in a)}/{n}",
            "in_range": f"{sum(bool(r['inside_range']) for r in inr)}/{len(inr)}"}


def scorecard(rows: list[dict]) -> dict:
    by_area, by_grade = {}, {}
    for r in rows:
        by_area.setdefault(area_group(r.get("area")), []).append(r)
        by_grade.setdefault(r.get("grade") or "none", []).append(r)
    return {"all": stats(rows), "by_area": {k: stats(v) for k, v in sorted(by_area.items())},
            "by_grade": {k: stats(v) for k, v in sorted(by_grade.items())}}


def evidence(r: dict) -> str:
    kinds = {}
    for c in r.get("comps") or []:
        k = {"auto": "photos", "human_review": "reviewed", "listing_text": "listing words",
             "assessor_prior": "assessor card", "assumed_typical": "assumed"}.get(
                 c.get("rating_status"), c.get("rating_status") or "?")
        kinds[k] = kinds.get(k, 0) + 1
    return ", ".join(f"{v} {k}" for k, v in kinds.items())


def listed_sale(folder: Path) -> bool | None:
    """True when the hidden sale is the house's listed (MLS) sale: the
    listing's sale date is within 60 days of the recorded sale. A deed-only
    transfer (family, estate, off-market) is not a market answer."""
    from comping.propstream import mapper
    folder = Path(folder)
    cap, ans = folder / "capture.json", json.loads((folder / "answer.json").read_text())
    if not cap.exists():
        return None
    det = mapper._details(json.loads(cap.read_text())).get(str(ans.get("property_id"))) or {}
    md = mapper.to_date(det.get("mlsLastSaleDate") or det.get("mlsSaleDate"))
    sold = mapper.to_date(ans["sold"])
    if md is None or sold is None:
        return False
    return abs((md - sold).days) <= 60


_COMP_ONLY = re.compile(r"\b(1|one)[- ]?party\b|for comp(arable)?s? purposes|comp purposes only|"
                        r"entered for comp", re.I)
_MULTI = re.compile(r"\bduplex\b|\btwo[- ]family\b|\b(two|2) (spacious |separate )?units\b|"
                    r"\bupper (and|&) lower units?\b|\bup ?/ ?down\b", re.I)


def market_answer(folder: Path) -> tuple[bool, str | None]:
    """(is a fair test, reason when not). Not a market answer: a deed-only
    transfer; a listing entered only for comps (one-party, never offered);
    a duplex or two-family the records call single-family."""
    from comping.propstream import mapper
    folder = Path(folder)
    if listed_sale(folder) is False:
        return False, "deed-only transfer: not a market answer"
    cap, ans = folder / "capture.json", json.loads((folder / "answer.json").read_text())
    det = (mapper._details(json.loads(cap.read_text())).get(str(ans.get("property_id"))) or {}
           ) if cap.exists() else {}
    text = det.get("details") or ""
    if _COMP_ONLY.search(text):
        return False, "listing entered for comps only (never offered on the market)"
    if _MULTI.search(text):
        return False, "a duplex or two-family house, not single-family"
    return True, None
