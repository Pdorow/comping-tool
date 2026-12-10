"""Condition at sale (C1-C6) without photos: a low-confidence fallback.

Used only when a comp has no photo rating (photos down, none captured). It is
rule-based and makes no API calls. Evidence, in order:

1. the MLS listing description for that sale (keyword phrases: "fully
   remodeled", "new kitchen", "needs work", "as-is", "handyman", ...), only if
   the listing date is within a year before the sale (or 45 days after, for
   date lag), so an old or later listing does not speak for this sale;
2. assessor permits dated in the 3 years before the sale (remodel/kitchen/bath
   permits count as remodel evidence; roof/furnace/etc. as upkeep);
3. year built (age at sale);
4. assessor kitchen/bath condition as a weak prior.

Result source is "listing_text" when the listing gave evidence phrases, else
"assessor_prior". Confidence is always "low". Every phrase used is returned in
`evidence`, so a reviewer can see why. A rating from the prior alone is not
enough to use a comp for ARV (the screen keeps it support-only).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional

CONDITIONS = ["C1", "C2", "C3", "C4", "C5", "C6"]
LISTING_BEFORE_DAYS = 365
LISTING_AFTER_DAYS = 45
PERMIT_YEARS = 3

_P = lambda *xs: re.compile("|".join(xs), re.I)  # noqa: E731

C5_NEG = _P(r"\bfixer\b", r"major repair", r"needs (a lot|major|extensive)", r"cash only",
            r"\bnot fha\b", r"won'?t qualify", r"\bgut job\b", r"tear ?down",
            r"contractor special", r"\bfire damage", r"structural (issue|damage)")
C4_NEG = _P(r"needs (some )?(work|updating|updates|tlc)", r"\bas[- ]is\b", r"\btlc\b",
            r"handyman", r"\binvestors?\b", r"estate sale", r"bring your (ideas|vision)",
            r"make it your own", r"sweat equity", r"original (kitchen|bath|condition|cabinets)",
            r"\bdated\b", r"(lots|tons|plenty|full) of potential", r"potential to make", r"cosmetic (work|updates) needed", r"priced to sell")
FULL_REMODEL = _P(r"(completely|fully|totally|entirely|extensively|beautifully)\s+"
                  r"(remodel|renovat|rehab|updat|restor)\w*",
                  r"(complete|full|total|whole[- ]house)\s+(remodel|renovation|rehab|update)",
                  r"top[- ]to[- ]bottom", r"\bgutted\b", r"like new", r"everything (is )?new",
                  r"\ball new\b")
NEW_BUILD = _P(r"new construction", r"brand[- ]new home", r"never (been )?lived in")
KITCHEN = _P(r"(new|remodeled|renovated|updated|newer)\s+(\w+\s+){0,2}kitchen",
             r"kitchen\s+(was\s+|has been\s+)?(remodeled|renovated|updated)",
             r"\bquartz\b", r"\bgranite\b", r"new cabinet", r"newer counter")
BATH = _P(r"(new|newly remodeled|remodeled|renovated|updated)\s+(\w+\s+){0,2}(bath|bathroom)s?\b",
          r"bath(room)?s?\s+(was\s+|were\s+|have been\s+)?(remodeled|renovated|updated)")
SURFACE = _P(r"new(er)?\s+(lvp|flooring|floors|carpet|appliances|paint|windows|siding)",
             r"\blvp\b", r"fresh(ly)? paint", r"newly painted", r"stainless( steel)? appliances",
             r"\bss appliances\b", r"modern updates", r"numerous updates", r"many updates",
             r"newly finished")
UPKEEP = _P(r"new(er)? (roof|furnace|water heater|hvac|a/?c|central air)",
            r"roof (was )?(replaced|installed)")
MAINTAINED = _P(r"well[- ](maintained|kept|cared)", r"beautifully (maintained|cared)",
                r"meticulous", r"immaculate", r"pride of ownership", r"move[- ]in ready",
                r"turn[- ]?key", r"cared[- ]for")
MULTI_UNIT = _P(r"\bduplex\b", r"side[- ]by[- ]side", r"\btwo units\b", r"\b2 units\b",
                r"upper and lower (unit|flat)s?", r"\btriplex\b", r"\bfourplex\b")
REMODEL_PERMIT = _P(r"remodel", r"alteration", r"kitchen", r"bath", r"renovat", r"addition")


def _d(v) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _hits(rx: re.Pattern, text: str) -> list[str]:
    return [m.group(0).strip() for m in rx.finditer(text or "")]


def says_multi_unit(text: Optional[str]) -> Optional[str]:
    """The phrase if the listing text describes a multi-unit building, else None."""
    m = MULTI_UNIT.search(text or "")
    return m.group(0) if m else None


def listing_speaks_for_sale(listing_date, sale_date) -> bool:
    ld, sd = _d(listing_date), _d(sale_date)
    if ld is None or sd is None:
        return False
    return sd - timedelta(days=LISTING_BEFORE_DAYS) <= ld <= sd + timedelta(days=LISTING_AFTER_DAYS)


def _shift(c: str, n: int) -> str:
    i = min(max(CONDITIONS.index(c) + n, 0), len(CONDITIONS) - 1)
    return CONDITIONS[i]


def assessor_prior(sale_date, year_built: Optional[int], assessor: Optional[dict]) -> tuple[Optional[str], list[str]]:
    """(rating, evidence) from age at sale and assessor kitchen/bath condition."""
    ev: list[str] = []
    sd = _d(sale_date)
    if year_built is None or sd is None:
        return None, ev
    age = sd.year - int(year_built)
    c = "C2" if age <= 5 else ("C3" if age <= 15 else "C4")
    ev.append(f"age {age} at sale -> {c}")
    a = assessor or {}
    good = sum(1 for k in ("kitchen_condition", "bath_condition")
               if re.search(r"good|excellent", str(a.get(k) or ""), re.I))
    bad = sum(1 for k in ("kitchen_condition", "bath_condition")
              if re.search(r"fair|poor|unsound", str(a.get(k) or ""), re.I))
    if good == 2:
        c = _shift(c, -1)
        ev.append("assessor kitchen and bath Good or better: one step better")
    elif bad:
        c = _shift(c, +1)
        ev.append("assessor kitchen/bath Fair or Poor: one step worse")
    elif a.get("kitchen_condition"):
        ev.append(f"assessor kitchen {a.get('kitchen_condition')}, bath "
                  f"{a.get('bath_condition')} (no shift)")
    return c, ev


def rate_condition(text: Optional[str], *, listing_date=None, sale_date=None,
                   year_built: Optional[int] = None,
                   assessor: Optional[dict] = None) -> dict:
    """Condition at sale from listing text, permits, age and the assessor prior.

    Returns {condition, source, confidence, evidence, prior}. condition is None
    only when nothing at all is known (no text evidence, no year built)."""
    prior, prior_ev = assessor_prior(sale_date, year_built, assessor)
    sd = _d(sale_date)
    ev: list[str] = []
    use_text = bool(text) and listing_speaks_for_sale(listing_date, sale_date)
    if text and not use_text:
        ev.append("listing text not used: listing date not within a year of the sale")
    t = text if use_text else ""

    c5, c4 = _hits(C5_NEG, t), _hits(C4_NEG, t)
    full, new = _hits(FULL_REMODEL, t), _hits(NEW_BUILD, t)
    kit, bath, surf = _hits(KITCHEN, t), _hits(BATH, t), _hits(SURFACE, t)
    upk, kept = _hits(UPKEEP, t), _hits(MAINTAINED, t)

    # permits in the 3 years before the sale
    rp, up = [], []
    for p in (assessor or {}).get("permits") or []:
        pd = _d(p.get("date"))
        if pd and sd and sd - timedelta(days=365 * PERMIT_YEARS) <= pd <= sd:
            (rp if REMODEL_PERMIT.search(p.get("details") or "") else up).append(
                f"permit {p['date']} {p.get('details')}")

    text_ev = c5 + c4 + full + new + kit + bath + surf + upk + kept
    age = (sd.year - int(year_built)) if (sd and year_built is not None) else None
    remodel_items = len(set(kit)) + len(set(bath)) + len(set(surf)) + len(rp)
    c: Optional[str] = None
    if c5:
        c = "C5"
    elif c4 and not (kit and bath) and not full:
        c = "C4"
    elif new and age is not None and age <= 1:
        c = "C1"
    elif full or (kit and bath):
        c = "C2"
    elif kit or bath or remodel_items >= 2:
        c = "C3"
    elif kept or surf or upk:
        c = "C3" if (surf or (age is not None and age <= 20)) else "C4"
    if c is not None and age is not None and age <= 5 and c in ("C3", "C4") and not (c5 or c4):
        c = "C2"
        ev.append(f"built {year_built}: {age} years old at sale")

    if c is not None and text_ev:
        ev = [f'"{x}"' for x in dict.fromkeys(text_ev)] + rp + up + ev
        return {"condition": c, "source": "listing_text", "confidence": "low",
                "evidence": ev, "prior": prior}
    ev = ev + rp + up + prior_ev
    return {"condition": prior, "source": "assessor_prior", "confidence": "low",
            "evidence": ev, "prior": prior}


# ------------------------------------------- listing words against a photo rating

# clear distress wording: the seller says the house needs work
DISTRESS = _P(r"\btlc\b", r"needs (some |a little |lots of |a lot of )?(work|updating|updates|repairs?|tlc|love)",
              r"\bsold as[- ]is\b", r"\bas[- ]is\b", r"investor special", r"handyman( special)?",
              r"diamond in the rough", r"\bfixer(-| )?(upper)?\b", r"bring your (ideas|vision|tools)",
              r"sweat equity", r"contractor special", r"rehab (project|opportunity)",
              r"needs? (a )?(full |complete )?(rehab|renovation|remodel|gut)",
              r"estate sale.{0,40}as[- ]is", r"roll up your sleeves", r"project (house|home)")
# clear renovation wording
RENOVATED = _P(r"(completely|fully|totally|entirely|extensively)\s+(remodel|renovat|rehab|updat)\w*",
               r"(complete|full|total|whole[- ]house)\s+(remodel|renovation|rehab)",
               r"top[- ]to[- ]bottom", r"\bgutted\b", r"everything (is )?new", r"\ball new\b")
# soft phrases: also used for a dated but sound house ("bring your ideas",
# "as-is"); with STRICT_WORDS on, soft phrases alone move a rating only when no
# upkeep praise sits in the same listing (a strong phrase always counts)
SOFT_DISTRESS = _P(r"\bsold as[- ]is\b", r"\bas[- ]is\b", r"bring your (ideas|vision|tools)",
                   r"estate sale.{0,40}as[- ]is", r"project (house|home)")
# praise of the finish and upkeep (round 5: mechanicals such as a newer
# furnace, windows or roof are not praise of the finish, and bare "newer" /
# "updates" no longer count: "add your own updates" is the opposite of praise)
PRAISE = _P(r"move[- ]in (ready|now)", r"\bmove right in\b", r"well[- ](maintained|cared)",
            r"meticulous", r"pride of ownership", r"\bgorgeous\b", r"turn[- ]?key",
            r"\bpristine\b", r"\bimmaculate\b",
            r"(updated|remodeled|renovated|new|newer)\s+(\w+\s+){0,2}(kitchen|bath(room)?s?|flooring|floors|cabinets|counters?)")
# dated-house wording (round 5): soft; it moves a C4 photo rating to C5 only
# together with the photos (the rater says the finishes are fully dated)
DATED = _P(r"unlock (the|its|this home'?s?) potential", r"(lots|tons|plenty|full) of potential",
           r"add(ing)? your (own )?(personal )?(style|touch(es)?|updates|finishes|flair)",
           r"bring your (ideas|vision|tools)", r"\binvestors?\b",
           r"hardwood\w*( floors?)?( \w+){0,3} (beneath|under) (the )?carpet",
           r"original (kitchen|bath(room)?s?|cabinets|condition)", r"\bdated\b",
           r"make (it|this (one|home|house)?) your own", r"update (it )?to your (taste|liking)",
           r"cosmetic (work|updates?|updating) needed", r"needs? (some )?cosmetic")
STRICT_WORDS = True       # round 4: on (Paul, 2026-12-10)
# a negation shortly before the phrase cancels it ("no TLC needed", "not a fixer")
_NEG = re.compile(r"\b(no|not|without|never|zero|none|doesn'?t|don'?t|isn'?t|nothing)\b[\w\s'-]{0,25}$", re.I)
# ... and so does a phrase followed by "needed? no" style wording
_NEG_AFTER = re.compile(r"^\W{0,3}(needed\W+)?(not|none)\b", re.I)


def _live_hits(rx: re.Pattern, text: str) -> list[str]:
    out = []
    for m in rx.finditer(text or ""):
        before = text[max(0, m.start() - 30):m.start()]
        after = text[m.end():m.end() + 12]
        if _NEG.search(before) or _NEG_AFTER.search(after):
            continue
        out.append(m.group(0).strip())
    return out


# round 5: dated wording + fully dated photos: C4 -> C5. Off: on the seen
# houses it fixed half of one miss (2400 S 100th) and made a new one of the
# same size (2910 W Mitchell); it stays a flag and a point of doubt
DATED_STEP = False


def listing_check(rating: Optional[str], confidence: Optional[str], text: Optional[str],
                  dated: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """(condition, note) after weighing a photo rating against the listing words
    for the same sale. Clear distress wording pulls a rating of C4 or better
    one step down (C5 wording: never better than C5). Clear renovation
    wording lifts a C4 or worse one step only when the photos did not show the
    house fully (confidence below "photos"). note is None when nothing changed,
    or a "flag only" note when soft wording was set aside (STRICT_WORDS).
    dated is the photo rater's dated_level ("fully_dated", ...): soft or dated
    wording with no finish praise moves a C4 to C5 only when the photos also
    say the finishes are fully dated (DATED_STEP); the note then starts
    "dated:" (words and photos agree, so it is no conflict)."""
    if not rating or rating not in CONDITIONS or not text:
        return rating, None
    bad = _live_hits(DISTRESS, text)
    flag = None
    if STRICT_WORDS and bad:
        soft = set(_live_hits(SOFT_DISTRESS, text))
        if set(bad) <= soft:
            # round 5: soft phrases alone ("as-is", "bring your ideas") are
            # dated-house wording, not distress: they move a rating only with
            # the photos (fully dated finishes, below); otherwise a flag
            flag = ("flag only: the listing says "
                    + ", ".join(f'"{x}"' for x in dict.fromkeys(bad))
                    + f" (soft wording); the photo rating {rating} stands")
            bad = []
    major = _live_hits(C5_NEG, text)
    good = _live_hits(RENOVATED, text)
    i = CONDITIONS.index(rating)
    if (bad or major) and not good:
        new = _shift(rating, +1) if i <= CONDITIONS.index("C4") else rating
        if major and CONDITIONS.index(new) < CONDITIONS.index("C5"):
            new = "C5"
        if new != rating:
            words = ", ".join(f'"{x}"' for x in dict.fromkeys(major + bad))
            return new, (f"photos said {rating}, but the listing says {words}: "
                         f"counted as {new}")
        return rating, None
    if rating == "C4" and dated == "fully_dated" and not good and not _live_hits(PRAISE, text):
        dw = _live_hits(DATED, text) + _live_hits(SOFT_DISTRESS, text)
        if dw:
            words = ", ".join(f'"{x}"' for x in dict.fromkeys(dw))
            if DATED_STEP:
                return "C5", (f"dated: the photos show fully dated finishes and the listing "
                              f"says {words}: counted as C5")
            flag = (f"flag only: dated: the photos show fully dated finishes and the listing "
                    f"says {words}; kept at C4 (a full C5 step was right on one seen house "
                    "and wrong on the other)")
    if good and not (bad or major) and confidence != "photos" and i >= CONDITIONS.index("C4"):
        new = _shift(rating, -1)
        words = ", ".join(f'"{x}"' for x in dict.fromkeys(good))
        return new, (f"photos said {rating} without showing the whole house, and the listing "
                     f"says {words}: counted as {new}")
    return rating, flag


def strong_distress(text: Optional[str]) -> list[str]:
    """Distress phrases that override a photo rating on their own (TLC, needs
    work, fixer, handyman, investor special, diamond in the rough, ... and the
    C5 wording); soft phrases ("as-is", "bring your ideas") are not counted."""
    if not text:
        return []
    soft = set(_live_hits(SOFT_DISTRESS, text))
    hits = [h for h in _live_hits(DISTRESS, text) if h not in soft] + _live_hits(C5_NEG, text)
    return list(dict.fromkeys(hits))


def dated_words(text: Optional[str]) -> list[str]:
    """Dated-house or soft wording with no finish praise in the same listing
    (round 5): the listings whose photo rating needs the finish-datedness read."""
    if not text or _live_hits(PRAISE, text) or _live_hits(RENOVATED, text):
        return []
    return list(dict.fromkeys(_live_hits(DATED, text) + _live_hits(SOFT_DISTRESS, text)))
