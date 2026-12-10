"""Back-test pilot: a few sold houses valued with their answer hidden.

Selection is a fixed rule written down before any value is seen
(backtest/pilot/plan.yaml): per area, the sold sales around a seed address in
a date window, filtered (price band, ordinary arms-length single-family sale,
the area's towns, not a house already used for tuning), sorted newest first,
and the Nth taken. The run (run_house) hides the answer (harness.prepare_holdout),
rates the subject's own listing photos for its condition when the set
qualifies, values it in best-effort mode and compares with the sold price.

No owner or seller names are read or written.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

import yaml

from comping.backtest.harness import effective_of, prepare_holdout, scrub_prices
from comping.propstream import mapper

# the six houses used for tuning: never picked
TUNED = ("437 patricia st", "866 steven st", "1721 elm ave", "210 remer rd",
         "3457 whytecliff way", "3510 whytecliff way")


def load_plan(path: Path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    for a in data.get("areas") or []:
        a["towns"] = [str(t).lower() for t in a.get("towns") or []]
        a["exclude"] = [str(t).lower() for t in data.get("exclude") or []]
        a.setdefault("listed_only", bool(data.get("listed_only")))
    return data


def window(plan: dict, today: date) -> tuple[date, date]:
    """(oldest, newest) sale date: sold 2 to 8 months before today."""
    lo = today - timedelta(days=round(30.44 * float(plan.get("months_max", 8))))
    hi = today - timedelta(days=round(30.44 * float(plan.get("months_min", 2))))
    return lo, hi


def _street(r: dict) -> str:
    a = r.get("address") if isinstance(r.get("address"), dict) else {}
    return str(r.get("streetAddress") or a.get("streetAddress") or "").strip()


def _city(r: dict) -> str:
    a = r.get("address") if isinstance(r.get("address"), dict) else {}
    return str(r.get("cityName") or a.get("cityName") or "").strip()


def why_not(r: dict, area: dict, lo: date, hi: date) -> Optional[str]:
    """None when the sold row meets the area's filters, else the reason."""
    st = _street(r).lower()
    if not st:
        return "no street address"
    if re.search(r"#|\b(unit|apt|ste)\b", st):
        return "unit number (a condo or twin unit, not a single-family house)"
    if any(st.startswith(t) for t in TUNED):
        return "used for tuning"
    if any(st.startswith(str(t).lower()) for t in area.get("exclude") or ()):
        return "already used in the back-test"
    if area.get("towns") and _city(r).lower() not in area["towns"]:
        return f"outside the area ({_city(r) or 'no city'})"
    c = mapper.comp_from(r, None)
    if c is None:
        return "no honest price or sale date"
    if not (lo <= c.closing_date <= hi):
        return "sold outside the window"
    p0, p1 = area.get("price") or (200000, 500000)
    if not (p0 <= float(c.sale_price) <= p1):
        return "price outside the band"
    if mapper.is_same_kind(r, None, "house") is False:
        return "not single-family"
    if area.get("listed_only") and mapper.listing_status(r, None, c.closing_date,
                                                        float(c.sale_price))[0] is not True:
        return "not a listed sale (deed-only transfer)"
    if c.sale_type != "arms_length":
        return f"not arm's length ({c.sale_type})"
    if c.multi_parcel:
        return "multi-parcel"
    units = mapper._num(r.get("residentialUnits"))
    if units is not None and units > 1:
        return "more than one unit"
    if r.get("multiParcel"):
        return "multi-parcel"
    if r.get("saleAmountEstimated"):
        return "sale price estimated"
    if r.get("status") and str(r["status"]).upper() != "SOLD":
        return f"not a sale ({r['status']})"
    if any(r.get(k) for k in ("activeAuction", "noticeOfDefault", "noticeOfLisPendens",
                              "distressed", "foreclosed")):
        return "distress or foreclosure flag"
    return None


def pick(rows: list[dict], area: dict, n: int, lo: date, hi: date,
         subject_id: Optional[str] = None) -> tuple[Optional[dict], list[dict]]:
    """(chosen row or None, the ordered list of qualifying rows with dates).
    Newest sale first (ties by property id); the Nth qualifying row, or the
    last one when fewer than N qualify."""
    rows = [r for r in mapper.dedupe_rows([x for x in rows if isinstance(x, dict)])
            if mapper._pid(r, None) != str(subject_id)]
    ok = []
    for r in rows:
        if why_not(r, area, lo, hi) is None:
            c = mapper.comp_from(r, None)
            ok.append((c.closing_date, str(mapper._pid(r, None)), r, c))
    ok.sort(key=lambda t: (-t[0].toordinal(), t[1]))
    listed = [{"rank": i + 1, "property_id": pid, "address": f"{_street(r)}, {_city(r)}",
               "sold": d.isoformat(), "price": float(c.sale_price)}
              for i, (d, pid, r, c) in enumerate(ok)]
    if not ok:
        return None, listed
    if area.get("pick") == "fixer":
        # the likeliest fixer: the qualifying sale with the lowest price per
        # sq ft (newest first on ties); its own listing words decide later
        # whether it counts as a fixer
        def ppsf(t):
            g = t[3].characteristics.gla_sf
            return float(t[3].sale_price) / g if g else float("inf")
        d, pid, r, c = min(ok, key=lambda t: (ppsf(t), -t[0].toordinal(), t[1]))
    else:
        d, pid, r, c = ok[min(n, len(ok)) - 1]
    return {"property_id": pid, "address": f"{_street(r)}, {_city(r)}, WI",
            "sold": d.isoformat(), "price": float(c.sale_price),
            "effective_date": (d - timedelta(days=30)).isoformat()}, listed


TEXT_PAGES = 10          # candidate listings opened per pick, in each pass (round 4)
MAX_OPEN = 14            # listings opened per pick in all (fixer pass plus its fallback)
FIXER_PAGES = 40         # round 5: fixer/dated search reads up to 40 listings in the window
FIXER_MAX_OPEN = 44      # ... plus a few for the ordinary fallback


def open_order(listed: list[dict], n: int, mode: Optional[str]) -> list[dict]:
    """The order in which candidates' listings are opened (round 4). Ordinary:
    the Nth row, then N+1, N+2, ... then N-1, N-2, ... Fixer by words: date
    order from the newest. At most TEXT_PAGES either way."""
    if mode == "fixer_words":
        return listed[:TEXT_PAGES]
    if mode == "fixer_dated":
        return listed[:FIXER_PAGES]
    k = min(n, len(listed)) - 1
    return (listed[k:] + listed[:k][::-1])[:TEXT_PAGES]


def text_verdict(det: Optional[dict], sold: str) -> dict:
    """What the listing words say about one candidate: {"opened", "bad"
    (reason it is no single-family market sale, or None), "fixer" (strong
    distress phrases in the listing for this sale)}."""
    from comping.condition_fallback import dated_words, listing_speaks_for_sale, strong_distress
    if not det:
        return {"opened": False, "bad": "listing could not be opened (no photos)", "fixer": [],
                "dated": []}
    sd = date.fromisoformat(sold)
    bad = mapper.not_market_sale(det, sd)
    text = scrub_prices(det.get("details")) or ""
    speaks = listing_speaks_for_sale(mapper.to_date(det.get("mlsListingDate")), sd)
    words = strong_distress(text) if speaks else []
    dated = dated_words(text) if speaks and not words else []
    return {"opened": True, "bad": bad, "fixer": words, "dated": dated}


def pick_by_text(listed: list[dict], n: int, mode: Optional[str],
                 read: Callable[[dict], Optional[dict]]) -> tuple[Optional[dict], list[dict]]:
    """(chosen listed row or None, log of what each opened listing said).
    read(row) opens the candidate's listing and returns its detail (or None).
    Fixer by words: the first in date order with strong distress wording that
    passes the screen; when none of the first TEXT_PAGES has it, the ordinary
    Nth pick. Ordinary: the first in open_order that passes the screen
    (no unit numbers -- already screened -- no duplex / two-unit, no
    comp-only listing, listing opened)."""
    seen: dict = {}
    log: list[dict] = []

    def look(row):
        pid = row["property_id"]
        if pid not in seen:
            v = text_verdict(read(row), row["sold"])
            seen[pid] = v
            log.append({"property_id": pid, "address": row["address"], **v})
        return seen[pid]
    if mode == "fixer_words":
        for row in open_order(listed, n, mode):
            v = look(row)
            if v["opened"] and not v["bad"] and v["fixer"]:
                return dict(row, how="fixer by listing words: " + ", ".join(
                    f'"{w}"' for w in v["fixer"][:3])), log
        fallback = "no strong distress wording in the first listings: ordinary pick"
    elif mode == "fixer_dated":
        # round 5: the whole window in date order, up to FIXER_PAGES listings:
        # the first with strong distress wording; else the first with dated
        # wording (no finish praise); else the ordinary Nth pick
        first_dated = None
        for row in open_order(listed, n, mode):
            v = look(row)
            if v["opened"] and not v["bad"] and v["fixer"]:
                return dict(row, how="fixer by listing words: " + ", ".join(
                    f'"{w}"' for w in v["fixer"][:3])), log
            if v["opened"] and not v["bad"] and v.get("dated") and first_dated is None:
                first_dated = (row, v)
        if first_dated:
            row, v = first_dated
            return dict(row, how="dated by listing words: " + ", ".join(
                f'"{w}"' for w in v["dated"][:3])), log
        fallback = (f"no fixer or dated wording in {len(seen)} listings read: ordinary pick")
    else:
        fallback = None
    for row in open_order(listed, n, None):
        if row["property_id"] not in seen and len(seen) >= (
                FIXER_MAX_OPEN if mode == "fixer_dated" else MAX_OPEN):
            break                       # page cap for the area reached
        v = look(row)
        if v["opened"] and not v["bad"]:
            nth = row["property_id"] == listed[min(n, len(listed)) - 1]["property_id"]
            how = f"Nth row (n={n})" if nth else "nearest row to the Nth that passed the screen"
            return dict(row, how=(fallback + "; " if fallback else "") + how), log
    return None, log


def slug(address: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-")[:80]


# ------------------------------------------------------------ the subject's photos

def subject_photo_paths(folder: Path) -> list[str]:
    d = Path(folder) / "photos" / "subject"
    return sorted((str(p) for p in d.glob("*.jpg")), key=lambda s: int(Path(s).stem)) \
        if d.exists() else []


def rate_subject(deal: dict, folder: Path, store, rater: Optional[Callable] = None) -> dict:
    """The subject's condition from its own listing photos (the sale's photo
    set, chosen by the capture's usual image-set rule), saved so it is never
    paid for twice. Prices are scrubbed from the listing words given to the
    rater. Returns {condition, status, note}; condition None when the photo set
    did not qualify or no rater is available."""
    from comping.vision import validate_rating
    paths = subject_photo_paths(folder)
    subj = deal.get("subject") or {}
    key = "subject:" + str(subj.get("parcel_id") or subj.get("address"))
    if not paths:
        return {"condition": None, "status": "no qualifying photo set"}
    stored = store.get_rating("subject", key)
    from comping.condition_fallback import dated_words
    redo = (stored and "dated_level" not in stored["rating"]
            and dated_words(scrub_prices(deal.get("_subject_remarks"))))
    if stored and redo and rater is None:
        from comping.pipeline.run import _has_api_key
        redo = _has_api_key()
    if stored and not redo:
        r = stored["rating"]
        return {"condition": r.get("condition_rating"), "status": "saved rating",
                "confidence": r.get("condition_confidence"), "dated": r.get("dated_level"),
                "basement": (r.get("basement") or {}).get("status")}
    if rater is None:
        from comping.pipeline.run import _has_api_key
        if not _has_api_key():
            return {"condition": None, "status": "no photo-rating key"}
        from comping.vision import rate_listing
        rater = rate_listing
    rating = validate_rating(rater(paths, scrub_prices(deal.get("_subject_remarks"))))
    store.save_rating("subject", key, rating, rating_status="auto")
    return {"condition": rating.get("condition_rating"),
            "status": "re-rated (finish datedness)" if stored else "rated now",
            "confidence": rating.get("condition_confidence"), "n_photos": len(paths),
            "dated": rating.get("dated_level"),
            "basement": (rating.get("basement") or {}).get("status")}


def subject_condition_from_words(cond: dict, det: dict, ans: dict, subj: dict,
                                 prepared: dict) -> dict:
    """The listing words for the house's own sale: they check a photo rating
    (condition_fallback.listing_check, fix 1), and give the condition, at low
    confidence, when there are no photos of the sale (fix 2), instead of
    "typical". Prices are scrubbed first."""
    from comping.condition_fallback import listing_check, listing_speaks_for_sale, rate_condition
    text = scrub_prices(det.get("details"))
    ld = mapper.to_date(det.get("mlsListingDate"))
    if not text or not listing_speaks_for_sale(ld, ans["sold"]):
        return cond
    cond = dict(cond)
    if cond.get("condition"):
        new, note = listing_check(cond["condition"], cond.get("confidence"), text,
                                  dated=cond.get("dated"))
        if note and new != cond["condition"] and note.startswith("dated:"):
            # words and photos agree the house is dated: no conflict
            cond.update(condition=new, note=note, photo_condition=cond["condition"],
                        dated_step=True)
        elif note and new != cond["condition"]:
            cond.update(condition=new, note=note, photo_condition=cond["condition"],
                        words_override=True)
        elif note:
            cond.update(note=note, soft_flag=note.startswith("flag only"))
        return cond
    yb = (subj.get("characteristics") or {}).get("year_built")
    r = rate_condition(text, listing_date=ld, sale_date=ans["sold"], year_built=yb)
    if r["condition"] and r["source"] == "listing_text":
        cond.update(condition=r["condition"], confidence="inferred_weak",
                    status="listing words (no photos of the sale)",
                    note=f"no photos of this sale; the listing words ({', '.join(r['evidence'][:4])}) "
                         f"point to {r['condition']}")
    return cond


# ------------------------------------------------------------ one hidden-answer run

def run_house(folder: Path, store, *, rater: Optional[Callable] = None, rate: bool = True,
              write: bool = True, override: Optional[dict] = None,
              keep_output: bool = False) -> dict:
    """Value the sold house in folder (deal.json + answer.json) with its answer
    hidden; write result.json; return it. override (one-fact re-runs, never
    written): {"condition": "C4"} sets the subject's condition; any other key
    replaces that subject characteristic (e.g. {"lot_acres": 0.31})."""
    from comping.pipeline.run import run_deal
    folder = Path(folder)
    t0 = time.time()
    deal = json.loads((folder / "deal.json").read_text())
    ans = json.loads((folder / "answer.json").read_text())
    deal["actual_price"] = ans["price"]
    deal["actual_closing_date"] = ans["sold"]
    deal["subject_comp_id"] = ans.get("comp_id")
    prepared, log = prepare_holdout(deal, best_effort=True)
    capf = folder / "capture.json"
    det = {}
    if capf.exists():
        det = mapper._details(json.loads(capf.read_text())).get(str(ans.get("property_id"))) or {}
        prepared["_subject_remarks"] = det.get("details")
    cond = (rate_subject(prepared, folder, store, rater) if rate
            else {"condition": None, "status": "rating off"})
    prepared.pop("_subject_remarks", None)
    s = prepared["subject"]
    cond = subject_condition_from_words(cond, det, ans, s, prepared)
    override = dict(override or {})
    if override:
        write = False
        if "condition" in override:
            cond = dict(cond, condition=override.pop("condition"), confidence="photos",
                        note="one-fact re-run")
        s.setdefault("characteristics", {}).update(override)
    if cond.get("words_override"):
        prepared["subject_condition_conflict"] = cond.get("note")
    if cond.get("soft_flag"):
        prepared["subject_condition_soft_flag"] = cond.get("note")
    if cond.get("condition"):
        s["condition"] = cond["condition"]
        s["condition_confidence"] = cond.get("confidence") or "photos"
        prepared["interior_seen"] = s["condition_confidence"] == "photos"
    else:
        s["condition"], s["condition_confidence"] = None, "none"
        prepared["interior_seen"] = False
    out = run_deal(prepared, store, rate=rate, rater=rater)
    b = out.get("market_as_is")
    res = {"address": s.get("address"), "sold": ans["sold"], "price": ans["price"],
           "effective_date": prepared["effective_date"], "subject_condition": cond,
           "leakage": log, "status": out["status"], "run_id": out["run_id"],
           "minutes_run": round((time.time() - t0) / 60, 1)}
    if b:
        miss = (b["point"] - ans["price"]) / ans["price"]
        res.update(label=b.get("label"), evidence=b.get("evidence"))
        res.update(point=b["point"], low=b["low"], high=b["high"], grade=b["grade"],
                   miss_pct=round(miss * 100, 1),
                   inside_range=bool(b["low"] <= ans["price"] <= b["high"]),
                   comps=[{"address": c["address"], "sale_price": c["sale_price"],
                           "adjusted": c["adjusted"], "weight": c["weight"],
                           "condition": c.get("condition"),
                           "rating_status": c.get("rating_status"),
                           "size_basis": c.get("size_basis"),
                           "lines": [(ln["line"], ln["amount"]) for ln in c["lines"]
                                     if ln["amount"]]}
                          for c in b["comps"]],
                   grade_reasons=b.get("grade_reasons"))
    else:
        res["reason"] = out.get("market_as_is_reason") or out.get("escalation_reasons")
    res["flags"] = out.get("flags")
    res["sanity"] = out.get("sanity")
    if keep_output:          # the full run output and deal, for analysis (never written)
        res["_out"], res["_deal"] = out, prepared
    res["subject_facts"] = {k: (s.get("characteristics") or {}).get(k) for k in
                            ("gla_sf", "gla_basis", "total_finished_sf", "style", "beds",
                             "baths_full", "baths_half", "bsmt_finished_sf", "garage_stalls",
                             "lot_acres", "year_built", "attachment")}
    if write:
        (folder / "result.json").write_text(json.dumps(
            {k: v for k, v in res.items() if not k.startswith("_")}, indent=1, default=str))
    return res


def effective_for(ans: dict) -> date:
    return effective_of({"actual_closing_date": ans["sold"]})
