"""Helpers shared by the assessor sources: street addresses, parcels, owner scrub."""
from __future__ import annotations

import re
from typing import Optional

# Street type spellings -> one canonical form (Milwaukee writes AV, BL, LA, WY ...).
_TYPES = {
    "AVENUE": "AV", "AVE": "AV", "AV": "AV", "STREET": "ST", "ST": "ST",
    "BOULEVARD": "BL", "BLVD": "BL", "BL": "BL", "LANE": "LA", "LN": "LA", "LA": "LA",
    "DRIVE": "DR", "DR": "DR", "ROAD": "RD", "RD": "RD", "COURT": "CT", "CT": "CT",
    "PLACE": "PL", "PL": "PL", "WAY": "WY", "WY": "WY", "WA": "WY", "TERRACE": "TR", "TER": "TR",
    "TERR": "TR", "TR": "TR", "CIRCLE": "CR", "CIR": "CR", "CR": "CR",
    "PARKWAY": "PK", "PKWY": "PK", "PK": "PK", "HIGHWAY": "HY", "HWY": "HY", "HY": "HY",
    "TRACE": "TR", "TRCE": "TR", "TRAIL": "TL", "TRL": "TL", "TL": "TL", "PASS": "PS", "PS": "PS", "RUN": "RN",
    "CROSSING": "XING", "XING": "XING", "SQUARE": "SQ", "SQ": "SQ", "ALLEY": "AL",
}
_DIRS = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W", "N": "N", "S": "S",
         "E": "E", "W": "W"}

# Fields that name or locate an owner; never kept from any source.
OWNER_KEY = re.compile(r"owner|reportname|^name(first|last|mid)$|taxpayer|mail", re.I)


def street_type(t: Optional[str]) -> str:
    t = re.sub(r"[^A-Z]", "", (t or "").upper())
    return _TYPES.get(t, t)


def parse_street(address: Optional[str]) -> Optional[dict]:
    """'2414 N 50th St, Milwaukee, WI' -> {num, dir, name, type, unit}. None
    when there is no house number."""
    s = (address or "").split(",")[0].upper().replace(".", " ")
    s = re.sub(r"\s+(APT|UNIT|#|STE)\s*\S+$", "", s)
    toks = s.split()
    if len(toks) > 1 and re.match(r"^[NSEW]\d+$", toks[0]) and re.match(r"^[NSEW]\d+$", toks[1]):
        toks = [toks[0] + toks[1]] + toks[2:]                   # 'W239 N1046' -> 'W239N1046'
    if toks and re.match(r"^[NSEW]\d+[NSEW]\d+$", toks[0]):   # Waukesha grid: N27W27000
        return {"num": toks[0], "dir": "", "name": " ".join(
            t for t in toks[1:-1] if t) if len(toks) > 2 and toks[-1] in _TYPES else " ".join(toks[1:]),
            "type": _TYPES.get(toks[-1], "") if len(toks) > 2 else ""}
    m = re.match(r"^(\d+)(?:[A-Z]|-+[A-Z]|-\d+[A-Z]?)?$", toks[0]) if toks else None
    if not m:                                   # 9306-9308, 9324--A, 12B are fine
        return None
    num, rest = m.group(1), toks[1:]
    d = ""
    if len(rest) > 1 and rest[0] in _DIRS:
        d, rest = _DIRS[rest[0]], rest[1:]
    t = ""
    if len(rest) > 1 and rest[-1] in _TYPES:
        t, rest = _TYPES[rest[-1]], rest[:-1]
    return {"num": num, "dir": d, "name": " ".join(rest), "type": t}


def street_key(num, d, name) -> tuple:
    """Match key that ignores the street type (types are spelled many ways)."""
    return (str(int(num)) if str(num or "").isdigit() else str(num or ""),
            (d or "").upper(), re.sub(r"\s+", " ", (name or "").upper().strip()))


def digits(p: Optional[str]) -> str:
    return re.sub(r"\D", "", str(p or ""))


def scrub(rec: dict) -> dict:
    """A copy of a raw source row without owner fields."""
    return {k: v for k, v in rec.items() if not OWNER_KEY.search(k)}
