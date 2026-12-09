"""House style: ranch, 1.5 story, 2 story, bi-level, split level.

Read only from evidence that says it plainly: an assessor style or story
height, PropStream's construction style or stories, listing words that name a
style ("bi-level", "split level", "raised ranch", "2 story home"), or a
PropStream row that says 2 stories (its "1" also stands for 1.5 stories and
for unknown, so it is never read as a ranch). Anything thinner stays unknown.

Pure: no I/O.
"""
from __future__ import annotations

import re
from typing import Optional

RANCH, ONE_HALF, TWO, BI, SPLIT = "ranch", "1.5_story", "2_story", "bi_level", "split_level"
STYLES = (RANCH, ONE_HALF, TWO, BI, SPLIT)
LABEL = {RANCH: "ranch", ONE_HALF: "1.5 story", TWO: "2 story", BI: "bi-level",
         SPLIT: "split level"}
CHOICE = {RANCH: "Ranch (1 story)", ONE_HALF: "1.5 story", TWO: "2 story",
          BI: "Bi-level / raised ranch", SPLIT: "Split / tri-level"}
LOWER_LEVEL_STYLES = (BI, SPLIT)    # much of the living area is in the lower level

_BI = re.compile(r"\bbi[- ]?level\b|\braised[- ]ranch\b|\bsplit[- ](entry|foyer)\b", re.I)
_SPLIT = re.compile(r"\b(tri|multi)[- ]?level\b|\bsplit[- ]?level\b|\bquad[- ]?level\b", re.I)
_HALF = re.compile(r"\bcape cod\b|\b1\.5[- ]?stor|\b1 1/2[- ]?stor|\bone and a half\b|"
                   r"\bstory and a half\b|\b1 story w/ ?attic\b|\bbungalow\b", re.I)
_RANCH = re.compile(r"\branch\b|\brambler\b|\b(1|one|single)[- ]?stor(y|ey)\b", re.I)
_TWO = re.compile(r"\bcolonial\b|\b(2|two|2\.5)[- ]?stor(y|ey)\b(?!\s+(foyer|entry|great|"
                  r"living|ceiling|family|room|windows|fireplace|garage|deck|addition))", re.I)


def from_text(text) -> Optional[str]:
    """A style named in words, or None (also when the words name two styles)."""
    t = str(text or "")
    if not t.strip():
        return None
    if _BI.search(t):
        return BI
    if _SPLIT.search(t):
        return SPLIT
    hits = {s for s, rx in ((ONE_HALF, _HALF), (TWO, _TWO), (RANCH, _RANCH)) if rx.search(t)}
    if ONE_HALF in hits:                 # "1 story w/attic", "cape cod": not a plain ranch
        hits.discard(RANCH)
    return hits.pop() if len(hits) == 1 else None


def from_stories(n) -> Optional[str]:
    try:
        f = float(n)
    except (TypeError, ValueError):
        return None
    if f <= 0:
        return None
    return RANCH if f < 1.25 else ONE_HALF if f < 1.75 else TWO


def style_of(*, rec: Optional[dict] = None, detail: Optional[dict] = None,
             row: Optional[dict] = None) -> tuple[Optional[str], Optional[str]]:
    """(style, source) from the strongest plain evidence; (None, None) when
    nothing says it reliably."""
    rec, detail, row = rec or {}, detail or {}, row or {}
    if rec.get("found", True):
        s = from_text(rec.get("style"))
        if s:
            return s, "assessor style"
    s = from_text(str(detail.get("constructionStyle") or "").replace("\\", " "))
    if s:
        return s, "PropStream style"
    words = from_text(detail.get("details"))
    if words in LOWER_LEVEL_STYLES:      # a bi-level or split is said only in words
        return words, "listing text"
    if rec.get("found", True):
        s = from_stories(rec.get("stories"))
        if s:
            return s, "assessor story height"
    s = from_stories(detail.get("stories"))
    if s:
        return s, "PropStream stories"
    if words:
        return words, "listing text"
    try:
        if float(row.get("stories") or 0) >= 2:
            return TWO, "PropStream stories"
    except (TypeError, ValueError):
        pass
    return None, None
