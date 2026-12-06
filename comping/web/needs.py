"""What the tool needs from the person, as things they can act on.

The page turns each item into a control (a number box, a condition picker, a
one-click choice) so a stopped run reads as "answer these" rather than as a
log. Everything here is derived from the last run's output and the deal file.
"""
from __future__ import annotations

import re
from typing import Optional

COND_NAME = {"C1": "New construction", "C2": "Fully remodeled", "C3": "Updated, move-in ready",
             "C4": "Dated but livable", "C5": "Needs major work", "C6": "Not livable"}

# the pipeline's subject-gate labels -> form field, question, unit
FACT_QUESTIONS = {
    "GLA": ("gla_sf", "How many square feet above ground?", "sq ft"),
    "full baths": ("baths_full", "How many full baths?", ""),
    "half baths": ("baths_half", "How many half baths?", ""),
    "finished basement sf": ("bsmt_finished_sf",
                             "How much of the basement is finished? Enter 0 if none.", "sq ft"),
    "garage stalls": ("garage_stalls", "How many garage stalls? Enter 0 if none.", ""),
}
UNRATED = re.compile(r"condition from the assessor prior only|no condition rating at sale")
STEP = re.compile(r"condition (C\d) differs from the subject's (C\d) and there is no supported rate")
GATE = re.compile(r"subject gate: subject (.+?) unknown for the")
MAX_RATE_ASKS = 4


def _street(addr: Optional[str]) -> str:
    return str(addr or "").split(",")[0]


def build_needs(out: Optional[dict], deal: dict, ratings: dict, *, has_capture: bool,
                premise: str) -> list[dict]:
    """Ordered list of {kind, ...}. Kinds: pull (no sales yet), fact (a number
    about this house), condition_now, scope (after-repair plan), rate (a sale's
    condition), lower_target (value at the condition the comps support), text."""
    if not has_capture:
        return [{"kind": "pull"}]
    if out is None:
        return [{"kind": "run"}]
    if out.get("status") != "needs_human":
        return []
    needs: list[dict] = []
    reasons = [r for r in (out.get("escalation_reasons") or []) if isinstance(r, str)]
    handled = set()
    for i, r in enumerate(reasons):
        m = GATE.search(r)
        if m:
            handled.add(i)
            for label in [x.strip() for x in m.group(1).split(",")]:
                q = FACT_QUESTIONS.get(label)
                if q:
                    needs.append({"kind": "fact", "field": q[0], "question": q[1], "unit": q[2]})
                else:
                    needs.append({"kind": "text", "text": f"This house's {label} is not known."})
        elif "subject as-is condition unknown" in r:
            handled.add(i)
            needs.append({"kind": "condition_now"})
        elif r.startswith("R19"):
            handled.add(i)
            needs.append({"kind": "scope", "need_target": "target condition" in r,
                          "need_plan": "written rehab scope" in r})

    cands = [c for c in (out.get("candidates") or []) if isinstance(c, dict)]
    steps: dict = {}
    unrated = []
    for c in cands:
        reason = c.get("reason") or ""
        info = ratings.get(c.get("comp_id")) or {}
        if UNRATED.search(reason) and not (info.get("rating") or {}).get("kind") == "owner":
            unrated.append({"kind": "rate", "comp_id": c.get("comp_id"),
                            "address": _street(c.get("address")) or c.get("comp_id"),
                            "guess": info.get("guess"), "guess_source": info.get("guess_source"),
                            "evidence": info.get("evidence") or [],
                            "remarks": info.get("remarks")})
        m = STEP.search(reason)
        if m:
            steps.setdefault((m.group(1), m.group(2)), []).append(_street(c.get("address")))
    r1 = next((i for i, r in enumerate(reasons) if r.startswith("R1 ")), None)
    if r1 is not None and (unrated or steps):
        handled.add(r1)
    if premise == "arv":
        for (frm, to), names in sorted(steps.items(), key=lambda kv: -len(kv[1])):
            needs.append({"kind": "lower_target", "from": to, "to": frm,
                          "from_name": COND_NAME.get(to, to), "to_name": COND_NAME.get(frm, frm),
                          "count": len(names), "examples": names[:3]})
            break
    needs.extend(unrated[:MAX_RATE_ASKS])
    if len(unrated) > MAX_RATE_ASKS:
        needs.append({"kind": "text", "text": f"{len(unrated) - MAX_RATE_ASKS} more sales have no "
                      "condition rating. They are listed under Sales left out."})
    for i, r in enumerate(reasons):
        if i not in handled:
            needs.append({"kind": "text", "raw": r})
    return needs
