"""Hold-out accuracy test (SPEC 5, build plan 7).

Each deal's subject is a sold house whose price is hidden: ``actual_price`` and
``actual_contract_date`` sit at the top level of the deal. Leakage rules:
- effective_date = the actual contract date;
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
import statistics
from datetime import date
from typing import Optional

from comping.pipeline.run import run_deal


def _d(v) -> Optional[date]:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _norm_addr(a) -> str:
    return " ".join(str(a or "").lower().split())


def prepare_holdout(deal: dict) -> tuple[dict, dict]:
    """Return (deal for run_deal, leakage log)."""
    eff = _d(deal.get("actual_contract_date"))
    if eff is None:
        raise ValueError("back-test deal needs actual_contract_date")
    d = copy.deepcopy(deal)
    for k in ("actual_price", "actual_contract_date", "actual_closing_date", "mao"):
        d.pop(k, None)
    d["effective_date"] = eff.isoformat()
    d["premise"] = "as_is"
    d["purpose"] = "as_is"
    d.setdefault("require_review", False)
    subj = d.get("subject") or {}
    parcel = subj.get("parcel_id")
    addr = _norm_addr(subj.get("address"))
    own_id = deal.get("subject_comp_id")
    log = {"dropped_after": [], "dropped_own_sale": [], "area_sales_dropped": 0}

    kept = []
    for c in d.get("candidates") or []:
        cid = c.get("comp_id")
        ids = c.get("source_ids") or {}
        if ((own_id and cid == own_id) or (parcel and ids.get("parcel") == parcel)
                or (addr and _norm_addr(c.get("address")) == addr)):
            log["dropped_own_sale"].append(cid)
            continue
        dates = [x for x in (_d(c.get("contract_date")), _d(c.get("closing_date"))) if x]
        if any(x >= eff for x in dates):
            log["dropped_after"].append(cid)
            continue
        kept.append(c)
    d["candidates"] = kept

    sales = []
    for s in d.get("area_sales") or []:
        sd = _d(s.get("date"))
        own = ((parcel and s.get("parcel_id") == parcel)
               or (addr and _norm_addr(s.get("address")) == addr))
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
