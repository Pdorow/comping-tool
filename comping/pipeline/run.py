"""Run orchestration: KB 14.8 gates 1-12 for one deal.

``run_deal(deal, store)`` never raises for a bad deal: every stop condition
ends with status ``needs_human`` and human-readable reasons naming the rule.
A finished run is ``complete``, or ``needs_review`` while any used comp's
condition rating is still an unconfirmed auto rating (deal["require_review"],
default true).

All arithmetic happens in comping.compute. This module only decides which
comps, which rates and which stop conditions apply, and writes the run row as
it goes.
"""
from __future__ import annotations

import copy
import os
import re
import math
import statistics
import uuid
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Callable, Optional

from comping import sizes
from comping.compute import (apply_caps, base_grade, bracketing, build_row,
                             effective_contract_date, gross_flags, mao,
                             monthly_medians, months_between, reconcile,
                             sensitivity, tightening_test, time_trend,
                             used_rate_lines)
from comping.models import (CONDITIONS, GRADES, PREMISES, PURPOSES, Comp, MaoInputs,
                            Rate, RateTable, Subject)
from comping.pipeline.memo import build_memo
from comping.pipeline.rank import attachment_mismatch, rank, score_comp, select_used
from comping.pipeline.rates_gate import PROJECT_ROOT, build_rate_table
from comping.pipeline.screen import FALLBACK_STATUSES, GLA_BAND, has_source_id, screen
from comping.compute.grid import _condition_steps
from comping.pipeline.basement import ESTIMATE_SPREAD, needs_photo_read

MIN_COMPS = 3
HUMAN_STATUSES = ("human_confirmed", "human_changed")
SUBJECT_FIELDS = [("gla_sf", "GLA"), ("baths_full", "full baths"),
                  ("baths_half", "half baths"), ("bsmt_finished_sf", "finished basement sf"),
                  ("garage_stalls", "garage stalls")]

Rater = Callable[[list, Optional[str]], dict]


# ------------------------------------------------------------------ helpers

def code_version() -> str:
    """Git SHA of the project checkout, read from .git without running git."""
    git = PROJECT_ROOT / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head or "unknown"
        ref = head[4:].strip()
        p = git / ref
        if p.is_file():
            return p.read_text().strip() or "unknown"
        packed = git / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1] == ref:
                    return parts[0]
    except OSError:
        pass
    return "unknown"


def listing_key(comp: Comp) -> str:
    """Key of the listing whose photos rate this comp (ratings table)."""
    ids = comp.source_ids or {}
    lk = ids.get("listing_id")
    return str(lk) if lk not in (None, "") else "default"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_date(v) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _contract(c: Comp) -> Optional[date]:
    try:
        return effective_contract_date(c)[0]
    except ValueError:
        return None


def _has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _apply_rating(comp: Comp, stored: dict) -> None:
    r = stored.get("rating") or {}
    comp.condition = r.get("condition_rating")
    comp.condition_confidence = r.get("condition_confidence") or "none"
    if r.get("finish_tier"):
        comp.finish_tier = r["finish_tier"]
    comp.dated_level = r.get("dated_level")          # round 5 (prompt v2)
    comp.rating_status = stored.get("rating_status") or "auto"


def check_listing_words(comps: list[Comp]) -> list[str]:
    """Weigh each photo-rated comp's condition against the listing words for
    the same sale (comping.condition_fallback.listing_check). Human ratings
    are left alone. Returns notes."""
    from comping.condition_fallback import listing_check, listing_speaks_for_sale
    notes = []
    for c in comps:
        if c.rating_status not in ("auto",) or not c.condition or not c.remarks:
            continue
        if not listing_speaks_for_sale(c.remarks_date, c.closing_date):
            continue
        new, note = listing_check(c.condition, c.condition_confidence, c.remarks,
                                  dated=getattr(c, "dated_level", None))
        if note:
            c.condition, c.condition_note = new, note
            notes.append(f"{c.comp_id}: {note}")
    return notes


def rate_candidates(comps: list[Comp], store, *, rate: bool = True,
                    rater: Optional[Rater] = None) -> list[str]:
    """Fill comp condition from stored ratings or the photo rater (SPEC 4).

    Human-reviewed stored ratings always win. Otherwise a comp that already has a
    condition keeps it; a comp with photos and no condition uses a stored auto
    rating, or the rater (if allowed and available). Returns notes.
    """
    from comping.vision import rate_listing, validate_rating

    notes: list[str] = []
    fn = rater
    if fn is None and rate and _has_api_key():
        fn = rate_listing
    for c in comps:
        if not c.comp_id or not has_source_id(c):
            continue
        key = listing_key(c)
        stored = store.get_rating(c.comp_id, key)
        if not (stored and stored.get("rating_status") in HUMAN_STATUSES):
            human = getattr(store, "get_human_rating", lambda _id: None)(c.comp_id)
            if human:
                stored = human
        if stored and stored.get("rating_status") in HUMAN_STATUSES:
            _apply_rating(c, stored)
            notes.append(f"{c.comp_id}: human-reviewed rating applied ({stored['rating_status']})")
            continue
        if c.condition is not None or not c.photo_paths:
            continue
        if stored and not (rate and fn is not None and needs_dated_read(c, stored)):
            _apply_rating(c, stored)
            continue
        if not rate:
            notes.append(f"{c.comp_id}: photo rating skipped (rating turned off)")
            continue
        if fn is None:
            notes.append(f"{c.comp_id}: photo rating skipped (no ANTHROPIC_API_KEY)")
            continue
        try:
            rating = validate_rating(fn(list(c.photo_paths), c.remarks))
        except Exception as e:  # a failed rating leaves condition unknown, never guessed
            notes.append(f"{c.comp_id}: photo rating failed ({type(e).__name__}: {e})")
            continue
        store.save_rating(c.comp_id, key, rating, rating_status="auto")
        _apply_rating(c, {"rating": rating, "rating_status": "auto"})
    return notes


def needs_dated_read(c, stored: Optional[dict]) -> bool:
    """Round 5: a saved photo rating made before the finish-datedness read
    (prompt v1) is redone once, but only for a listing whose words point to a
    dated house (condition_fallback.dated_words) for the same sale."""
    from comping.condition_fallback import dated_words, listing_speaks_for_sale
    r = (stored or {}).get("rating") or {}
    if not stored or "dated_level" in r or stored.get("rating_status") != "auto":
        return False
    if not c.remarks or not listing_speaks_for_sale(c.remarks_date, c.closing_date):
        return False
    return bool(dated_words(c.remarks))


def uses_fallback_ratings(comps: list[Comp], subject, eff, premises, *,
                          lenient: bool = False) -> bool:
    """True when a comp rated only from listing text or the assessor record
    (no photo or human rating) passes screening for a premise this run values,
    so it can enter the value: the run is then PROVISIONAL. A comp held back
    anyway (too old, wrong size, other screening) does not make it provisional,
    and neither do human ratings (owner knowledge or review)."""
    for p in premises:
        for c, st, _ in screen(comps, subject, p, eff, lenient=lenient):
            if st == "used" and c.rating_status in FALLBACK_STATUSES:
                return True
    return False


def apply_condition_fallbacks(comps: list[Comp], fallbacks: dict) -> dict:
    """Give comps with no condition (no photo rating, none stored) the deal's
    low-confidence fallback rating (comping.condition_fallback). Returns
    {comp_id: fallback} for the comps it was applied to."""
    used = {}
    for c in comps:
        f = fallbacks.get(c.comp_id)
        if c.condition is not None or not isinstance(f, dict) or not f.get("condition"):
            continue
        if f.get("condition") not in CONDITIONS:
            continue
        c.condition = f["condition"]
        c.condition_confidence = "inferred_weak"
        c.rating_status = f.get("source") if f.get("source") in FALLBACK_STATUSES else "assessor_prior"
        used[c.comp_id] = f
    return used


# ------------------------------------------------------------------ best effort

# Built-in condition steps, percent of the comp's time-adjusted price, used
# only in best-effort mode when this market's own sales cannot measure the step
# (KB 9.8: C4->C3 is smaller than C5->C4; a C5 to C2/C3 flip spread of about
# 30% in total). Judgment values, not measured: every use is flagged, caps the
# grade and widens the range by half the amount applied.
DEFAULT_CONDITION_STEP_PCT = {"cond:C6->C5": 20.0, "cond:C5->C4": 15.0, "cond:C4->C3": 8.0,
                              "cond:C3->C2": 7.0, "cond:C2->C1": 4.0}
ASSUMED_CONDITION = "C4"       # KB 9.8: most "original but clean" homes
BEST_EFFORT_MIN_COMPS = 1
PROPERTY_LINES = ("gla", "bath_full", "bath_half", "bsmt_finish", "garage_stall")


def _rates(deal: dict, eff: date, **kw):
    """build_rate_table, plus the built-in condition steps for any step with
    no measured or sheet rate when the deal runs in best-effort mode."""
    rt, info = build_rate_table(deal, eff, **kw)
    if deal.get("best_effort"):
        have = {r.line for r in rt.rates}
        steps = ((info.get("lines") or {}).setdefault("condition", {})).setdefault("steps", {})
        for line, pct in DEFAULT_CONDITION_STEP_PCT.items():
            if line not in have:
                rt.rates.append(Rate(line=line, value=pct, unit="pct", source="default",
                                     level="local", is_fallback=False,
                                     basis="built-in typical step (not measured in this market)"))
                steps[line] = "default"
        _default_feature_rates(deal, rt, info)
        _steady_time_rate(rt, info)
    return rt, info


def _steady_time_rate(rt, info: dict) -> None:
    """Best effort: replace the on/off time rate with the measured trend
    shrunk toward flat by its own uncertainty (compute.rates.steady_trend)."""
    from comping.compute.rates import steady_trend
    tinfo = info.get("time") or {}
    tt = tinfo.get("trend")
    cur = rt.get("time")
    if not isinstance(tt, dict) or cur is None or cur.source != "derived":
        return
    v = steady_trend(tt)
    if v is None:
        return
    raw, se = tt.get("raw_rate_pct_per_month", tt.get("rate_pct_per_month")), tt.get("std_err")
    cur.value = round(v, 4)
    cur.basis = (f"area trend {raw:+.2f}%/mo measured to within about {se:.2f}; counted as "
                 f"{v:+.2f}%/mo after allowing for that uncertainty (n={tt.get('n')})")
    tinfo["method"] = "trend weighted by how well it is measured"
    tinfo["steady_rate"] = v


# Typical worth of a feature when this market's own sales cannot measure it
# (best effort only). Percent of the area's price level for countable
# features; finished basement and size as a share of the per-sq-ft figures.
# Judgment values: every use is flagged, caps the grade and widens the range.
DEFAULT_FEATURE_PCT = {"bath_full": 3.0, "bath_half": 1.5, "garage_stall": 3.0}
DEFAULT_GLA_SHARE_OF_PPSF = 0.35      # an extra sq ft is worth well under the average $/sf
DEFAULT_BSMT_SHARE_OF_GLA = 0.5       # finished basement at about half the above-ground rate


def _default_feature_rates(deal: dict, rt, info: dict) -> None:
    from comping.compute.rates import LOT_TYPICAL_ELASTICITY
    from comping.pipeline.rates_gate import dollar_unit
    have = {r.line for r in rt.rates}
    if "lot" not in have:
        rt.rates.append(Rate(line="lot", value=LOT_TYPICAL_ELASTICITY, unit="elasticity",
                             source="default", level="local", is_fallback=False,
                             basis=f"doubling the lot adds about "
                                   f"{(2 ** LOT_TYPICAL_ELASTICITY - 1) * 100:.1f}% "
                                   "(typical figure, not measured in this market)"))
        info.setdefault("lines", {}).setdefault("lot", {})["source"] = "default"
    from comping.compute.rates import STYLE_TYPICAL
    from comping.style import LABEL
    for k, v in STYLE_TYPICAL.items():
        if k != "ranch" and f"style:{k}" not in have:
            rt.rates.append(Rate(line=f"style:{k}", value=v, unit="log_vs_ranch",
                                 source="default", level="local", is_fallback=False,
                                 basis=f"{LABEL[k]} about {(math.exp(v) - 1) * 100:+.0f}% against "
                                       "a ranch of the same above-ground size (typical figure, "
                                       "not measured in this market)"))
    if all(l in have for l in PROPERTY_LINES):
        return
    level = (info.get("price_level") or {}).get("price_level")
    ppsf = (info.get("features") or {}).get("median_ppsf")
    cands = [c for c in deal.get("candidates") or [] if isinstance(c, dict) and c.get("sale_price")]
    if not level and cands:
        level = statistics.median(float(c["sale_price"]) for c in cands)
    if not ppsf:
        pp = [float(c["sale_price"]) / float(g) for c in cands
              if (g := (c.get("characteristics") or {}).get("gla_sf"))
              and (c.get("characteristics") or {}).get("gla_basis") != "total"]
        ppsf = statistics.median(pp) if pp else None
    lines = info.setdefault("lines", {})

    def add(line: str, value: float, basis: str) -> None:
        rt.rates.append(Rate(line=line, value=float(value), unit=dollar_unit(line),
                             source="default", level="local", is_fallback=False,
                             basis=basis + " (typical figure, not measured in this market)"))
        lines.setdefault(line, {})["source"] = "default"

    if "gla" not in have and ppsf:
        add("gla", DEFAULT_GLA_SHARE_OF_PPSF * ppsf,
            f"{DEFAULT_GLA_SHARE_OF_PPSF:.0%} of the area's median ${ppsf:,.0f} a sq ft")
    gla = rt.get("gla")
    if "bsmt_finish" not in have and gla is not None:
        add("bsmt_finish", DEFAULT_BSMT_SHARE_OF_GLA * float(gla.value),
            f"{DEFAULT_BSMT_SHARE_OF_GLA:.0%} of the above-ground rate of ${float(gla.value):,.0f} a sq ft")
    if level:
        for line, pct in DEFAULT_FEATURE_PCT.items():
            if line not in have:
                add(line, level * pct / 100.0, f"{pct:g}% of the area price level ${level:,.0f}")


BSMT_FACT = "bsmt_finished_sf"
BSMT_READ_PREFIX = "bsmt:"


def stored_basement_read(store, c: Comp) -> Optional[dict]:
    """A saved photo read of the comp's lower level: the basement part of its
    photo rating, or a separate low-cost basement-only read."""
    from comping.pipeline.basement import photo_read
    key = listing_key(c)
    r = store.get_rating(c.comp_id, key)
    if r and photo_read(r.get("rating")):
        return r["rating"]
    b = store.get_rating(c.comp_id, BSMT_READ_PREFIX + key)
    return b["rating"] if b else None


def apply_basements(comps: list[Comp], store, record: dict, *, best_effort: bool,
                    typical: Optional[dict] = None) -> dict:
    """Finished basement figure and source for every comp (comping.pipeline.
    basement.infer). `record` holds each comp's figure as the records gave it,
    so this can be applied again after new photo reads. The owner's own figure
    wins in every mode; the rest is best effort only."""
    from comping.pipeline.basement import infer, infer_garage
    out = {}
    for c in comps:
        if c.characteristics is None or not c.comp_id:
            continue
        c.characteristics.bsmt_finished_sf = record.get(c.comp_id)
        own = store.get_comp_fact(c.comp_id, BSMT_FACT) if hasattr(store, "get_comp_fact") else None
        sf = None
        if own:
            try:
                sf = float(own["value"])
            except (TypeError, ValueError):
                sf = None
        out[c.comp_id] = infer(c, owner_sf=sf, photos=stored_basement_read(store, c),
                               best_effort=best_effort, typical=typical)
        infer_garage(c, typical, best_effort=best_effort)
    return out


def read_basements(comps: list[Comp], store, fn) -> dict:
    """One low-cost photo look at the lower level for each comp given; saved so
    it is never paid for twice. Returns {"calls", "cost_usd", "failed"}."""
    from comping.vision.rater import usage_cost
    calls, cost, failed = 0, 0.0, []
    for c in comps:
        try:
            r = fn(list(c.photo_paths))
        except Exception as e:      # a failed read leaves the basement unknown
            failed.append(f"{c.comp_id}: {type(e).__name__}")
            continue
        calls += 1
        if r.get("usage") and r.get("model"):
            cost += usage_cost(r["model"], r["usage"]) or 0.0
        store.save_rating(c.comp_id, BSMT_READ_PREFIX + listing_key(c), r,
                          prompt_version="basement-v1", model=r.get("model"),
                          rating_status="auto")
    return {"calls": calls, "cost_usd": round(cost, 4), "failed": failed}


def basement_notes(srcs: dict, comps: list[Comp]) -> list[str]:
    by = {c.comp_id: (c.address or c.comp_id).split(",")[0] for c in comps}
    groups: dict = {}
    for cid, s in srcs.items():
        if s.get("basis") in ("stated", "listing", "photos", "estimate", "owner", "assumed"):
            groups.setdefault(s["basis"], []).append(f"{by.get(cid, cid)} ({s['note']})")
    label = {"owner": "your figure", "stated": "size stated in the listing",
             "listing": "the listing says there is no finished basement",
             "photos": "the photos show no finished basement",
             "estimate": "estimated (less weight, wider range)",
             "assumed": "not on record, assumed typical for the area (less weight)"}
    return [f"finished basement, {label[k]}: " + "; ".join(v) for k, v in groups.items()]


def assumed_features_line(used: list[Comp], rows: Optional[list] = None) -> Optional[str]:
    """One plain line naming the used comps whose basement or garage is not on
    record and was taken as typical for the area (the basement only where it
    was adjusted: on total finished size it is inside the size)."""
    parts = []
    tot = {r.comp_id for r in rows or [] if getattr(r, "size_basis", None) == sizes.TOTAL}
    for c in used:
        bits = []
        bs, gs = c.bsmt_source or {}, c.garage_source or {}
        if bs.get("basis") == "assumed" and c.comp_id not in tot:
            bits.append("no finished basement" if not bs.get("sf")
                        else f"about {bs['sf']:,.0f} sq ft finished basement")
        if gs.get("basis") == "assumed":
            bits.append(f"{gs['stalls']}-car garage")
        if bits:
            parts.append(f"{(c.address or c.comp_id).split(',')[0]} ({', '.join(bits)})")
    if not parts:
        return None
    return ("Not on record, so assumed typical for the area and adjusted against this "
            "house's real figures, with less weight: " + "; ".join(parts))


def assume_conditions(comps: list[Comp]) -> list[str]:
    """Best effort: a comp with no condition evidence at all is taken as
    typical (C4) so it can still be compared; it gets half weight."""
    out = []
    for c in comps:
        if c.condition is None:
            c.condition = ASSUMED_CONDITION
            c.condition_confidence = "none"
            c.rating_status = "assumed_typical"
            out.append(c.comp_id)
    return out


# ------------------------------------------------------------------ one premise

def _fail(premise: str, reasons: list[str], **extra) -> dict:
    d = {"premise": premise, "ok": False, "reasons": list(reasons), "flags": [],
         "notes": [], "screen": {}, "scores": {}, "used": [], "rows": [],
         "rates": None, "rate_info": None, "recon": None, "grade": None,
         "grade_before_caps": None, "grade_reasons": [], "tests": {},
         "condition_range": None}
    d.update(extra)
    return d


OLD_COMPS_SHRUNK_TIME = True    # round 5: comps over 12 months get the shrunk trend
OLD_COMP_MONTHS = 12.0
OLD_COMP_MIN_RATE = 0.05        # %/mo: a shrunk trend below this is no adjustment
OLD_UNADJ_BAND = 0.10           # range at least +/-10% when an old comp stays unadjusted


def old_comp_rates(rt, info: dict):
    """A copy of the rate table whose time rate is the shrunk area trend, for
    comps older than 12 months when the main time rate is flat (trend not
    significant) and no index series is supplied; None when not needed."""
    if not OLD_COMPS_SHRUNK_TIME or info.get("time_series") is not None:
        return None
    t = rt.get("time")
    if t is None or float(t.value) != 0.0:
        return None
    sr = (info.get("time") or {}).get("shrunk_rate_pct_per_month")
    if sr is None or abs(sr) < OLD_COMP_MIN_RATE:
        return None
    tr = (info.get("time") or {}).get("trend") or {}
    new = Rate(line="time", value=float(sr), unit="pct_per_month", source="derived",
               level="local", n=tr.get("n"), method=tr.get("method"),
               basis=(f"area trend {tr.get('rate_pct_per_month')}%/mo shrunk toward flat by "
                      f"its precision (x{(info.get('time') or {}).get('shrink_factor')}): "
                      f"{sr}%/mo, applied only to sales over {OLD_COMP_MONTHS:g} months old"),
               is_fallback=False)
    return RateTable(rates=[new if r.line == "time" else r for r in rt.rates],
                     gla_threshold_sf=rt.gla_threshold_sf, time_round_to=rt.time_round_to)


def value_premise(premise: str, subject: Subject, comps: list[Comp], eff: date,
                  deal: dict, area_sales: list[dict], trend: Optional[dict], *,
                  has_scope: bool, interior_seen: bool, market_flag: bool,
                  provisional: bool = False) -> dict:
    """Gates 5-9 for one premise: screen, rank, rates, grid, tests, reconcile.

    provisional (some comp conditions come from the no-photo fallback): property
    lines with no usable rate are left unadjusted (listed per comp) and ranking
    prefers comps that match on them; a comp whose condition differs from the
    subject's needs a supported condition step rate or it stays support only;
    the grade is capped at C, the range widened to at least +/-8%, and each
    unadjusted line with a market estimate gets a with/without sensitivity."""
    res = _fail(premise, [])
    be = bool(deal.get("best_effort"))
    min_comps = BEST_EFFORT_MIN_COMPS if be else MIN_COMPS
    widen_age = (deal.get("_widened") or {}).get("months") if be else None
    screened = screen(comps, subject, premise, eff, lenient=be,
                      support_age_months=max(12, widen_age or 12))
    status = {c.comp_id: {"status": s, "reason": r} for c, s, r in screened}
    eligible = [c for c, s, _ in screened if s == "used"]
    unadj: frozenset = frozenset()
    if be:
        rt0, info0 = _rates(deal, eff, max_months=12, area_sales=area_sales, trend=trend,
                            subject_gla=sizes.above(subject.valued_characteristics(premise)))
        unadj = frozenset(l for l in PROPERTY_LINES if rt0.get(l) is None)
        res["unadjusted_lines"] = sorted(unadj)
        res["unadjusted_estimates"] = {l: (info0.get("lines") or {}).get(l) or {} for l in unadj}
    elif provisional:
        rt0, info0 = _rates(deal, eff, max_months=12, area_sales=area_sales,
                                      trend=trend,
                                      subject_gla=sizes.above(subject.valued_characteristics(premise)))
        unadj = frozenset(l for l in ("bath_full", "bath_half", "bsmt_finish", "garage_stall")
                          if rt0.get(l) is None)
        res["unadjusted_lines"] = sorted(unadj)
        res["unadjusted_estimates"] = {l: (info0.get("lines") or {}).get(l) or {} for l in unadj}
        sc = subject.valued_condition(premise)
        keep = []
        for c in eligible:
            steps, _ = _condition_steps(c.condition, sc) if (c.condition and sc) else ([], 0)
            gone = [st for st in steps if rt0.get(st) is None]
            if gone:
                status[c.comp_id] = {"status": "support_only", "reason":
                                     f"condition {c.condition} differs from the subject's {sc} "
                                     f"and there is no supported rate for {', '.join(gone)} "
                                     "(a provisional run does not invent one)"}
            else:
                keep.append(c)
        eligible = keep
    # attachment: other-type comps enter the value only with a measured rate
    sa = subject.valued_characteristics(premise).attachment
    others = [c for c in eligible if attachment_mismatch(c, subject, premise)]
    if sa in ("detached", "zero_lot_line") and others:
        rt_a = rt0 if (provisional or be) else _rates(
            deal, eff, max_months=12, area_sales=area_sales, trend=trend,
            subject_gla=sizes.above(subject.valued_characteristics(premise)))[0]
        same_n = len(eligible) - len(others)
        if rt_a.get("attached") is None and be and same_n < min_comps:
            res["flags"].append(
                f"no sale of the same kind of home qualified, so {len(others)} sale(s) of the "
                "other kind are used without an adjustment for that difference")
        elif rt_a.get("attached") is None:
            for c in others:
                status[c.comp_id] = {"status": "support_only", "reason":
                                     f"attachment {c.characteristics.attachment} differs from "
                                     f"the subject's {sa} and there is no measured attachment "
                                     "rate: shown as context, not blended into the value"}
            ids = {c.comp_id for c in others}
            eligible = [c for c in eligible if c.comp_id not in ids]
            res["notes"].append(f"{len(others)} {('detached' if sa == 'zero_lot_line' else 'zero-lot-line')} "
                                f"comp(s) kept as context only: no measured attachment rate")
    from comping.pipeline.rank import neighborhood_parts
    for c in eligible:
        c.neighborhood = neighborhood_parts(c, subject, premise)
    from comping.pipeline.rank import local_first
    eligible, far, lnote = local_first(eligible, subject, MIN_COMPS)
    if lnote:
        res["notes"].append(lnote)
        for c in far:
            status[c.comp_id] = {"status": "support_only",
                                 "reason": "outside the subject's town and plat while enough "
                                           "local comps exist"}
    ranked = rank(eligible, subject, premise, eff, unadj)
    res["scores"] = {c.comp_id: s for c, s in ranked}
    res["score_parts"] = {c.comp_id: score_comp(c, subject, premise, eff, unadj)[1]
                          for c, _ in ranked}
    used, sel_notes = select_used(ranked, subject, premise, min_n=MIN_COMPS)
    if be and len(used) < MIN_COMPS:
        used = [c for c, _ in ranked]
    res["notes"].extend(sel_notes)
    res["n_used"] = len(used)
    used_ids = {c.comp_id for c in used}
    for c, s in ranked:
        if c.comp_id not in used_ids:
            status[c.comp_id] = {"status": "support_only",
                                 "reason": f"ranked below the selected comps (score {s:g})"}
    res["screen"] = status
    if len(used) < min_comps and subject.valued_characteristics(premise).attachment == "condo":
        res["reasons"].append(condo_stop_reason(comps, status))
        return res
    if len(used) < min_comps:
        res["reasons"].append(
            f"R1 only {len(used)} comp(s) survive screening for the {premise} premise "
            f"(need {MIN_COMPS} verified closed comps <= 12 months); widen the search "
            "or review the support-only list")
        return res

    # gates 6-7: rates and grid; drop comps with gross > 40% (KB 10.1) and redo
    while True:
        ages = [months_between(_contract(c), eff) for c in used]
        rt, info = _rates(deal, eff, max_months=max(ages), area_sales=area_sales,
                                    trend=trend,
                                    subject_gla=sizes.above(subject.valued_characteristics(premise)))
        rows, errors = [], []
        rt_old = old_comp_rates(rt, info)
        for c in used:
            try:
                old = rt_old is not None and months_between(_contract(c), eff) > OLD_COMP_MONTHS
                rows.append(build_row(c, subject, premise, eff, rt_old if old else rt,
                                      time_series=info["time_series"], skip_lines=unadj))
            except ValueError as e:
                errors.append(f"cannot compute comp {c.comp_id}: {e}")
        res["rates"], res["rate_info"] = rt, info
        if errors:
            res["reasons"].extend(errors)
            return res
        over = [cid for cid, f in gross_flags(rows).items() if f and f.startswith(">40%")]
        if be and over and len(used) - len(over) < min(MIN_COMPS, len(used)):
            res["flags"].append(f"{len(over)} comp(s) needed adjustments over 40% of price and "
                                "were kept because too few other sales qualified")
            over = []
        if not over:
            break
        for cid in over:
            status[cid] = {"status": "support_only",
                           "reason": "R8 gross adjustment > 40%: support only (KB 10.1)"}
        used = [c for c in used if c.comp_id not in over]
        if len(used) < min_comps:
            res["reasons"].append(
                f"R1 only {len(used)} comp(s) left after removing comps with gross "
                f"adjustments > 40% ({', '.join(over)})")
            return res
    for c in used:
        status[c.comp_id] = {"status": "used", "reason": None}
    res["used"] = used
    res["rows"] = rows
    on_tot = [c for c, r in zip(used, rows) if r.size_basis == sizes.TOTAL]
    if on_tot:
        res["size_on_totals"] = [c.comp_id for c in on_tot]
        res["flags"].append(
            f"{len(on_tot)} comp(s) compared on total finished size (above-ground size not "
            "on record, or a bi-level or split level, which keeps living area in the lower "
            "level): "
            + ", ".join(f"{c.address.split(',')[0]} ({sizes.describe(c.characteristics)})"
                        for c in on_tot)
            + "; this house is compared at its above-ground size plus finished basement, "
            "and their finished basement is inside that size, so it is not adjusted "
            "separately (slightly less weight)")
    old_unadj = False
    for r in rows:
        if (r.months or 0) > 12 and not any(gl.line == "time" for gl in r.lines):
            old_unadj = True
            res["flags"].append(
                f"comp {r.comp_id}: contract {r.months:.1f} months old (same-type window "
                "widened to 24 months, subject type rare); not time-adjusted (no market "
                "trend could be measured), less weight and a wider range")
        elif (r.months or 0) > 12 and rt_old is not None:
            res["flags"].append(
                f"comp {r.comp_id}: contract {r.months:.1f} months old, adjusted for time at "
                f"the area trend shrunk toward flat ({rt_old.get('time').value:g}%/mo)")
    res["old_unadjusted"] = old_unadj
    att_unadj = {r.comp_id: [u for u in r.unadjusted if u.startswith("attached")]
                 for r in rows}
    att_unadj = {k: v for k, v in att_unadj.items() if v}
    if att_unadj:
        L = (info.get("lines") or {}).get("attached") or {}
        res["attachment_unadjusted"] = att_unadj
        res["flags"].append(
            f"attachment: {len(att_unadj)} used comp(s) differ from the subject on zero lot line "
            f"vs detached and are not adjusted (no measured rate: "
            f"{L.get('why_not_derived') or 'not derived'}); grade capped at C")

    missing: dict[str, list[str]] = {}
    for r in rows:
        for m in r.missing_rates:
            missing.setdefault(m, []).append(r.comp_id)
    if be:
        if "time" in missing:
            res["flags"].append("no market trend could be measured, so older sales are not "
                                "adjusted for time")
            missing = {m: v for m, v in missing.items() if m != "time"}
        gaps = {m: v for m, v in missing.items()
                if m.startswith("data:") and m[5:] in PROPERTY_LINES and m != "data:gla"}
        if gaps:
            res["data_unadjusted"] = {m[5:]: v for m, v in gaps.items()}
            res["flags"].append("not adjusted because a record does not show it: " + "; ".join(
                f"{m[5:]} ({len(v)} comp(s))" for m, v in sorted(gaps.items())))
            missing = {m: v for m, v in missing.items() if m not in gaps}
    if missing:
        for line in sorted(missing):
            who = ", ".join(missing[line])
            if line == "time":
                res["reasons"].append(
                    "cannot compute: missing rate 'time' (no time_series and no area_sales "
                    f"to analyse the market trend, KB 14.8 gate 3); comps {who}")
            elif line.startswith("data:"):
                res["reasons"].append(
                    f"cannot compute: missing data for line '{line[5:]}' on the subject or "
                    f"comp(s) {who}")
            else:
                key = "condition" if line.startswith("cond:") else line
                why = ((info.get("lines") or {}).get(key) or {}).get("why_not_derived")
                res["reasons"].append(
                    f"cannot compute: missing rate '{line}' (no derived rate"
                    + (f": {why}" if why else "")
                    + f"; and no starter sheet value) needed by comp(s) {who}")
        return res

    # gate 8: tests
    tight = tightening_test([r.sale_price for r in rows], [r.adjusted for r in rows])
    gflags = gross_flags(rows)
    br = bracketing(used, subject, premise)
    tests = {"tightening": tight, "gross_flags": gflags, "bracketing": br}
    for cid, f in gflags.items():
        if f:
            res["flags"].append(f"R8 comp {cid} gross adjustment {f}")
    unbracketed = [f for f, v in br.items() if v["n_known"] and not v["bracketed"]]
    if unbracketed:
        res["flags"].append("KB 6.4 not bracketed on: " + ", ".join(unbracketed))
    adj = sorted(r.adjusted for r in rows)
    med = statistics.median(adj)
    if med > 0 and (adj[-1] - adj[0]) / 2 / med > 0.10:
        res["flags"].append("R9 adjusted range wider than +/-10% of the median")
    used_lines = used_rate_lines(rows)
    if rt.get("time") is not None:
        used_lines.add("time")
    if "gla" in used_lines:
        g = rt.get("gla").value
        tests["sensitivity_gla"] = sensitivity(
            used, subject, premise, eff, rt, "gla", [g * 0.5, g, g * 1.5],
            time_series=info["time_series"])
    res["tests"] = tests
    res["used_lines"] = sorted(used_lines)
    # A set that was already tight before adjusting can widen by a hair without
    # anything being wrong. Stop only when the adjusted spread is material:
    # half-range above 3% of the median adjusted price (the grade-A band, KB 10.3).
    _adj = sorted(r.adjusted for r in rows)
    _med = _adj[len(_adj) // 2] if len(_adj) % 2 else (_adj[len(_adj) // 2 - 1] + _adj[len(_adj) // 2]) / 2
    _material = _med > 0 and (tight["adj_range"] / 2.0 / _med) > 0.03
    if tight["widened"] and not _material:
        res.setdefault("notes", []).append(
            f"gate 8: adjusted range {tight['adj_range']:,.0f} is slightly wider than the "
            f"unadjusted range {tight['unadj_range']:,.0f}, but both are within 3% of the median; "
            "no stop")
    if tight["widened"] and _material and be:
        res["flags"].append(
            f"the comps disagree more after adjusting (spread {tight['adj_range']:,.0f}) than "
            f"before ({tight['unadj_range']:,.0f}), so the adjustments are doing little here; "
            "confidence lowered")
        res["widened"] = True
    elif tight["widened"] and _material:
        res["reasons"].append(
            f"gate 8: adjusted range {tight['adj_range']:,.0f} is wider than the unadjusted "
            f"range {tight['unadj_range']:,.0f}; investigate rates and comps (KB 8.5, 10.5 #6)")
        return res

    # gate 9: reconcile and grade
    recon = reconcile(rows, used)
    g0, why0 = base_grade(rows, used, recon, eff)
    g1, why1 = apply_caps(g0, rt, used, premise, subject_interior_seen=interior_seen,
                          has_scope=has_scope, market_thin_or_fast=market_flag,
                          used_lines=used_lines)
    if res.get("attachment_unadjusted"):
        change = GRADES.index(g1) < GRADES.index("C")
        g1 = "C" if change else g1
        why1 = why1 + ["attachment difference left unadjusted (no measured attached rate): "
                       "cap C" + ("" if change else " (no change)")]
    if be:
        _sv = subject.valued_characteristics(premise)
        wide = [c for c in used
                if (lambda s_, c_: s_ and c_ and abs(c_ - s_) / s_ > GLA_BAND)(
                    *sizes.pair(_sv, c.characteristics)[:2])]
        if wide:
            res["size_widened"] = [c.comp_id for c in wide]
            res["flags"].append(
                (f"{len(wide)} sales of the same kind of home differ" if len(wide) > 1 else
                 "1 sale of the same kind of home differs")
                + " in size by more than 25% and "
                + ("were" if len(wide) > 1 else "was")
                + " used with a size adjustment because too few closer matches sold: "
                + ", ".join(f"{c.address.split(',')[0]} ({c.characteristics.gla_sf:,.0f} sq ft)"
                            for c in wide))
        if premise == "as_is" and deal.get("_assumed_subject_condition"):
            res["assumed_subject_condition"] = subject.condition
        g1, why_be = _best_effort_grade(g1, res, rows, used, rt, recon)
        why1 = why1 + why_be
    if be and deal.get("_widened") and any(c.from_reserve for c in used):
        change = GRADES.index(g1) < GRADES.index("C")
        g1 = "C" if change else g1
        why1 = why1 + ["wider search: sales from the saved area pull were used: cap C"
                       + ("" if change else " (no change)")]
        recon.range_low = min(recon.range_low, round(recon.point * (1 - WIDENED_BAND), -3))
        recon.range_high = max(recon.range_high, round(recon.point * (1 + WIDENED_BAND), -3))
    if provisional:
        if GRADES.index(g1) < GRADES.index("C"):
            g1 = "C"
        srcs = sorted({c.rating_status for c in used
                       if c.rating_status in ("listing_text", "assessor_prior")})
        src_txt = " and ".join({"listing_text": "listing text",
                                "assessor_prior": "the assessor card"}[x] for x in srcs) \
            or "listing text"
        why1 = why1 + [f"PROVISIONAL: comp conditions from {src_txt} (no photo ratings); "
                       "grade capped at C"]
        lo, hi = recon.range_low, recon.range_high
        recon.range_low = min(lo, round(recon.point * (1 - PROVISIONAL_BAND), -3))
        recon.range_high = max(hi, round(recon.point * (1 + PROVISIONAL_BAND), -3))
        res["sensitivity_unadjusted"] = _unadjusted_sensitivity(
            used, subject, premise, eff, rt, info, recon, res.get("unadjusted_estimates") or {})
        res["unadjusted"] = {r.comp_id: r.unadjusted for r in rows if r.unadjusted}
    if HONESTY:
        from comping.compute.honesty import OUTSIDE_BAND, honesty_caps
        hcap, hwhy, hflags, hwide = honesty_caps(
            subject.valued_characteristics(premise), used, recon.weights,
            adjusted={r.comp_id: r.adjusted for r in rows},
            condition_conflict=deal.get("subject_condition_conflict"),
            fact_sources=deal.get("subject_fact_sources"))
        if hcap:
            before = g1
            g1 = GRADES[max(GRADES.index(g1), GRADES.index(hcap))]
            why1 = why1 + [w + ("" if g1 != before else " (no change)") for w in hwhy]
        res["flags"].extend(hflags)
        if hwide:
            recon.range_low = min(recon.range_low, round(recon.point * (1 - OUTSIDE_BAND), -3))
            recon.range_high = max(recon.range_high, round(recon.point * (1 + OUTSIDE_BAND), -3))
    if res.get("old_unadjusted") and OLD_COMPS_SHRUNK_TIME:
        recon.range_low = min(recon.range_low, round(recon.point * (1 - OLD_UNADJ_BAND), -3))
        recon.range_high = max(recon.range_high, round(recon.point * (1 + OLD_UNADJ_BAND), -3))
    recon.grade_before_caps, recon.grade, recon.grade_reasons = g0, g1, why0 + why1
    res.update(recon=recon, grade=g1, grade_before_caps=g0, grade_reasons=why0 + why1,
               ok=True)
    return res


PROVISIONAL_BAND = 0.08
WIDEN_STEPS = ((12, 0.25), (18, 0.25), (24, 0.35))   # months, size band
RESERVE_MAX = 30                                       # reserve sales screened at most
EVIDENCE_LABEL = True  # round 5: High/Fair/Low from the evidence (comping.compute.confidence)
HONESTY = True        # round 4 grade-honesty caps (comping.compute.honesty)
WIDENED_BAND = 0.10                                    # range at least +/-10% when widened


def widened_line(n_close: int, used: list[Comp], eff: date) -> str:
    """The plain line under the value when the search was widened."""
    ages = [months_between(_contract(c), eff) for c in used if _contract(c)]
    dists = [c.distance_mi for c in used if c.distance_mi is not None]
    head = ("No close sales qualified" if n_close == 0 else
            f"Only {n_close} close sale{'s' if n_close != 1 else ''} qualified")
    what = []
    if ages:
        what.append(f"up to {max(ages):.0f} months old")
    if dists:
        what.append(f"up to {max(dists):.1f} miles away")
    return (head + ", so the search was widened: sales " + " and ".join(what)
            + " were used, with less weight on the farther and older ones")


SANITY_GAP = 0.20          # a value more than 20% from what a check implies fails it
SANITY_WARN = 0.10         # 10-20% away: a warning line, no grade cap


def _gap_text(gap: float, what: str) -> str:
    return f"This is {abs(gap) * 100:.0f}% {'above' if gap > 0 else 'below'} {what}"


def sanity_checks(point: float, subject: Subject, comps: list[Comp], res: dict, deal: dict,
                  eff: date, premise: str) -> list[dict]:
    """Checks every valued run gets, each {name, implied, gap_pct, n, failed, text}:
    PropStream's estimate for the subject (as-is only: it knows nothing of a
    rehab), recent sales in the subject's own building (time-adjusted median),
    and the median price per sq ft of same-kind sales near it times its size
    (sales in the subject's own condition when that is known).
    A check fails when the value is more than 20% away from what it implies."""
    out: list[dict] = []
    est = (deal.get("subject_estimate") or {}).get("value")
    if est and premise == "as_is" and point:
        gap = (point - float(est)) / float(est)
        out.append({"name": "estimate", "implied": float(est), "gap_pct": round(gap * 100, 1),
                    "failed": abs(gap) > SANITY_GAP,
                    "warned": SANITY_WARN <= abs(gap) <= SANITY_GAP,
                    "text": _gap_text(gap, f"PropStream's estimate of ${float(est):,.0f}")})
    rt = res.get("rates")
    tr = rt.get("time") if rt is not None else None
    monthly = float(tr.value) / 100.0 if tr is not None and tr.unit == "pct_per_month" else 0.0
    sc = subject.valued_characteristics(premise)
    kind = sc.attachment

    def ok_sale(c: Comp) -> bool:
        return (c.sale_type == "arms_length" and c.sale_price and c.closing_date is not None
                and 0 <= months_between(c.closing_date, eff) <= 24)
    same_b = [c for c in comps if getattr(c, "same_building", False) and ok_sale(c)]
    if same_b and point:
        adj = [float(c.sale_price) * (1 + monthly * months_between(c.closing_date, eff))
               for c in same_b]
        med = statistics.median(adj)
        if premise == "as_is":
            gap = (point - med) / med
            out.append({"name": "same_building", "implied": round(med), "n": len(same_b),
                        "gap_pct": round(gap * 100, 1), "failed": abs(gap) > SANITY_GAP,
                    "warned": SANITY_WARN <= abs(gap) <= SANITY_GAP,
                        "text": _gap_text(gap, f"what {len(same_b)} recent sale(s) in the same "
                                               f"building suggest (${med:,.0f})")})
    kin = [c for c in comps if ok_sale(c) and sizes.pair(sc, c.characteristics)[1]
           and months_between(c.closing_date, eff) <= 12
           and ((kind == "condo") == (c.characteristics.attachment == "condo"))
           and (res.get("screen", {}).get(c.comp_id) or {}).get("status") in ("used", "support_only")]
    scond = subject.valued_condition(premise)
    if scond and not deal.get("_assumed_subject_condition"):
        kin = [c for c in kin if c.condition == scond]   # raw $/sf only means much like for like
    if len(kin) >= 3 and point and premise == "as_is":
        # each sale's $/sf on the same size basis as this house's (above ground
        # with above ground, total with total), times this house's size
        per = []
        for c in kin:
            s_sf, c_sf, _b = sizes.pair(sc, c.characteristics)
            per.append((float(c.sale_price) / c_sf, float(c.sale_price) / c_sf * s_sf))
        ppsf = statistics.median(p for p, _i in per)
        implied = statistics.median(i for _p, i in per)
        gap = (point - implied) / implied
        out.append({"name": "price_per_sf", "implied": round(implied), "n": len(kin),
                    "ppsf": round(ppsf), "gap_pct": round(gap * 100, 1),
                    "failed": abs(gap) > SANITY_GAP,
                    "warned": SANITY_WARN <= abs(gap) <= SANITY_GAP,
                    "text": _gap_text(gap, f"the median ${ppsf:,.0f} a sq ft of {len(kin)} "
                                           "nearby sales of the same kind (times this "
                                           "home's size)")})
    return out


def condo_stop_reason(comps: list[Comp], status: dict) -> str:
    """Plain words for a condo with too few condo comps. Houses never stand in."""
    condos = [c for c in comps if c.characteristics.attachment == "condo"]
    tail = (" Houses are not used as comps for a condo. Widen the search (a longer time "
            "window or a larger distance) to find more condo sales.")
    if not condos:
        return "No condo sales were found near this unit, so it cannot be valued." + tail
    why = {}
    for c in condos:
        r = (status.get(c.comp_id) or {}).get("reason") or ""
        key = ("size not on record" if "GLA unknown" in r else
               "too different in size" if r.startswith("R5 GLA") else
               "sold too long ago" if "months before" in r else
               "not a normal market sale" if ("R2" in r or "arm" in r) else
               r.split(";")[0][:60] or "held back")
        why[key] = why.get(key, 0) + 1
    detail = ", ".join(f"{n} {k}" for k, n in sorted(why.items(), key=lambda kv: -kv[1]))
    return (f"{len(condos)} condo sale(s) were found near this unit but none qualified "
            f"({detail}), so it cannot be valued." + tail)


def _best_effort_grade(g: str, res: dict, rows, used, rt, recon) -> tuple[str, list[str]]:
    """Honest confidence for a best-effort value: cap the grade and widen the
    range for each thing that was assumed rather than measured."""
    why: list[str] = []

    def cap(to: str, text: str) -> None:
        nonlocal g
        if GRADES.index(g) < GRADES.index(to):
            g = to
        why.append(f"{text}: cap {to}")

    band = 0.0
    w = recon.weights
    # built-in condition steps: half of what was applied is uncertainty
    default_steps = {r.line for r in rt.rates if r.source == "default"}
    applied = 0.0
    feat_applied, feat_lines = 0.0, set()
    for r in rows:
        for gl in r.lines:
            hit = default_steps & set(str(gl.rate_line or "").split("+"))
            if not hit:
                continue
            if gl.line == "condition":
                applied += w.get(r.comp_id, 0) * abs(gl.amount)
                res.setdefault("default_condition", []).append(r.comp_id)
            else:
                feat_applied += w.get(r.comp_id, 0) * abs(gl.amount)
                feat_lines.add(gl.line)
    if applied:
        cap("C", "finish-level difference adjusted with a built-in typical step, not one "
                 "measured from local sales")
        band = max(band, 0.5 * applied / recon.point if recon.point else 0)
    if feat_lines:
        res["default_features"] = sorted(feat_lines)
        cap("C", "typical figures, not measured here, used for " + ", ".join(sorted(feat_lines)))
        band = max(band, PROVISIONAL_BAND,
                   0.5 * (applied + feat_applied) / recon.point if recon.point else 0)
    assumed = [c.comp_id for c in used if c.rating_status == "assumed_typical"]
    weak = [c.comp_id for c in used if c.rating_status == "assessor_prior"]
    if assumed:
        res["assumed_condition"] = assumed
        cap("D" if len(assumed) * 2 > len(used) else "C",
            f"{len(assumed)} comp(s) have no condition evidence and were taken as typical")
        band = max(band, 0.10)
    if weak:
        cap("C", f"{len(weak)} comp(s) rated from the assessor record alone")
        band = max(band, PROVISIONAL_BAND)
    if len(used) < MIN_COMPS:
        cap("D", f"only {len(used)} comp(s) qualified (3 wanted)")
        band = max(band, 0.12)
    if res.get("widened"):
        cap("C", "adjusting did not bring the comps closer together")
        band = max(band, 0.10)
    if res.get("size_widened"):
        cap("C", f"{len(res['size_widened'])} comp(s) outside the usual size band")
        band = max(band, PROVISIONAL_BAND)
    if res.get("assumed_subject_condition"):
        cap("C", "this house's condition today is not known and was taken as typical")
        band = max(band, 0.10)
    if res.get("data_unadjusted") or res.get("unadjusted_lines"):
        cap("C", "some feature differences could not be adjusted")
        band = max(band, PROVISIONAL_BAND)
    if band:
        recon.range_low = min(recon.range_low, round(recon.point * (1 - band), -3))
        recon.range_high = max(recon.range_high, round(recon.point * (1 + band), -3))
    # estimated comp basements: what the estimate could be off by, at the
    # basement rate, weighted, is added to both ends of the range
    br = rt.get("bsmt_finish")
    est = [(c, (c.bsmt_source or {})) for c in used
           if (c.bsmt_source or {}).get("basis") == "estimate"]
    est = [(c, s) for c, s in est if any(gl.line == "bsmt_finish" for r in rows
                                         if r.comp_id == c.comp_id for gl in r.lines)]
    if est and br is not None:
        unc = sum(w.get(c.comp_id, 0) * ESTIMATE_SPREAD * float(s.get("sf") or 0)
                  * float(br.value) for c, s in est)
        res["basement_estimated"] = {c.comp_id: s.get("sf") for c, s in est}
        res["basement_uncertainty"] = round(unc)
        if unc >= 500:
            recon.range_low = round(recon.range_low - unc, -3)
            recon.range_high = round(recon.range_high + unc, -3)
        cap("C", f"{len(est)} comp(s) adjusted on an estimated finished basement "
                 f"(range widened by about ${unc:,.0f})")
    return g, why


def _unadjusted_sensitivity(used, subject, premise, eff, rt, info, recon, estimates) -> dict:
    """For each line left unadjusted that has a market estimate (t < 2): the
    point value with that estimate applied, same comps and weights."""
    from comping.pipeline.rates_gate import dollar_unit
    out = {}
    for line, est in sorted(estimates.items()):
        v = est.get("value_usd")
        if v is None:
            continue
        rt2 = RateTable(rates=list(rt.rates) + [Rate(line=line, value=float(v),
                                                     unit=dollar_unit(line), source="derived",
                                                     basis="sensitivity only (t < 2)")],
                        gla_threshold_sf=rt.gla_threshold_sf, time_round_to=rt.time_round_to)
        rows2 = [build_row(c, subject, premise, eff, rt2, time_series=info["time_series"])
                 for c in used]
        w = recon.weights
        val = sum(w.get(r.comp_id, 0) * r.adjusted for r in rows2)
        out[line] = {"rate_usd": v, "t_stat": est.get("t_stat"), "unit": dollar_unit(line),
                     "weighted_without": recon.weighted_value, "weighted_with": val,
                     "difference": val - recon.weighted_value,
                     "by_comp": {r.comp_id: r.adjusted for r in rows2}}
    return out


def value_as_is(subject: Subject, comps, eff, deal, area_sales, trend, *,
                interior_seen: bool, market_flag: bool, provisional: bool = False) -> dict:
    """As-is value; with the interior unseen and a condition range given, run
    both ends (R21), report the spread and keep the lower (conservative) value."""
    cond_range = deal.get("subject_condition_range")
    kw = dict(has_scope=True, interior_seen=interior_seen, market_flag=market_flag,
              provisional=provisional)
    if not interior_seen and cond_range:
        bad = [c for c in cond_range if c not in CONDITIONS]
        if bad or len(cond_range) != 2:
            return _fail("as_is", [f"R21 subject_condition_range {cond_range!r} must be two "
                                   "ratings C1-C6"])
        results = {}
        for cnd in cond_range:
            results[cnd] = value_premise("as_is", replace(subject, condition=cnd), comps,
                                         eff, deal, area_sales, trend, **kw)
        failed = [(c, r) for c, r in results.items() if not r["ok"]]
        if failed:
            cnd, r = failed[0]
            r["reasons"] = [f"R21 as-is at subject condition {cnd}: {x}" for x in r["reasons"]]
            return r
        points = {c: r["recon"].point for c, r in results.items()}
        chosen = min(points, key=lambda c: (points[c], c))
        out = results[chosen]
        out["condition_range"] = {
            "conditions": list(cond_range), "points": points,
            "spread": max(points.values()) - min(points.values()), "chosen": chosen,
            "note": "R21 subject interior not seen: both ends run; the lower value is reported"}
        return out
    if subject.condition is None:
        return _fail("as_is", ["subject as-is condition unknown (give subject.condition, or "
                               "interior_seen false with subject_condition_range)"])
    return value_premise("as_is", subject, comps, eff, deal, area_sales, trend, **kw)


# ------------------------------------------------------------------ output pieces

def _comp_rows(res: dict) -> list[dict]:
    if not res.get("rows"):
        return []
    by_id = {c.comp_id: c for c in res["used"]}
    recon = res.get("recon")
    out = []
    for r in res["rows"]:
        c = by_id[r.comp_id]
        out.append({
            "comp_id": c.comp_id, "address": c.address, "sale_price": r.sale_price,
            "contract_date": (_contract(c).isoformat() if _contract(c) else None),
            "contract_date_estimated": c.contract_date is None or c.contract_date_estimated,
            "months": r.months, "time_adjusted": r.time_adjusted, "adjusted": r.adjusted,
            "net": r.net, "gross": r.gross, "net_pct": r.net_pct, "gross_pct": r.gross_pct,
            "lines_adjusted": r.lines_adjusted,
            "lines": [gl.to_dict() for gl in r.lines],
            "weight": recon.weights.get(c.comp_id) if recon else None,
            "weight_reason": recon.weight_reasons.get(c.comp_id) if recon else None,
            "condition": c.condition, "condition_confidence": c.condition_confidence,
            "rating_status": c.rating_status, "condition_note": c.condition_note,
            "distance_mi": c.distance_mi,
            "concessions_usd": c.concessions_usd,
            "bsmt_finished_sf": c.characteristics.bsmt_finished_sf,
            "bsmt_source": c.bsmt_source,
            "gla_sf": c.characteristics.gla_sf, "gla_basis": c.characteristics.gla_basis,
            "size_basis": r.size_basis,
            "garage_stalls": c.characteristics.garage_stalls, "garage_source": c.garage_source,
        })
    return out


def _rates_used(res: dict) -> list[dict]:
    """Rates in the table, with ``used`` and, for derived property lines, the
    market percent effect they came from (pct, pct_unit, t_stat, check, ...)."""
    rt = res.get("rates")
    if rt is None:
        return []
    used = set(res.get("used_lines") or [])
    info = res.get("rate_info") or {}
    lines = info.get("lines") or {}
    pl = info.get("price_level") or {}
    out = []
    for r in rt.rates:
        d = dict(r.to_dict(), used=r.line in used)
        key = "condition" if r.line.startswith("cond:") else r.line
        lv = lines.get(key)
        if r.source == "derived" and lv:
            d["effect"] = {k: lv.get(k) for k in ("pct", "pct_unit", "pct_se", "elasticity",
                                                   "t_stat", "n", "weak_support", "check_pct",
                                                   "check_usd", "check_note")}
            d["effect"]["price_level"] = pl.get("price_level")
            d["effect"]["price_level_basis"] = pl.get("basis")
        out.append(d)
    return out


def _block(res: dict) -> Optional[dict]:
    if not res or not res.get("ok"):
        return None
    recon = res["recon"]
    rows = res["rows"]
    return {
        "point": recon.point, "low": recon.range_low, "high": recon.range_high,
        "weighted_value": recon.weighted_value, "grade": res["grade"],
        "grade_before_caps": res["grade_before_caps"], "grade_reasons": res["grade_reasons"],
        "n_comps": len(rows),
        "weights": [{"comp_id": cid, "weight": w, "reason": recon.weight_reasons.get(cid)}
                    for cid, w in recon.weights.items()],
        "unadjusted_range": [min(r.sale_price for r in rows), max(r.sale_price for r in rows)],
        "adjusted_range": [min(r.adjusted for r in rows), max(r.adjusted for r in rows)],
        "comps": _comp_rows(res), "rates_used": _rates_used(res),
        "flags": res["flags"], "condition_range": res.get("condition_range"),
    }


def _market_memo(area_sales: list[dict], actives: list[dict], eff: date,
                 trend: Optional[dict], deal: dict) -> dict:
    memo: dict = {"n_area_sales": len(area_sales),
                  "monthly": monthly_medians(area_sales) if area_sales else {},
                  "time_trend": trend,
                  "time_series_supplied": bool(deal.get("time_series")),
                  "n_actives": len(actives)}
    last12 = [s for s in area_sales
              if (d := _parse_date(s.get("date"))) and 0 <= months_between(d, eff) <= 12]
    if last12:
        per_month = len(last12) / 12.0
        memo["closed_per_month_12mo"] = per_month
        n_active = sum(1 for a in actives if (a.get("status") or "active") == "active")
        memo["months_of_inventory"] = (n_active / per_month) if actives else None
        memo["max_price_12mo"] = max(float(s["price"]) for s in last12 if s.get("price"))
    memo["market_thin_or_fast"] = bool(deal.get("market_thin_or_fast", False))
    return memo


def _cross_checks(main_point: Optional[float], premise: str, actives: list[dict],
                  market: dict, ceiling: Optional[float], deal: dict,
                  flags: list[str], assumptions: list[str]) -> dict:
    cc: dict = {}
    if actives:
        n_act = sum(1 for a in actives if (a.get("status") or "active") == "active")
        n_pend = sum(1 for a in actives if a.get("status") == "pending")
        txt = f"{n_act} active, {n_pend} pending"
        stale = [float(a["list_price"]) for a in actives
                 if a.get("list_price") and (a.get("dom") or 0) >= 30
                 and (a.get("status") or "active") == "active"]
        if main_point is not None and premise == "arv" and stale and main_point > max(stale):
            txt += (f"; ARV {main_point:,.0f} is above every active listing on market 30+ days "
                    f"(highest {max(stale):,.0f}): probably above market (KB 10.4)")
            flags.append("KB 10.4 ARV above every stale active listing")
        cc["actives_pendings"] = txt
    else:
        cc["actives_pendings"] = "no active or pending listings supplied"
    cc["neighborhood_ceiling"] = ceiling
    cc["area_max_price_12mo"] = market.get("max_price_12mo")
    avms = [float(x) for x in (deal.get("avms") or []) if x]
    if avms and main_point:
        gap = (main_point - statistics.median(avms)) / statistics.median(avms)
        cc["avm_gap_pct"] = gap
        if abs(gap) > 0.10:
            flags.append("R12")
            assumptions.append(f"R12 value differs from the AVM median by {gap * 100:.1f}%: "
                               "write the reason (condition, renovation, data error)")
    else:
        cc["avm_gap_pct"] = None
    hist = deal.get("subject_sales_history") or []
    cc["prior_subject_sales"] = (f"{len(hist)} prior sale(s) supplied; reconcile the gap"
                                 if hist else "none supplied")
    return cc


# ------------------------------------------------------------------ run_deal

def run_deal(deal: dict, store, *, rate: bool = True, rater: Optional[Rater] = None,
             basement_reader: Optional[Callable] = None) -> dict:
    """Run one deal through KB 14.8 gates 1-12. Returns the valuation output
    (KB 14.7 shape plus memo_markdown). Never raises for bad deal content."""
    deal = copy.deepcopy(deal)
    run_id = str(deal.get("run_id") or uuid.uuid4().hex)
    reasons: list[str] = []
    flags: list[str] = []
    assumptions: list[str] = []
    notes: list[str] = []
    sub_raw = deal.get("subject") if isinstance(deal.get("subject"), dict) else {}
    row: dict = {"run_id": run_id, "created_at": _now(),
                 "subject_address": sub_raw.get("address"), "purpose": deal.get("purpose"),
                 "premise": deal.get("premise"), "effective_date": None,
                 "subject": None, "market_memo": None, "rates_used": None, "grid": None,
                 "tests": None, "output": None, "confidence": None, "status": "running",
                 "escalation_reasons": [], "reviewer_notes": None,
                 "code_version": code_version()}
    store.save_run(row)
    out: dict = {"run_id": run_id, "status": "running",
                 "subject_address": sub_raw.get("address"),
                 "purpose": deal.get("purpose"), "premise": deal.get("premise"),
                 "effective_date": None, "market_as_is": None, "market_as_is_reason": None,
                 "arv": None, "arv_reason": None, "investor_mao": None,
                 "investor_mao_reason": None, "confidence": None, "grade_before_caps": None,
                 "grade_reasons": [], "weights": [], "unadjusted_range": None,
                 "adjusted_range": None, "cross_checks": {}, "flags": flags,
                 "escalate_to_human": False, "escalation_reasons": reasons,
                 "assumptions": assumptions, "notes": notes, "condition_range": None,
                 "comps": [], "rates_used": [], "candidates": [],
                 "fact_sources": (deal.get("fact_sources")
                                  if isinstance(deal.get("fact_sources"), dict) else None),
                 "subject_attachment": {
                     "type": ((deal.get("subject") or {}).get("characteristics") or {}).get(
                         "attachment"),
                     "source": (deal.get("subject_fact_sources") or {}).get("attachment")},
                 "code_version": row["code_version"]}

    def finish(status: str) -> dict:
        out["status"] = status
        out["escalate_to_human"] = status == "needs_human"
        out["memo_markdown"] = build_memo(out)
        row.update(status=status, output=out, confidence=out.get("confidence"),
                   escalation_reasons=list(reasons))
        store.save_run(row)
        return out

    def stop(*why: str) -> dict:
        reasons.extend(why)
        return finish("needs_human")

    # ---- gate 1: intake
    try:
        subject = Subject.from_dict(sub_raw) if sub_raw else None
    except (TypeError, ValueError) as e:
        return stop(f"intake: subject record unreadable ({e})")
    if subject is None or not subject.address:
        return stop("intake (KB A.1): subject address missing")
    premise = deal.get("premise")
    if premise not in PREMISES:
        return stop(f"intake (KB A.1): value premise {premise!r} must be one of {PREMISES}")
    purpose = deal.get("purpose")
    if purpose is None:
        purpose = "as_is" if premise == "as_is" else "offer"
        assumptions.append(f"purpose not given; assumed '{purpose}'")
    if purpose not in PURPOSES:
        return stop(f"intake (KB A.1): purpose {purpose!r} must be one of {PURPOSES}")
    out["purpose"] = row["purpose"] = purpose
    try:
        eff = _parse_date(deal.get("effective_date"))
    except ValueError:
        return stop(f"intake: effective_date {deal.get('effective_date')!r} is not YYYY-MM-DD")
    if eff is None:
        eff = date.today()
        assumptions.append(f"effective date not given; used today ({eff})")
    out["effective_date"] = row["effective_date"] = eff.isoformat()
    row["subject"] = subject.to_dict()
    if not subject.parcel_id:
        assumptions.append("subject parcel id not given (KB A.1)")
    has_scope = bool(subject.rehab_scope) and subject.target_condition is not None
    be = bool(deal.get("best_effort"))
    if premise == "arv" and not has_scope and be and subject.target_condition is not None:
        assumptions.append("no written list of the planned work: the value assumes the house "
                           "is finished to the chosen level; confidence is low until the plan "
                           "is written down")
    elif premise == "arv" and not has_scope:
        missing = []
        if not subject.rehab_scope:
            missing.append("written rehab scope")
        if subject.target_condition is None:
            missing.append("target condition")
        return stop(f"R19 ARV premise with no {' and no '.join(missing)}: grade D; "
                    "stop and ask for the scope (KB A.1)")
    if deal.get("interest") == "partial":
        return stop("R15 partial interest: comp the whole property and hand the fractional "
                    "discount to a separate analysis")
    for src in deal.get("data_sources") or []:
        if (src.get("ai_use_permitted") or "unknown") != "yes":
            return stop(f"R17 data source {src.get('name')!r} license for AI use is "
                        f"'{src.get('ai_use_permitted') or 'unknown'}': do not ingest; flag")
    if deal.get("hbu_teardown_possible"):
        return stop("R14 lot value may be at or above the as-is house value: run a "
                    "teardown/land analysis alongside")
    interior_seen = bool(deal.get("interior_seen", True))
    market_flag = bool(deal.get("market_thin_or_fast", False))
    store.save_run(row)

    # ---- gate 2: subject
    sch = subject.valued_characteristics(premise)
    gaps = [label for attr, label in SUBJECT_FIELDS if getattr(sch, attr) is None]
    if gaps and be and "GLA" not in gaps:
        assumptions.append("not known for this house, so comps are not adjusted for it: "
                           + ", ".join(gaps))
    elif gaps:
        return stop(f"subject gate: subject {', '.join(gaps)} unknown for the {premise} "
                    "premise (every grid line needs the subject's value)")
    if premise == "as_is" and subject.condition is None and not (
            not interior_seen and deal.get("subject_condition_range")):
        if not be:
            return stop("subject gate: subject as-is condition unknown")
        subject = replace(subject, condition=ASSUMED_CONDITION, condition_confidence="none")
        deal["_assumed_subject_condition"] = True
        assumptions.append(f"this house's condition today is not known, so it is valued as "
                           f"typical ({ASSUMED_CONDITION}); tell the tool its real condition to "
                           "firm this up")
    if not interior_seen:
        assumptions.append("R21 subject interior not seen: grade capped at C")
    if premise == "arv" and subject.post_rehab is None:
        assumptions.append("no post-rehab characteristics given: the scope is assumed not to "
                           "change GLA, baths, basement finish or garage (KB 11.1 #3)")

    # ---- gate 3: market
    area_sales = list(deal.get("area_sales") or [])
    actives = list(deal.get("actives") or [])
    trend = time_trend(area_sales, eff) if area_sales else None
    market = _market_memo(area_sales, actives, eff, trend, deal)
    area_rej = [r for r in deal.get("area_sales_rejected") or [] if isinstance(r, dict)]
    if area_rej:
        by_reason: dict = {}
        for r in area_rej:
            k = re.sub(r"\s*\(.*\)$", "", str(r.get("reason") or "unknown"))
            by_reason[k] = by_reason.get(k, 0) + 1
        market["area_sales_rejected"] = {"n": len(area_rej), "by_reason": by_reason}
        out["area_sales_rejected"] = market["area_sales_rejected"]
        notes.append(f"area sales left out at intake: {len(area_rej)} ("
                     + ", ".join(f"{k}: {v}" for k, v in sorted(by_reason.items())) + ")")
    for d in deal.get("subject_record_differences") or []:
        if isinstance(d, dict):
            notes.append(f"subject {d.get('fact')}: using {d.get('user')} (user); the assessor "
                         f"record says {d.get('assessor')}")
    srcs = deal.get("subject_fact_sources") or {}
    if srcs:
        notes.append("subject fact sources: " + ", ".join(f"{k}={v}" for k, v in sorted(srcs.items())))
    row["market_memo"] = market
    store.save_run(row)

    # ---- gate 4: candidates
    comps: list[Comp] = []
    pre_rejects: list[dict] = []
    for r in deal.get("candidates_rejected") or []:      # dropped at intake, with reason
        if isinstance(r, dict):
            pre_rejects.append({"comp_id": str(r.get("comp_id") or "?"), "status": "rejected",
                                "address": r.get("address"),
                                "reason": f"intake: {r.get('reason') or 'no reason given'}"})
    seen: set[str] = set()
    for i, raw in enumerate(deal.get("candidates") or []):
        try:
            if not isinstance(raw, dict):
                raise TypeError(f"expected an object, got {type(raw).__name__}")
            c = Comp.from_dict(raw)
        except (TypeError, ValueError, AttributeError) as e:
            cid = (raw.get("comp_id") if isinstance(raw, dict) else None) or f"candidate-{i}"
            pre_rejects.append({"comp_id": str(cid), "status": "rejected",
                                "reason": f"record unreadable ({e})"})
            continue
        if not c.comp_id:
            ids = [str(v) for v in (c.source_ids or {}).values() if v not in (None, "")]
            c.comp_id = (f"{ids[0]}-{c.closing_date}" if ids else f"candidate-{i}")
        if c.comp_id in seen:
            pre_rejects.append({"comp_id": f"{c.comp_id}#dup{i}", "status": "rejected",
                                "reason": f"duplicate candidate {c.comp_id}"})
            continue
        seen.add(c.comp_id)
        comps.append(c)
    notes.extend(rate_candidates(comps, store, rate=rate, rater=rater))
    notes.extend(check_listing_words(comps))
    bsmt_record = {c.comp_id: c.characteristics.bsmt_finished_sf for c in comps
                   if c.characteristics is not None}
    from comping.pipeline.basement import typical_features
    typical = typical_features(area_sales, subject.valued_characteristics(premise).attachment)
    bsmt_src = apply_basements(comps, store, bsmt_record, best_effort=be, typical=typical)
    fallbacks = apply_condition_fallbacks(comps, deal.get("condition_fallbacks") or {})
    if be:
        assumed = assume_conditions(comps)
        if assumed:
            notes.append(f"{len(assumed)} sale(s) have no condition evidence; taken as typical "
                         f"({ASSUMED_CONDITION}) at half weight")

    # ---- gates 5-9
    def value_one(p: str) -> tuple[dict, bool]:
        """One premise. It is PROVISIONAL only when a comp used in that value has
        a guessed (listing text / assessor) rating: valued as provisional first if
        such a comp could enter it, then again plainly when none did."""
        def call(prov: bool) -> dict:
            if p == "arv":
                return value_premise("arv", subject, comps, eff, deal, area_sales, trend,
                                     has_scope=has_scope, interior_seen=interior_seen,
                                     market_flag=market_flag, provisional=prov)
            return value_as_is(subject, comps, eff, deal, area_sales, trend,
                               interior_seen=interior_seen, market_flag=market_flag,
                               provisional=prov)

        def guessed(res: dict) -> bool:
            return any(c.rating_status in FALLBACK_STATUSES for c in res.get("used") or [])

        prov = uses_fallback_ratings(comps, subject, eff, (p,), lenient=be)
        res = call(prov)
        if prov and not guessed(res):
            plain_res = call(False)
            if not guessed(plain_res):
                return plain_res, False
        return res, prov

    def value_all():
        m, pm = value_one(premise)
        sec, ps = value_one("as_is") if premise == "arv" else (None, False)
        return m, pm, sec, ps

    main, provisional, secondary, sec_provisional = value_all()
    # best effort: too few sales of the subject's kind qualified, so widen into
    # the deal's saved reserve sales (same kind only) a step at a time
    if be and (main.get("n_used") or 0) < MIN_COMPS and deal.get("reserve_candidates"):
        n_close = main.get("n_used") or 0
        pool = []
        for raw in deal.get("reserve_candidates") or []:
            try:
                c = Comp.from_dict(raw)
            except Exception:              # an unreadable reserve record is skipped
                continue
            if c.comp_id and c.comp_id not in seen:
                c.from_reserve = True
                pool.append(c)
        sch_v = subject.valued_characteristics(premise)
        sg = sizes.above(sch_v) or sizes.total(sch_v)
        added: list[Comp] = []
        step_used = None
        for months, band in WIDEN_STEPS:
            have = {c.comp_id for c in added}
            def fits(c: Comp) -> bool:
                s_sf, c_sf, _b = sizes.pair(sch_v, c.characteristics)
                return sg is None or bool(s_sf and c_sf and abs(c_sf - s_sf) / s_sf <= band)

            def gap(c: Comp) -> float:
                s_sf, c_sf, _b = sizes.pair(sch_v, c.characteristics)
                return abs((c_sf or 0) - (s_sf or 0)) / (s_sf or 1)

            pick = [c for c in pool if c.comp_id not in have and c.closing_date
                    and months_between(c.closing_date, eff) <= months and fits(c)]
            def nb(c: Comp) -> float:      # same neighborhood first, then the nearest
                from comping.pipeline.rank import neighborhood_parts
                return (2.0 if c.same_subdivision else 0.0) + sum(
                    neighborhood_parts(c, subject, premise).values())

            pick.sort(key=lambda c: (-nb(c), c.distance_mi if c.distance_mi is not None else 99,
                                     gap(c)))
            pick = pick[:max(0, RESERVE_MAX - len(added))]
            if not pick:
                continue
            notes.extend(rate_candidates(pick, store, rate=rate, rater=rater))
            notes.extend(check_listing_words(pick))
            apply_condition_fallbacks(pick, deal.get("condition_fallbacks") or {})
            assume_conditions(pick)
            for c in pick:
                seen.add(c.comp_id)
                bsmt_record[c.comp_id] = c.characteristics.bsmt_finished_sf
            comps.extend(pick)
            added.extend(pick)
            bsmt_src = apply_basements(comps, store, bsmt_record, best_effort=be, typical=typical)
            deal["_widened"] = {"months": months, "band": band}
            main, provisional, secondary, sec_provisional = value_all()
            step_used = (months, band)
            if (main.get("n_used") or 0) >= MIN_COMPS:
                break
        if added:
            used_r = [c for c in (main.get("used") or []) if c.from_reserve]
            out["widened"] = {"close_sales": n_close, "months": step_used[0],
                              "size_band": step_used[1], "reserves_added": len(added),
                              "reserves_used": [c.comp_id for c in used_r]}
            if used_r and main.get("ok"):
                line = widened_line(n_close, main.get("used") or [], eff)
                out["widened"]["text"] = line
                main["flags"].insert(0, line)
            notes.append(f"wider search: {len(added)} saved area sale(s) of the same kind "
                         f"screened (up to {step_used[0]} months, size +/-{step_used[1]:.0%}); "
                         f"{len(used_r)} used")
    # best effort: a used comp whose basement is still unknown (or only estimated
    # from the description) gets one low-cost photo look, then the value is redone
    if be:
        used_now = list(main.get("used") or []) + list((secondary or {}).get("used") or [])
        need = {c.comp_id: c for c in used_now
                if needs_photo_read(c, stored_basement_read(store, c))}
        reader = basement_reader
        if reader is None and need and rate and _has_api_key():
            from comping.vision import read_basement as reader
        if need and reader is not None:
            got = read_basements(list(need.values()), store, reader)
            out["basement_reads"] = got
            notes.append(f"basement photo reads: {got['calls']} new "
                         f"(about ${got['cost_usd']:.2f})"
                         + (f"; failed: {', '.join(got['failed'])}" if got["failed"] else ""))
            bsmt_src = apply_basements(comps, store, bsmt_record, best_effort=be, typical=typical)
            main, provisional, secondary, sec_provisional = value_all()
        elif need:
            notes.append(f"{len(need)} used comp(s) have no basement read from photos "
                         "(photo reading off or no key)")
    notes.extend(basement_notes(bsmt_src, comps))
    line = assumed_features_line(main.get("used") or [], main.get("rows") or [])
    if line and main.get("ok"):
        main["flags"].append(line)
    out["comp_basements"] = bsmt_src
    if sec_provisional:
        notes.append("as-is value PROVISIONAL: a comp in it is rated from listing text or "
                     "the assessor record, not photos")
    for c in comps:
        if has_source_id(c):
            store.save_comp(c)

    # candidate log (main premise)
    cand_rows = []
    comp_by_id = {c.comp_id: c for c in comps}
    weights = main["recon"].weights if main.get("recon") else {}
    wreasons = main["recon"].weight_reasons if main.get("recon") else {}
    for c in comps:
        st = main["screen"].get(c.comp_id) or {"status": "rejected",
                                               "reason": "not screened (run stopped earlier)"}
        cand_rows.append({"comp_id": c.comp_id, "status": st["status"],
                          "reject_reason": st["reason"], "distance_mi": c.distance_mi,
                          "rank_score": main["scores"].get(c.comp_id),
                          "weight": weights.get(c.comp_id),
                          "weight_reason": wreasons.get(c.comp_id)})
    for p in pre_rejects:
        cand_rows.append({"comp_id": p["comp_id"], "status": "rejected",
                          "reject_reason": p["reason"], "distance_mi": None,
                          "rank_score": None, "weight": None, "weight_reason": None})
    store.set_candidates(run_id, cand_rows)
    pre_addr = {p["comp_id"]: p.get("address") for p in pre_rejects}
    out["candidates"] = [{"comp_id": r["comp_id"],
                          "address": comp_by_id[r["comp_id"]].address
                          if r["comp_id"] in comp_by_id else pre_addr.get(r["comp_id"]),
                          "status": r["status"], "reason": r["reject_reason"],
                          "rank_score": r["rank_score"]} for r in cand_rows]

    row["rates_used"] = {"rates": _rates_used(main),
                         "info": main.get("rate_info"),
                         **({"as_is": _rates_used(secondary)} if secondary else {})}
    row["grid"] = {main["premise"]: [r.to_dict() for r in main.get("rows") or []]}
    row["tests"] = {main["premise"]: main.get("tests")}
    if secondary:
        row["grid"]["as_is"] = [r.to_dict() for r in secondary.get("rows") or []]
        row["tests"]["as_is"] = secondary.get("tests")
        row["tests"]["as_is_screen"] = secondary.get("screen")
    store.save_run(row)

    flags.extend(main["flags"])
    notes.extend(main["notes"])
    if main.get("rate_info"):
        notes.extend(f"rates: {p}" for p in main["rate_info"].get("problems") or [])
        trim = ((main["rate_info"].get("features") or {}).get("trim") or {})
        if trim.get("note"):
            notes.append(f"rates: {trim['note']}")
    block = _block(main)
    if provisional:
        guessed = [c for c in main.get("used") or [] if c.rating_status in FALLBACK_STATUSES]
        src_word = {"listing_text": "listing text", "assessor_prior": "the assessor card"}
        out["provisional"] = {
            "reason": "condition of " + "; ".join(
                f"{(c.address or c.comp_id).split(',')[0]} from "
                f"{src_word.get(c.rating_status, c.rating_status)}" for c in guessed)
                      + " (no photo rating); a photo rating or your own rating replaces it",
            "comps": [c.comp_id for c in guessed],
            "fallback_ratings": fallbacks,
            "unadjusted_lines": main.get("unadjusted_lines") or [],
            "unadjusted_by_comp": main.get("unadjusted") or {},
            "unadjusted_estimates": main.get("unadjusted_estimates") or {},
            "sensitivity": main.get("sensitivity_unadjusted") or {},
            "range_band_pct": PROVISIONAL_BAND * 100}
        notes.append("PROVISIONAL: condition ratings from listing text (no photos); grade "
                     "capped at C, range widened; photo ratings will replace them")
        for line in main.get("unadjusted_lines") or []:
            est = (main.get("unadjusted_estimates") or {}).get(line) or {}
            notes.append(f"{line}: no usable rate ({est.get('reason') or 'not derived'}); "
                         "differences left unadjusted, comps ranked toward matching")
    out["comps"] = _comp_rows(main)
    out["rates_used"] = _rates_used(main)
    if premise == "arv":
        out["arv"] = block
        sec_block = _block(secondary)
        out["market_as_is"] = sec_block
        if sec_block is None:
            out["market_as_is_reason"] = ("as-is value not computed: "
                                          + "; ".join(secondary["reasons"]))
    else:
        out["market_as_is"] = block
        out["arv_reason"] = "premise is as_is: no ARV requested"
    out["condition_range"] = (block or {}).get("condition_range") or (
        (_block(secondary) or {}).get("condition_range") if secondary else None)

    if not main["ok"]:
        reasons.extend(main["reasons"])
        if premise == "arv":
            out["arv_reason"] = "; ".join(main["reasons"])
        else:
            out["market_as_is_reason"] = "; ".join(main["reasons"])
        out["investor_mao_reason"] = "no value: run stopped"
        return finish("needs_human")

    recon = main["recon"]
    checks = sanity_checks(recon.point, subject, comps, main, deal, eff, premise)
    out["sanity"] = checks
    failed = [c for c in checks if c.get("failed")]
    for c in checks:
        if c.get("warned"):
            flags.append("worth a second look: " + c["text"])
    if failed:
        for c in failed:
            flags.append("sanity check: " + c["text"])
        if main["grade"] != "D":
            main["grade"] = "D"
            main["grade_reasons"] = list(main["grade_reasons"]) + [
                "a sanity check failed (" + "; ".join(c["text"] for c in failed) + "): cap D"]
            recon.grade, recon.grade_reasons = main["grade"], main["grade_reasons"]
            block.update(grade=main["grade"], grade_reasons=main["grade_reasons"])
    if EVIDENCE_LABEL:
        from comping.compute.confidence import evidence, range_floor
        rt_m = main.get("rates")
        lines_used = set(main.get("used_lines") or [])
        dflt = sorted({r.line for r in (rt_m.rates if rt_m else [])
                       if (r.source == "default" or r.is_fallback)
                       and (r.line in lines_used
                            or (r.line.startswith("cond:") and "condition" in lines_used)
                            or any(r.line in str(gl.rate_line or "").split("+")
                                   for row in main["rows"] for gl in row.lines))})
        ev = evidence(main.get("used") or [], main["rows"], recon.weights,
                      subject_style=getattr(subject.valued_characteristics(premise), "style", None),
                      subject_confidence=subject.condition_confidence,
                      condition_conflict=deal.get("subject_condition_conflict"),
                      soft_flag=deal.get("subject_condition_soft_flag"),
                      fact_sources=deal.get("subject_fact_sources"),
                      default_lines=len(dflt), honesty_reasons=main.get("grade_reasons"),
                      sanity=checks, old_unadjusted=bool(main.get("old_unadjusted")),
                      point=recon.point)
        ev["default_lines_named"] = dflt
        ev["range_before_floor"] = [recon.range_low, recon.range_high]
        fl = range_floor(ev["doubt"])
        recon.range_low = min(recon.range_low, round(recon.point * (1 - fl), -3))
        recon.range_high = max(recon.range_high, round(recon.point * (1 + fl), -3))
        ev["range_floor_pct"] = round(fl * 100, 1)
        block.update(low=recon.range_low, high=recon.range_high, label=ev["label"], evidence=ev)
        out["label"] = ev["label"]
        flags.append(f"confidence {ev['label']} ({ev['doubt']} points of doubt: "
                     + "; ".join(r for _, r in ev["points"]) + ")")
    out.update(confidence=main["grade"], grade_before_caps=main["grade_before_caps"],
               grade_reasons=main["grade_reasons"], weights=block["weights"],
               unadjusted_range=block["unadjusted_range"],
               adjusted_range=block["adjusted_range"])
    # the range never extends past the adjusted comps without a stored reason
    if recon.range_low < block["adjusted_range"][0] or recon.range_high > block["adjusted_range"][1]:
        if be:
            assumptions.append("range widened past the adjusted comps to allow for what "
                               "was assumed rather than measured")
        else:
            assumptions.append("range extends past the adjusted comps to contain the point")

    # R16
    if main["grade"] == "D":
        reasons.append("R16 confidence D: no automated offer; human review required")

    # R11 and ceiling (main premise screen: non-rejected candidates within 12 months)
    ceiling_prices = []
    for c in comps:
        st = main["screen"].get(c.comp_id, {}).get("status")
        k = _contract(c)
        if st in ("used", "support_only") and k is not None and 0 <= months_between(k, eff) <= 12:
            ceiling_prices.append(float(c.sale_price))
    ceiling = max(ceiling_prices) if ceiling_prices else None
    if premise == "arv" and ceiling is not None and recon.point > ceiling:
        reasons.append(f"R11 ARV {recon.point:,.0f} is above the highest candidate sale in 12 "
                       f"months ({ceiling:,.0f}): written justification and human review "
                       "required")
        flags.append("R11")

    # gate 10: investor overlay
    if deal.get("mao"):
        if out["arv"] is not None:
            try:
                m = mao(out["arv"]["point"], MaoInputs.from_dict(deal["mao"]))
                out["investor_mao"] = {"flip": m["flip"], "wholesale": m["wholesale"],
                                       "seventy_pct_screen": m["seventy_pct_screen"],
                                       "components": m}
            except (TypeError, ValueError) as e:
                out["investor_mao_reason"] = f"MAO inputs invalid: {e}"
        else:
            out["investor_mao_reason"] = "no ARV: MAO needs an ARV (KB 11.4)"
    else:
        out["investor_mao_reason"] = "no MAO inputs supplied"

    # gate 11: cross-checks
    out["cross_checks"] = _cross_checks(recon.point, premise, actives, market, ceiling, deal,
                                        flags, assumptions)

    # gate 12: status
    if be and reasons:           # best effort: the value stands; concerns become flags
        flags.extend(r for r in reasons if r not in flags)
        reasons.clear()
    if reasons:
        return finish("needs_human")
    if provisional:
        notes.append("status needs_review: PROVISIONAL value (no photo condition ratings)")
        return finish("needs_review")
    used_all = list(main["used"]) + (list(secondary["used"]) if secondary and secondary["ok"]
                                     else [])
    auto = sorted({c.comp_id for c in used_all if c.rating_status == "auto"})
    if deal.get("require_review", True) and auto:
        notes.append("ratings to confirm before relying on the value: " + ", ".join(auto))
        return finish("needs_review")
    return finish("complete")
