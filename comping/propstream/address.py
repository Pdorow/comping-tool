"""Match an address as a person types it to an address as PropStream lists it.

Nobody types an address the way a database spells it. `parse` breaks either
spelling into the same parts (house number, direction, street, street type,
unit, city, zip), `compare` says how far apart two addresses are, `best_match`
picks the listed one that is meant, and `queries` gives the other spellings
worth typing when the first finds nothing.

What may differ: abbreviations, punctuation, capitals, a missing direction,
street type, unit or zip, a small typo, a suburb filed under its post office
town. What may never differ: the house number, a stated direction (N is not S),
a stated unit, a numbered street, the state. Two equally good candidates are
never guessed between.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Optional

_DIRS = {"n": "n", "north": "n", "s": "s", "south": "s", "e": "e", "east": "e",
         "w": "w", "west": "w", "ne": "ne", "northeast": "ne", "nw": "nw", "northwest": "nw",
         "se": "se", "southeast": "se", "sw": "sw", "southwest": "sw"}

# every spelling -> the postal abbreviation
_TYPES = {}
for _abbr, _words in {
        "aly": "alley", "ave": "av aven avenue", "bnd": "bend", "blf": "bluff",
        "blvd": "bl boul boulevard", "cir": "circ circle", "ct": "crt court", "cres": "crescent",
        "cv": "cove", "xing": "crossing", "dr": "drv drive", "gln": "glen", "grn": "green",
        "hts": "heights", "hl": "hill", "hwy": "highway hiway", "holw": "hollow", "lndg": "landing",
        "ln": "la lane", "loop": "", "mnr": "manor", "mdws": "meadows", "pkwy": "pky pkway parkway",
        "pass": "", "path": "", "pl": "plc place", "plz": "plaza", "pt": "point", "rdg": "ridge",
        "rd": "road", "row": "", "run": "", "sq": "square", "st": "str street",
        "ter": "terr terrace", "trce": "trace", "trl": "tr trail", "vw": "view", "way": "wy",
}.items():
    for _w in [_abbr, *_words.split()]:
        _TYPES[_w] = _abbr

_ORDINALS = {w: n for n, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
    "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth "
    "twentieth".split(), 1)}
_NAME_WORDS = {"st": "saint", "mt": "mount", "ft": "fort"}

# Post office towns and the places whose houses are often filed under them. A
# house may be listed under any other town of its group. Kept to places that
# share house numbering or mail delivery: Elkhorn and Delavan both have a
# "100 Main St", so those two are not in one group.
_AREAS = [set(g.split(", ")) for g in (
    "milwaukee, west allis, wauwatosa, greenfield, greendale, hales corners, franklin, "
    "oak creek, saint francis, cudahy, south milwaukee, west milwaukee, glendale, shorewood, "
    "whitefish bay, fox point, bayside, brown deer, river hills",
    "madison, fitchburg, monona, middleton, maple bluff, shorewood hills, burke, blooming grove",
    "sun prairie, burke, bristol",
    "waukesha, pewaukee, brookfield, new berlin, genesee, delafield",
    "elkhorn, lafayette, sugar creek, geneva, spring prairie, la grange",
    "lake geneva, geneva, linn, bloomfield, lyons",
    "sheboygan, kohler, wilson, mosel",
)]

_STATES = ("al|ak|az|ar|ca|co|ct|de|dc|fl|ga|hi|id|in|ks|ky|la|me|md|ma|ms|mo|mt|ne|nv|nh|nj|nm|"
           "ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wy")
UNIT = r"(?:#|\b(?:unit|apt|apartment|ste|suite|no)\b)"
MAX_COST = 6


@lru_cache(maxsize=1)
def _known_cities() -> list:
    names = {c for g in _AREAS for c in g}
    try:
        data = json.loads((Path(__file__).parents[1] / "assessor" /
                           "accurate_municipalities.json").read_text(encoding="utf-8"))
        names |= {_city(n) for n in data.get("names") or []}
    except (OSError, ValueError):
        pass
    return sorted((n.split() for n in names if n), key=len, reverse=True)


@dataclass
class Address:
    number: str                       # "437", "w4748", "w239n1046", "120 1/2"
    direction: str = ""
    name: str = ""                    # comparable form, no spaces: "patricia", "12th", "cth h"
    type: str = ""
    unit: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    number_to: str = ""               # "9306-9308": the second number
    words: list = field(default_factory=list)      # street name as written, for retyping

    @property
    def numbered(self) -> bool:
        return self.name[:1].isdigit() or self.name.startswith(("cth ", "hwy "))

    def key(self) -> tuple:
        """The same house listed twice (with and without a zip) has one key."""
        return (self.number, self.direction, self.name, self.type, self.unit, self.city)


def _city(s: str) -> str:
    toks = re.sub(r"[^a-z ]", " ", (s or "").lower().replace(".", "")).split()
    if len(toks) > 2 and toks[0] in ("town", "city", "village") and toks[1] == "of":
        toks = toks[2:]
    if len(toks) > 1 and toks[-1] in ("town", "city", "village", "county"):
        toks = toks[:-1]
    return " ".join(_NAME_WORDS.get(t, t) for t in toks)


def _ordinal(n) -> str:
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _split_city(toks: list) -> tuple:
    """(street tokens, city) when no comma separates them: a known town at the
    end, else whatever words follow the last street type."""
    norm = [_NAME_WORDS.get(t, t) for t in toks]
    for c in _known_cities():
        k = len(toks) - len(c)
        if k >= 2 and norm[k:] == c and any(t not in _DIRS for t in toks[1:k]):
            if k >= 4 and toks[k - 2:k] in (["town", "of"], ["city", "of"], ["village", "of"]):
                k -= 2
            return toks[:k], " ".join(c)
    for k in range(len(toks) - 1, 1, -1):
        rest = toks[k + 1:]
        if toks[k] in _TYPES and rest and all(
                t.isalpha() and len(t) > 2 and t not in _DIRS for t in rest):
            return toks[:k + 1], _city(" ".join(rest))
    return toks, ""


def _highway(toks: list) -> str:
    """'County Road H', 'Cty Hwy H', 'CTH H' -> 'cth h'; 'State Road 11',
    'WI-11', 'Highway 11' -> 'hwy 11'. '' for an ordinary street."""
    s = " ".join(toks)
    road = r"(?:road|rd|highway|hwy|trunk(?: (?:highway|hwy))?|route|rte)"
    m = re.match(rf"(?:(?:county|cnty|cty|co) {road}|cth|{road}) ([a-z]{{1,2}})$", s)
    if m:
        return f"cth {m.group(1)}"
    m = re.match(rf"(?:(?:state|st|wi|wis|us|u s) (?:{road} )?|(?:sth|ush) |(?:highway|hwy) )(\d+)$", s)
    return f"hwy {m.group(1)}" if m else ""


def parse(text: Optional[str]) -> Optional[Address]:
    """None when the text is not a street address with a house number."""
    s = re.sub(r"\s*\n\s*", ", ", str(text or "").strip()).lower()
    s = re.sub(r"[.'’]", "", s).replace("&", " ")
    segs = [x.strip() for x in s.split(",") if x.strip()]
    if not segs:
        return None
    # state and zip, from the end
    zip_, state = "", ""
    while segs:
        last = re.sub(r"\s*\b(usa|united states)$", "", segs[-1]).strip()
        m = re.search(r"(?:^|\s)(\d{5})(?:-\d{4})?$", last)
        if m and not zip_ and (len(segs) > 1 or len(last.split()) > 3):
            zip_, last = m.group(1), last[:m.start()].strip()
        m = re.search(r"(?:^|\s)(wi|wis|wisconsin|il|illinois|mn|minnesota|ia|iowa|mi|michigan)$", last)
        if not m and len(segs) > 1:                  # any other state, only after a comma
            m = re.search(rf"(?:^|\s)({_STATES})$", last)
        if m and not state:
            state, last = m.group(1), last[:m.start()].strip()
        if last:
            segs[-1] = last
            break
        segs.pop()
    if not segs:
        return None
    state = {"wis": "wi", "wisconsin": "wi", "illinois": "il", "minnesota": "mn",
             "iowa": "ia", "michigan": "mi"}.get(state, state)
    street, rest = segs[0], segs[1:]
    unit = ""
    if rest:                                         # "210 Remer Rd, Unit 205, Elkhorn"
        m = re.match(rf"{UNIT}\s*([a-z0-9-]+)$", rest[0])
        if m or re.fullmatch(r"\d{1,4}[a-z]?", rest[0]):
            unit, rest = m.group(1) if m else rest[0], rest[1:]
    city = _city(rest[0]) if rest else ""

    m = re.search(rf"\s*{UNIT}\s*([a-z0-9-]+)(?=\s|$)", street)
    after = ""
    if m and m.start() > 0 and (street[m.start():].lstrip()[0] == "#"
                                or re.search(r"\d", m.group(1)) or len(m.group(1)) == 1):
        unit = unit or m.group(1)
        street, after = street[:m.start()], street[m.end():].strip()
        if after and not city:                       # "210 Remer Rd #205 Elkhorn"
            city = _city(after)

    # house number; "13206th St" is 1320 6th St with the space left out
    m = re.match(r"(\d+?)(1[1-3]th|[4-9]th|1st|2nd|3rd|[1-9]0th|1[4-9]th)\b", street)
    if m:
        full = m.group(1) + m.group(2)
        tail_ = next((x for n in (1, 2) for x in [full[:-2][-n:]]
                      if x[0] != "0" and _ordinal(x) == x + full[-2:]), "")
        if tail_ and len(full) - 2 > len(tail_):
            street = f"{full[:-2][:-len(tail_)]} {tail_}{full[-2:]}{street[len(full):]}"
    street = re.sub(r"^([nsew])\s*-?(\d+)\s*-?([nsew])\s*-?(\d+)\b", r"\1\2\3\4", street)   # W239 N1046
    street = re.sub(r"^([nsew])[\s-]+(\d+)\b", r"\1\2", street)                             # W 4748
    m = re.match(r"([nsew]\d+(?:[nsew]\d+)?|\d+)(?:-(\d+)|-?([a-z]))?(\s+1/2)?\s+(.+)$", street)
    if not m:
        return None
    number = re.sub(r"\d+", lambda d: str(int(d.group())), m.group(1)) + (" 1/2" if m.group(4) else "")
    number_to = ""
    if m.group(2):
        if number.isdigit() and int(m.group(2)) > int(number) and len(m.group(2)) == len(number):
            number_to = m.group(2)
        else:
            unit = unit or m.group(2)
    unit = unit or m.group(3) or ""
    toks = re.sub(r"[^a-z0-9 ]", " ", m.group(5)).split()
    if not city and not after:
        toks, city = _split_city(["0", *toks])
        toks = toks[1:]
    if not toks:
        return None

    def highway(ts):
        d = _DIRS.get(ts[0], "") if len(ts) > 2 else ""
        return _highway(ts[1:] if d else ts), d

    hw, d = highway(toks)
    if hw:
        return Address(number, d, hw, "", _unit(unit), city, state, zip_, number_to, toks)
    # a unit with no marker: "210 E Remer Rd 205"
    if len(toks) > 2 and not unit and toks[-2] in _TYPES and re.fullmatch(r"\d+[a-z]?|[a-z]", toks[-1]) \
            and toks[-1] not in _DIRS:
        unit, toks = toks[-1], toks[:-1]
    direction = ""
    if len(toks) > 1 and toks[0] in _DIRS and not (len(toks) == 2 and toks[1] in _TYPES):
        direction, toks = _DIRS[toks[0]], toks[1:]                   # but "North Ave" is a name
    if len(toks) > 2 and toks[-1] in _DIRS and toks[-2] in _TYPES and not direction:
        direction, toks = _DIRS[toks[-1]], toks[:-1]                 # "5th St N"
    type_ = ""
    if len(toks) > 1 and toks[-1] in _TYPES:
        type_, toks = _TYPES[toks[-1]], toks[:-1]
    return Address(number, direction, _name(toks), type_, _unit(unit), city, state, zip_,
                   number_to, toks)


def _unit(u: str) -> str:
    return re.sub(r"[^a-z0-9]", "", u or "").lstrip("0")


def _name(toks: list) -> str:
    s = " ".join(toks)
    if "martin luther king" in s or "mlk" in toks:
        return "martinlutherking"
    if len(toks) == 1:
        t = toks[0]
        if t in _ORDINALS:
            return _ordinal(_ORDINALS[t])
        m = re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", t)
        if m:
            return _ordinal(m.group(1))
    return "".join(_NAME_WORDS.get(t) or _TYPES.get(t, t) for t in toks)


def _typo(a: str, b: str) -> bool:
    """A slip of the keyboard, not another street: same first letter, one edit
    (two in a long name). A swap of two neighbouring letters is one edit."""
    longest = max(len(a), len(b))
    if longest < 5 or a[:1] != b[:1] or re.search(r"\d", a + b):
        return False
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            v = min(rows[-1][j] + 1, row[-1] + 1, rows[-1][j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                v = min(v, rows[-2][j - 2] + 1)
            row.append(v)
        rows.append(row)
    return rows[-1][-1] <= (2 if longest >= 8 else 1)


def compare(typed: Address, listed: Address) -> Optional[tuple]:
    """(cost, notes): 0 is the same address, each difference adds to the cost
    and a plain note. None when it is a different property."""
    cost, notes = 0, []

    def differs(points: int, note: str) -> None:
        nonlocal cost
        cost += points
        notes.append(note)

    if (typed.state or "wi") != (listed.state or typed.state or "wi"):
        return None
    a, b = {typed.number, typed.number_to} - {""}, {listed.number, listed.number_to} - {""}
    same_city = bool(typed.city) and typed.city == listed.city
    if not a & b:
        # a rural grid letter left off: 4748 for W4748, only within the named town
        if same_city and re.sub(r"^[nsew](?=\d+$)", "", listed.number) == typed.number:
            differs(4, f"the house number is {listed.number.upper()}")
        else:
            return None
    if typed.unit != listed.unit:
        if typed.unit:
            return None                 # another unit, or only the building
        differs(2, f"it is unit {listed.unit.upper()}")
    if typed.direction != listed.direction:
        if typed.direction and listed.direction:
            return None
        differs(2, f"it has {listed.direction.upper()} in the street name" if listed.direction
                else f"it has no {typed.direction.upper()} in the street name")
    if typed.type != listed.type and typed.type and typed.name + typed.type == listed.name:
        typed = replace(typed, name=listed.name, type="")       # "415 Sunny Hill" for Sunny Hill Dr
    if typed.name != listed.name:
        if typed.numbered or listed.numbered or not _typo(typed.name, listed.name):
            return None
        differs(4, "the street name is spelled differently")
    if typed.type != listed.type and typed.name != "martinlutherking":
        if typed.type and listed.type:
            if typed.numbered:          # 12th St and 12th Pl are both real streets
                return None
            differs(4, f"the street ends in {listed.type.title()}, not {typed.type.title()}")
        else:
            differs(1, "")
    if not same_city:
        if not typed.city or not listed.city:
            if typed.zip and listed.zip and typed.zip != listed.zip:
                return None
            differs(1, "")
        elif _typo(typed.city, listed.city):
            differs(1, "")
        elif (typed.zip and typed.zip == listed.zip) or \
                any(typed.city in g and listed.city in g for g in _AREAS):
            differs(3, f"it is listed under {listed.city.title()}, not {typed.city.title()}")
        else:
            return None
    elif typed.zip and listed.zip and typed.zip != listed.zip:
        differs(1, f"the zip is {listed.zip}")
    return (cost, [n for n in notes if n]) if cost <= MAX_COST else None


@dataclass
class Match:
    index: int
    cost: int
    notes: list


def best_match(typed: str, texts: list) -> tuple:
    """(Match or None, [indexes of equally good different houses]). With two or
    more equally good houses there is no match: a person has to say which."""
    t = parse(typed)
    if t is None:
        return None, []
    best: dict = {}
    for i, text in enumerate(texts):
        a = parse(text)
        c = compare(t, a) if a else None
        if c and (a.key() not in best or c[0] < best[a.key()].cost):
            best[a.key()] = Match(i, *c)
    if not best:
        return None, []
    low = min(m.cost for m in best.values())
    top = [m for m in best.values() if m.cost == low]
    return (top[0], []) if len(top) == 1 else (None, [m.index for m in top])


def contradicts(chosen: str, opened: str) -> bool:
    """The property that opened is plainly not the one chosen from the list."""
    a, b = parse(chosen), parse(opened)
    if a is None or b is None:
        return False
    return (not ({a.number, a.number_to} - {""}) & ({b.number, b.number_to} - {""})
            or bool(a.unit and b.unit and a.unit != b.unit)
            or bool(a.direction and b.direction and a.direction != b.direction)
            or (a.name != b.name and not _typo(a.name, b.name)))


def queries(typed: str) -> list:
    """What to type into the search box, in order: the address as given, then
    the usual postal spelling, then less and less of it."""
    out = [" ".join(str(typed or "").split())]
    a = parse(typed)
    if a is None:
        return out
    num, d = a.number.upper(), a.direction.upper()
    tail = ", ".join(x for x in (a.city.title(), "WI" if a.state in ("", "wi") else a.state.upper()) if x)
    cap = lambda ws: " ".join(w if w[:1].isdigit() else w.capitalize() for w in ws)  # noqa: E731
    if a.name.startswith("cth "):
        x = a.name[4:].upper()
        names = [f"County Road {x}", f"County Highway {x}", f"Highway {x}"]
    elif a.name.startswith("hwy "):
        x = a.name[4:]
        names = [f"State Road {x}", f"State Highway {x}", f"Highway {x}", f"US Highway {x}"]
    elif a.name[:1].isdigit():
        names = [a.name]
    else:
        names = [cap(a.words)]
        swap = {"st": "saint", "saint": "st", "mt": "mount", "mount": "mt", "ft": "fort", "fort": "ft"}
        if any(w in swap for w in a.words):
            names.append(cap([swap.get(w, w) for w in a.words]))
    join = lambda *xs: " ".join(x for x in xs if x)  # noqa: E731
    typ = a.type.title()
    for n in names:
        street = join(num, d, n, typ)
        if a.unit:
            out += [f"{street} Unit {a.unit.upper()}, {tail}", f"{street} #{a.unit.upper()}, {tail}"]
        out.append(f"{street}, {tail}")
    out.append(join(num, d, names[0], typ))          # any town
    out.append(join(num, names[0]))                  # any direction or street type
    if not a.numbered and len(a.name) >= 6:
        out.append(join(num, cap(a.words)[:5].strip()))      # a typo later in the name
    seen: set = set()
    return [q for q in out if not (q.lower() in seen or seen.add(q.lower()))]
