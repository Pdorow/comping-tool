"""Where in the range: a lean and what would move the value.

Two parts, both from saved data and plain templates (no model call):

1. **Lean.** Signed evidence the value itself does not use, each item with a
   direction (+1: the price is more likely above the value, -1: below):
   the sanity checks (PropStream's estimate, same-building sales, same-kind
   price per sq ft), the best-supported comps against the rest, and a
   finished basement the records disagree on. The lean may be said only by
   signals that predicted direction on the back-test (LEAN_KEYS). On the 38
   valid houses none beat the base rate (the tool came in below the sold
   price on 24 of 38), so LEAN_KEYS is empty and no lean is shown; the
   signals are still recorded with each run's position (docs/backtest.md).

2. **What would move it.** One-fact re-runs of the valuation from the saved
   deal (comping.pipeline.run.run_deal with stored ratings only, nothing
   written): this house one condition step better or worse when its
   condition is a guess, the guessed comps one step better or worse
   together, the finished basement at the disputed figure, and the value
   without the highest or the lowest comp. Each line carries the dollar
   value the re-run gave and, where one exists, the control that settles it.
"""
from __future__ import annotations

import copy
import re
from typing import Callable, Optional

# --------------------------------------------------------------------- lean

LEAN_GAP_PCT = 5.0        # a sanity check speaks when it is at least this far away
COMP_GAP_PCT = 3.0        # strong comps speak when their mean is this far from the value
# Which signals may set the lean sentence. Chosen on the back-test (38 valid
# houses, 19 fresh): see docs/backtest.md "Where in the range". None did
# better than the base rate there, so none is voiced.
LEAN_KEYS: tuple = ()
STRONG_STATUSES = ("auto", "human_confirmed", "human_changed")
WEAK_STATUSES = ("assumed_typical", "assessor_prior", "listing_text")


def _k(v: float) -> str:
    return f"${v / 1000:,.0f}k"


def _street(a) -> str:
    return str(a or "a comp").split(",")[0]


def _is_strong(c: dict, near_mi: float = 1.0, months: float = 9.0) -> bool:
    return (c.get("rating_status") in STRONG_STATUSES
            and (c.get("condition_confidence") or "photos") not in ("inferred_weak", "none")
            and (c.get("distance_mi") is None or c["distance_mi"] <= near_mi)
            and (c.get("months") is None or c["months"] <= months))


def signals(out: dict, fact_sources: Optional[dict] = None) -> list:
    """[{key, dir, pct, text}] for the main value of one run output."""
    key = "arv" if out.get("premise") == "arv" else "market_as_is"
    b = out.get(key) or {}
    point = b.get("point")
    if not point:
        return []
    res = []
    if key == "market_as_is":        # the checks compare the house as it sits
        for s in out.get("sanity") or []:
            imp, gap = s.get("implied"), s.get("gap_pct")
            if not imp or gap is None or abs(gap) < LEAN_GAP_PCT:
                continue
            d = -1 if gap > 0 else 1
            way = "lower" if d < 0 else "higher"
            pct = abs((imp - point) / point * 100)
            if s.get("name") == "estimate":
                text = f"PropStream's estimate is {pct:.0f}% {way} ({_k(imp)})"
            elif s.get("name") == "same_building":
                text = (f"recent sales in the same building point to {_k(imp)}, "
                        f"{pct:.0f}% {way}")
            else:
                text = (f"nearby sales of the same kind, at their median price per sq ft, "
                        f"point to {_k(imp)}, {pct:.0f}% {way}")
            res.append({"key": s.get("name") or "sanity", "dir": d, "pct": round(pct, 1),
                        "text": text})
    comps = b.get("comps") or []
    strong = [c for c in comps if _is_strong(c)]
    weak = [c for c in comps if c not in strong]
    if strong and weak:
        tw = sum(c.get("weight") or 0 for c in strong) or len(strong)
        m = sum((c.get("weight") or 1) * c["adjusted"] for c in strong) / tw
        gap = (m - point) / point * 100
        if abs(gap) >= COMP_GAP_PCT:
            d = 1 if gap > 0 else -1
            if len(strong) <= 2:
                vals = " and ".join(f"{_street(c['address'])} to {_k(c['adjusted'])}"
                                    for c in strong)
                text = (f"the best-supported comp{'s' if len(strong) > 1 else ''} "
                        f"(photo-rated, close and recent) adjust{'' if len(strong) > 1 else 's'} "
                        f"{vals}")
            else:
                text = (f"the {len(strong)} best-supported comps (photo-rated, close and "
                        f"recent) adjust to {_k(m)} on average, {abs(gap):.0f}% "
                        f"{'above' if d > 0 else 'below'} the value")
            res.append({"key": "strong_comps", "dir": d, "pct": round(abs(gap), 1),
                        "text": text})
    near = sorted([c for c in comps if c.get("distance_mi") is not None],
                  key=lambda c: c["distance_mi"])[:2]
    if len(near) == 2 and len(comps) >= 3:
        m = sum(c["adjusted"] for c in near) / 2
        gap = (m - point) / point * 100
        if abs(gap) >= COMP_GAP_PCT:
            d = 1 if gap > 0 else -1
            res.append({"key": "nearest_comps", "dir": d, "pct": round(abs(gap), 1),
                        "text": f"the two closest sales adjust to {_k(near[0]['adjusted'])} "
                                f"and {_k(near[1]['adjusted'])}"})
    from comping.compute.honesty import BSMT_CONFLICT_MARK
    fs = fact_sources or out.get("fact_sources") or {}
    bs = str((fs or {}).get("bsmt_finished_sf") or "")
    if BSMT_CONFLICT_MARK in bs:
        m = re.search(r"MLS total is ([\d,]+) sq ft over", bs)
        res.append({"key": "basement_conflict", "dir": 1, "pct": None,
                    "text": "the listing shows a finished lower level"
                            + (f" (about {m.group(1)} sq ft)" if m else "")
                            + " that the assessor does not, and the value leaves it out"})
    return res


def lean(sig: list, keys: Optional[tuple] = None) -> dict:
    """{"lean": "low"|"high"|None, "sentence", "reasons"} from the voiced signals."""
    keys = LEAN_KEYS if keys is None else keys
    voiced = [s for s in sig if s["key"] in keys]
    dirs = {s["dir"] for s in voiced}
    if len(dirs) != 1:
        return {"lean": None, "sentence": "No lean either way.", "reasons": []}
    d = dirs.pop()
    top = sorted(voiced, key=lambda s: -(s.get("pct") or 0))[:2]
    return {"lean": "high" if d > 0 else "low",
            "sentence": "More likely toward the " + ("high" if d > 0 else "low") + " end.",
            "reasons": [s["text"] for s in top]}


# ----------------------------------------------------------- what would move it

COND_ORDER = ["C1", "C2", "C3", "C4", "C5", "C6"]
COND_WORDS = {"C1": "new construction", "C2": "fully remodeled",
              "C3": "updated, move-in ready", "C4": "dated but livable",
              "C5": "in need of major work", "C6": "not livable"}
GUESSED = ("inferred_weak", "inferred_strong", "none", None)


def _step(c: Optional[str], k: int) -> Optional[str]:
    if c not in COND_ORDER:
        return None
    i = COND_ORDER.index(c) + k
    return COND_ORDER[i] if 0 <= i < len(COND_ORDER) else None


class _Overlay:
    """The store as the run sees it, with some comps' condition set as if a
    person had rated them, and nothing written back."""

    def __init__(self, store, human: Optional[dict] = None):
        self._st, self._human = store, human or {}

    def get_human_rating(self, comp_id):
        if comp_id in self._human:
            return {"rating": {"condition_rating": self._human[comp_id],
                               "condition_confidence": "photos"},
                    "rating_status": "human_changed"}
        g = getattr(self._st, "get_human_rating", None)
        return g(comp_id) if g else None

    def get_rating(self, comp_id, key):
        if comp_id in self._human:
            return self.get_human_rating(comp_id)
        return self._st.get_rating(comp_id, key)

    def __getattr__(self, k):
        if k.startswith(("save_", "set_", "delete_", "clear_", "import_")):
            return lambda *a, **kw: None
        return getattr(self._st, k)


def _point(out: dict) -> Optional[float]:
    key = "arv" if out.get("premise") == "arv" else "market_as_is"
    return (out.get(key) or {}).get("point")


def what_ifs(deal: dict, out: dict, store, *, run: Optional[Callable] = None,
             limit: int = 4) -> dict:
    """{"base": point, "lower": [{text, value, delta, control}], "higher": [...]}.

    Every line is an actual re-run of the valuation with one fact changed."""
    if run is None:
        from comping.pipeline.run import run_deal as run
    key = "arv" if out.get("premise") == "arv" else "market_as_is"
    b = out.get(key) or {}
    if not b.get("point"):
        return {"base": None, "lower": [], "higher": []}
    base_deal = copy.deepcopy(deal)
    base_deal["best_effort"] = True

    def go(d: dict, human: Optional[dict] = None) -> Optional[float]:
        try:
            return _point(run(d, _Overlay(store, human), rate=False))
        except Exception:          # a re-run that fails is left out, never guessed
            return None

    base = go(base_deal)
    if not base:
        return {"base": None, "lower": [], "higher": []}
    lines = []

    def add(value, text, control=None, expect=0):
        # expect: the direction the change should move the value (-1, +1, 0 any).
        # A re-run that moves the other way (a reserve comp stepping in) does
        # not explain the doubt, so it is left out.
        if value and expect and (value - base) * expect < 0:
            return
        if value and abs(value - base) >= max(1000, base * 0.005):
            lines.append({"text": text.replace("$X", _k(value)), "value": round(value, -3),
                          "delta": round(value - base, -3), "control": control})

    subj = base_deal.get("subject") or {}
    sc = subj.get("condition")
    if key == "market_as_is" and sc and subj.get("condition_confidence") in GUESSED:
        for k, word in ((-1, "better"), (1, "worse")):
            c = _step(sc, k)
            if c:
                d = copy.deepcopy(base_deal)
                d["subject"]["condition"] = c
                add(go(d), f"If the house is {COND_WORDS[c]} (one step {word} than the "
                           f"{COND_WORDS[sc]} assumed): about $X.",
                    "Set its condition under Edit.", expect=-k)
    tc = subj.get("target_condition")
    if key == "arv" and tc:
        for k, word in ((-1, "above"), (1, "below")):
            c = _step(tc, k)
            if c and c != "C1":
                d = copy.deepcopy(base_deal)
                d["subject"]["target_condition"] = c
                add(go(d), f"If it is finished as {COND_WORDS[c]} (one level {word} the "
                           f"{COND_WORDS[tc]} planned): about $X.",
                    "Change the finish level.", expect=-k)
    guessed = [c for c in b.get("comps") or []
               if c.get("rating_status") in WEAK_STATUSES or
               c.get("condition_confidence") in ("inferred_weak", "none")]
    if guessed:
        names = [_street(c["address"]) for c in guessed]
        who = (names[0] if len(names) == 1 else
               ", ".join(names[:-1]) + " and " + names[-1] if len(names) <= 3 else
               f"the {len(names)} comps")
        for k, word in ((-1, "better"), (1, "worse")):
            human = {c["comp_id"]: _step(c.get("condition"), k) for c in guessed
                     if _step(c.get("condition"), k)}
            if human:
                add(go(base_deal, human),
                    f"If {who}, whose condition is guessed, {'was' if len(names) == 1 else 'were'} "
                    f"one step {word} than assumed: about $X.",
                    "Rate them under Comps used.", expect=k)
    from comping.compute.honesty import BSMT_CONFLICT_MARK
    bs = str((base_deal.get("subject_fact_sources") or {}).get("bsmt_finished_sf") or "")
    m = re.search(r"MLS total is ([\d,]+) sq ft over", bs)
    if BSMT_CONFLICT_MARK in bs and m:
        sf = float(m.group(1).replace(",", ""))
        d = copy.deepcopy(base_deal)
        d["subject"].setdefault("characteristics", {})["bsmt_finished_sf"] = sf
        add(go(d), f"If the lower level really is finished (about {sf:,.0f} sq ft, as the "
                   "listing says): about $X.", "Set the finished basement under Edit.", expect=1)
    comps = sorted(b.get("comps") or [], key=lambda c: c["adjusted"])
    if len(comps) >= 3:
        hiw = max(c.get("weight") or 0 for c in comps)
        spread = (comps[-1]["adjusted"] - comps[0]["adjusted"]) / b["point"]
        if hiw >= 0.4 or spread > 0.15:
            for c, word, e in ((comps[-1], "highest", -1), (comps[0], "lowest", 1)):
                d = copy.deepcopy(base_deal)
                d["candidates"] = [x for x in d.get("candidates") or []
                                   if x.get("comp_id") != c["comp_id"]]
                d["reserve_candidates"] = [x for x in d.get("reserve_candidates") or []
                                           if x.get("comp_id") != c["comp_id"]]
                add(go(d), f"Without {_street(c['address'])}, the {word} comp "
                           f"({_k(c['adjusted'])} after adjusting): about $X.", expect=e)
    lines.sort(key=lambda x: -abs(x["delta"]))
    lower = [x for x in lines if x["delta"] < 0][:limit]
    higher = [x for x in lines if x["delta"] > 0][:limit]
    return {"base": round(base, -3), "lower": lower, "higher": higher}


def position(deal: dict, out: dict, store, *, run: Optional[Callable] = None) -> dict:
    """The section's content for one run: lean, signals and the what-ifs."""
    sig = signals(out, deal.get("subject_fact_sources"))
    w = what_ifs(deal, out, store, run=run)
    return {"run_id": out.get("run_id"), "signals": sig, **lean(sig), **w}
