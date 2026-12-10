"""Back-test dial check: re-run saved hidden-answer houses with one dial off
(or one proposed change on). Nothing saved is changed.

Dials turned off:
- condition:    no condition step lines (cond:Cx->Cy rates missing)
- style:        no house-style line (style:* rates missing)
- lot:          no lot line
- trend:        no time (market trend) line
- neighborhood: no same-plat / street / era / lot preference in ranking and weights
- bath_guard:   bath rates as fitted (no grouped-data check value, no caps)
- deed_only:    deed-only comps weighted like listed sales
- strict_words: soft distress phrases ("bring your ideas", "as-is") override the
                photos again, as before round 4
- honesty:      no round-4 grade-honesty caps (grades and ranges only)
Changes turned on (not in use):
- weight_cap:   no comp carries more than half the weight when 3+ comps are used
- local_first:  town-and-plat-first step before ranking (off since round 4)
Results are compared with the house's sold price (signed % miss).
"""
from __future__ import annotations

import contextlib
import statistics
from pathlib import Path
from typing import Iterable

DIALS = ("condition", "style", "lot", "trend", "neighborhood",
         "bath_guard", "deed_only", "strict_words", "honesty")
WHATIFS = ("weight_cap", "local_first")
_PREFIX = {"condition": ("cond:",), "style": ("style:",), "lot": ("lot",), "trend": ("time",)}


@contextlib.contextmanager
def _set(mod, name, value):
    old = getattr(mod, name)
    setattr(mod, name, value)
    try:
        yield
    finally:
        setattr(mod, name, old)


@contextlib.contextmanager
def whatif(name: str):
    import importlib
    rec = importlib.import_module("comping.compute.reconcile")
    if name == "weight_cap":
        with _set(rec, "MAX_SHARE", 0.5):
            yield
        return
    if name == "local_first":
        import comping.pipeline.rank as rank_mod
        with _set(rank_mod, "LOCAL_FIRST", True):
            yield
        return
    raise KeyError(name)


@contextlib.contextmanager
def dial_off(name: str):
    import importlib
    from comping.models import RateTable
    rec = importlib.import_module("comping.compute.reconcile")
    import comping.pipeline.rank as rank_mod
    import comping.pipeline.rates_gate as gate
    if name == "neighborhood":
        with _set(rank_mod, "neighborhood_parts", lambda *a, **k: {}):
            yield
        return
    if name == "bath_guard":
        with _set(gate, "_guard_baths", lambda *a, **k: None):
            yield
        return
    if name == "strict_words":
        import comping.condition_fallback as cf
        with _set(cf, "STRICT_WORDS", False):
            yield
        return
    if name == "honesty":
        import comping.pipeline.run as run_mod
        with _set(run_mod, "HONESTY", False):
            yield
        return
    if name == "deed_only":
        with _set(rec, "DEED_ONLY_WEIGHT", 1.0):
            yield
        return
    pre = _PREFIX[name]
    old_get = RateTable.get

    def get(self, line):
        if any(line == p or (p.endswith(":") and line.startswith(p)) for p in pre):
            return None
        return old_get(self, line)
    RateTable.get = get
    try:
        yield
    finally:
        RateTable.get = old_get


def score(misses: list[float]) -> dict:
    if not misses:
        return {"n": 0}
    a = [abs(m) for m in misses]
    return {"n": len(misses), "median_abs": round(statistics.median(a), 1),
            "median_signed": round(statistics.median(misses), 1),
            "within_5": sum(x <= 5 for x in a), "within_10": sum(x <= 10 for x in a),
            "within_15": sum(x <= 15 for x in a)}


def compare(folders: Iterable[Path], store, dials: Iterable[str] = DIALS) -> dict:
    """{"base": {folder: miss}, dial: {folder: miss}, "scores": {...}}"""
    from comping.backtest.pilot import run_house
    folders = list(folders)
    out = {"base": {}}
    for f in folders:
        r = run_house(f, store, write=False)
        out["base"][f.name] = r.get("miss_pct")
    for d in dials:
        out[d] = {}
        with (whatif(d) if d in WHATIFS else dial_off(d)):
            for f in folders:
                try:
                    r = run_house(f, store, write=False)
                    out[d][f.name] = r.get("miss_pct")
                except Exception as e:     # a dial the run cannot do without
                    out[d][f.name] = f"error: {type(e).__name__}"
    out["scores"] = {k: score([v for v in out[k].values() if isinstance(v, (int, float))])
                     for k in ["base", *dials]}
    return out
