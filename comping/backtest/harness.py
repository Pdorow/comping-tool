"""Hold-out accuracy test (SPEC 5, build plan 7).

Each deal's subject is a sold house whose price is hidden: ``actual_price`` and
``actual_contract_date`` sit at the top level of the deal. Leakage rules:
- effective_date = the actual contract date, or the closing date minus 30 days;
- PropStream's estimate, the active listings and any price in the subject's
  own listing words are hidden;
- candidates with a contract or closing date on or after it are dropped;
- area_sales dated on or after it are dropped;
- time_series months after the effective month are dropped (the effective
  month's own index is kept: time_factor needs it);
- the subject's own sale is dropped (same parcel id, same address, or the
  comp_id named in ``subject_comp_id``).
Then run_deal runs with premise as_is and the subject's at-sale condition.
"""
from __future__ import annotations

import copy
import re
import statistics
from datetime import date, timedelta
from typing import Optional

from comping.pipeline.run import run_deal


def _d(v) -> Optional[date]:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _norm_addr(a) -> str:
    return " ".join(str(a or "").lower().split())


CLOSING_LEAD_DAYS = 30      # effective date = closing date minus 30 days (pilot rule)
HIDDEN_KEYS = ("actual_price", "actual_contract_date", "actual_closing_date", "mao",
               "subject_estimate", "actives", "subject_comp_id")
PRICE_WORDS = re.compile(r"\$\s?\d[\d,.]*\s*[kKmM]?|\b\d{3},\d{3}\b|"
                         r"\b(list(ed)?|asking|sold|price[ds]?)\b[^.]*\d[^.]*", re.I)


def effective_of(deal: dict) -> Optional[date]:
    """The hidden-answer run's effective date: the contract date when given,
    else the closing date minus CLOSING_LEAD_DAYS (a sale closes about a month
    after it goes under contract)."""
    eff = _d(deal.get("actual_contract_date"))
    if eff is None and _d(deal.get("actual_closing_date")):
        eff = _d(deal["actual_closing_date"]) - timedelta(days=CLOSING_LEAD_DAYS)
    return eff


def scrub_prices(text) -> Optional[str]:
    """Listing words without any price in them (the subject's own listing must
    not tell the run what it sold or asked for)."""
    if not text:
        return text
    return re.sub(r"\s{2,}", " ", PRICE_WORDS.sub(" ", str(text))).strip()


def _own(addr_norm: str, parcel, a, p) -> bool:
    return bool((parcel and p == parcel) or (addr_norm and _norm_addr(a).split(",")[0]
                                             == addr_norm.split(",")[0]))


def prepare_holdout(deal: dict, *, best_effort: bool = False) -> tuple[dict, dict]:
    """Return (deal for run_deal, leakage log). Hidden from the run: the sold
    price and dates, PropStream's estimate for the subject (so its sanity check
    is off), the active listings (seen at capture time, after the effective
    date), every price in the subject's own listing words, and every sale that
    closed on or after the effective date (candidates, reserve and twin-home
    sales, area sales) or is the subject's own sale. Best effort."""
    eff = effective_of(deal)
    if eff is None:
        raise ValueError("back-test deal needs actual_contract_date or actual_closing_date")
    d = copy.deepcopy(deal)
    for k in HIDDEN_KEYS:
        d.pop(k, None)
    if best_effort:
        d["best_effort"] = True
    for k in ("candidates_rejected", "area_sales_rejected"):   # display only; may hold later sales
        d.pop(k, None)
    subj0 = d.get("subject") or {}
    if subj0.get("remarks"):
        subj0["remarks"] = scrub_prices(subj0["remarks"])
    d["effective_date"] = eff.isoformat()
    d["premise"] = "as_is"
    d["purpose"] = "as_is"
    d.setdefault("require_review", False)
    subj = d.get("subject") or {}
    parcel = subj.get("parcel_id")
    addr = _norm_addr(subj.get("address"))
    own_id = deal.get("subject_comp_id")
    log = {"dropped_after": [], "dropped_own_sale": [], "area_sales_dropped": 0}

    def keep(c: dict) -> bool:
        cid = c.get("comp_id")
        ids = c.get("source_ids") or {}
        if ((own_id and cid == own_id) or _own(addr, parcel, c.get("address"), ids.get("parcel"))):
            log["dropped_own_sale"].append(cid)
            return False
        dates = [x for x in (_d(c.get("contract_date")), _d(c.get("closing_date"))) if x]
        if not dates or any(x >= eff for x in dates):
            log["dropped_after"].append(cid)
            return False
        return True

    for k in ("candidates", "reserve_candidates"):
        d[k] = [c for c in d.get(k) or [] if isinstance(c, dict) and keep(c)]
    kept_ids = {c.get("comp_id") for k in ("candidates", "reserve_candidates") for c in d[k]}
    if isinstance(d.get("condition_fallbacks"), dict):
        d["condition_fallbacks"] = {k: v for k, v in d["condition_fallbacks"].items()
                                    if k in kept_ids}
    n_att = len(d.get("attachment_sales") or [])
    d["attachment_sales"] = [s for s in d.get("attachment_sales") or []
                             if isinstance(s, dict) and _d(s.get("date"))
                             and _d(s.get("date")) < eff
                             and not _own(addr, parcel, s.get("address"), s.get("parcel_id"))]
    log["attachment_sales_dropped"] = n_att - len(d["attachment_sales"])

    sales = []
    for s in d.get("area_sales") or []:
        sd = _d(s.get("date"))
        own = _own(addr, parcel, s.get("address"), s.get("parcel_id"))
        if sd is None or sd >= eff or own:
            log["area_sales_dropped"] += 1
            continue
        sales.append(s)
    d["area_sales"] = sales

    if d.get("time_series"):
        ek = f"{eff.year:04d}-{eff.month:02d}"
        d["time_series"] = {k: v for k, v in d["time_series"].items() if k <= ek}
    return d, log


def _stats(items: list[dict]) -> dict:
    if not items:
        return {"n": 0, "median_abs_error": None, "within_5": None, "within_10": None,
                "inside_range": None}
    errs = [abs(x["error_pct"]) for x in items]
    n = len(items)
    return {"n": n, "median_abs_error": statistics.median(errs),
            "within_5": sum(e <= 0.05 for e in errs) / n,
            "within_10": sum(e <= 0.10 for e in errs) / n,
            "inside_range": sum(x["low"] <= x["actual_price"] <= x["high"] for x in items) / n}


def backtest(deals: list[dict], store, *, rate: bool = False, rater=None) -> dict:
    """Run each hold-out deal and summarise the error (SPEC 5)."""
    results, stopped = [], []
    for i, deal in enumerate(deals):
        actual = deal.get("actual_price")
        try:
            prepared, log = prepare_holdout(deal)
        except ValueError as e:
            stopped.append({"index": i, "run_id": None, "status": "invalid",
                            "reasons": [str(e)]})
            continue
        if not actual or actual <= 0:
            stopped.append({"index": i, "run_id": None, "status": "invalid",
                            "reasons": ["back-test deal needs a positive actual_price"]})
            continue
        out = run_deal(prepared, store, rate=rate, rater=rater)
        block = out.get("market_as_is")
        subj = prepared.get("subject") or {}
        comp_id = deal.get("subject_comp_id") or subj.get("parcel_id") or subj.get("address")
        if out["status"] == "needs_human" or not block:
            stopped.append({"index": i, "run_id": out["run_id"], "status": out["status"],
                            "reasons": out.get("escalation_reasons")
                            or [out.get("market_as_is_reason")]})
            continue
        err = (block["point"] - actual) / actual
        conf = subj.get("condition_confidence") or "none"
        store.save_backtest(out["run_id"], comp_id, float(actual), block["point"],
                            block["low"], block["high"], err, block["grade"], conf)
        results.append({"index": i, "run_id": out["run_id"], "comp_id": comp_id,
                        "actual_price": float(actual), "point": block["point"],
                        "low": block["low"], "high": block["high"], "error_pct": err,
                        "grade": block["grade"], "condition_confidence": conf,
                        "status": out["status"], "leakage": log,
                        "comps_used": [c["comp_id"] for c in block["comps"]]})
    summary = _stats(results)
    by_grade = {g: _stats([r for r in results if r["grade"] == g])
                for g in sorted({r["grade"] for r in results})}
    by_conf = {c: _stats([r for r in results if r["condition_confidence"] == c])
               for c in sorted({r["condition_confidence"] for r in results})}
    return {"n": len(deals), "n_valued": len(results), "n_needs_human": len(stopped),
            **{k: v for k, v in summary.items() if k != "n"},
            "by_grade": by_grade, "by_condition_confidence": by_conf,
            "results": results, "stopped": stopped}
