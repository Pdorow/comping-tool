"""Back-test dial check: re-run saved hidden-answer houses with one dial off.

A dial is turned off for the run only (nothing saved is changed):
- condition: no condition step lines (cond:Cx->Cy rates missing)
- style:     no house-style line (style:* rates missing)
- lot:       no lot line
- trend:     no time (market trend) line
- neighborhood: no same-plat / street / era / lot preference in ranking and weights
Results are compared with the house's sold price (signed % miss).
"""
from __future__ import annotations

import contextlib
import statistics
from pathlib import Path
from typing import Iterable

DIALS = ("condition", "style", "lot", "trend", "neighborhood")
_PREFIX = {"condition": ("cond:",), "style": ("style:",), "lot": ("lot",), "trend": ("time",)}


import re

# proposed changes tried from saved data (not dials turned off)
WHATIFS = ("bath_check",)
_CHECK = re.compile(r"grouped-data check [^(]*\(\$([\d,]+)\)")


@contextlib.contextmanager
def whatif(name: str):
    """bath_check: a bath rate whose log-price fit fails its own grouped-data
    check ("weak support") uses the grouped-data value instead, and a half
    bath is never worth more than half a full bath."""
    import dataclasses
    from comping.models import RateTable
    old_get = RateTable.get

    def get(self, line):
        r = old_get(self, line)
        if r is None or line not in ("bath_full", "bath_half"):
            return r
        v = r.value
        m = _CHECK.search(r.basis or "")
        if m and "weak support" in (r.basis or ""):
            v = min(v, float(m.group(1).replace(",", "")))
        if line == "bath_half":
            full = get(self, "bath_full")
            if full is not None:
                v = min(v, full.value / 2)
        return dataclasses.replace(r, value=v) if v != r.value else r
    RateTable.get = get
    try:
        yield
    finally:
        RateTable.get = old_get


@contextlib.contextmanager
def dial_off(name: str):
    from comping.models import RateTable
    import comping.pipeline.rank as run_mod
    if name == "neighborhood":
        old = run_mod.neighborhood_parts
        run_mod.neighborhood_parts = lambda *a, **k: {}
        try:
            yield
        finally:
            run_mod.neighborhood_parts = old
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
