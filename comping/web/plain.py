"""Plain-language wording for the interface.

The pipeline writes its stop reasons, flags, notes, grade reasons, candidate
reasons and weight reasons for an appraiser (rule codes such as R1 or KB 6.2,
rate lines such as cond:C3->C2, t-statistics, --extra). ``plain(text, ctx)``
rewrites one of them into a short sentence for an investor: what happened, and
what would fix it where something can. Known messages match a pattern; anything
else goes through ``fallback``, which strips the codes and keeps the words.

``plain_run(out)`` returns the plain versions of every message in a run output,
each as {"text": plain, "detail": original}, keyed like the output.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

COND = {"C1": "new construction", "C2": "fully remodeled", "C3": "updated, move-in ready",
        "C4": "dated but livable", "C5": "needs major work", "C6": "not livable"}
LINE = {"gla": "size", "gla_sf": "size", "bath_full": "full baths", "baths_full": "full baths",
        "bath_half": "half baths", "baths_half": "half baths", "bsmt_finish": "finished basement",
        "bsmt_finished_sf": "finished basement", "finished basement sf": "finished basement",
        "garage_stall": "garage stalls", "garage_stalls": "garage stall count", "garage": "garage",
        "garage stalls": "garage stalls", "time": "the market trend", "condition": "condition",
        "attached": "twin home vs detached", "lot": "lot size", "style": "house style", "attachment": "kind of home", "baths": "baths",
        "beds": "bedrooms", "year_built": "year built", "garage_type": "garage type",
        "lot_acres": "lot size", "concessions": "seller concessions", "post_rehab": "after-repair facts",
        "rehab_scope": "rehab scope", "target_condition": "finished condition"}
ATT = {"zero_lot_line": "twin home", "detached": "detached house", "condo": "condo",
       "unknown": "home of unknown type"}
SALE = {"reo": "bank-owned", "short_sale": "short", "estate": "estate", "investor": "investor",
        "related_party": "related-party", "other": "unusual"}
INTAKE_KEYS = {"multi-parcel sale": "sold with another parcel",
               "no honest price or sale date": "no reliable price or date",
               "not arm's length": "not a normal market sale",
               "not single-family": "not a single-family house (condos and others)",
               "sale date outside the pull window": "outside the dates searched",
               "more than one residential unit": "more than one unit"}

COMP_ID = re.compile(r"\bps\d+-\d{4}-\d{2}-\d{2}(?:#dup\d+)?\b")


def cond(c: str) -> str:
    """The interface's label for a condition rating, in quotes: "Fully remodeled"."""
    lab = COND.get(c)
    return f'"{lab[0].upper() + lab[1:]}"' if lab else c


def line(k: str) -> str:
    return LINE.get(k.strip(), k.strip().replace("_", " "))


def _names(ids: str, ctx: dict) -> str:
    return _join([ctx.get("names", {}).get(i, "a comp") for i in COMP_ID.findall(ids)])


def _join(xs: list[str]) -> str:
    xs = [x for x in dict.fromkeys(xs) if x]
    if len(xs) <= 1:
        return "".join(xs)
    return ", ".join(xs[:-1]) + " and " + xs[-1]


def _usd(s: str) -> str:
    return "$" + s.strip().lstrip("$")


def _sentence(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip(" ;,")
    if not t:
        return t
    t = t[0].upper() + t[1:]
    return t if t[-1] in ".!?" else t + "."


# --------------------------------------------------------------- stop reasons

def _r1(m, ctx):
    n = int(m.group(1))
    parts = ["No sale qualifies as a comp yet; it needs 3" if n == 0 else
             f"Only {n} sale{' qualifies as a comp' if n == 1 else 's qualify as comps'}; "
             "it needs 3"]
    step = ctx.get("step_blocked") or {}
    for (frm, to) in step:
        parts.append(f"No comp is rated {cond(to)}, so it cannot value the house at that "
                     f"condition yet. Rate 3 {cond(to)} sales, or value it as {cond(frm)}")
    unrated = ctx.get("unrated") or []
    if unrated and len(unrated) <= 4:
        parts.append(f"{_join(unrated)} {'have' if len(unrated) > 1 else 'has'} no condition "
                     "rating (only the assessor card was read). Use Set condition next to "
                     f"{'them' if len(unrated) > 1 else 'it'} below if you know how "
                     f"{'they' if len(unrated) > 1 else 'it'} looked when sold")
    elif unrated:
        parts.append(f"{len(unrated)} nearby sales have no condition rating (listed under "
                     "Left out). Use Set condition on the closest ones you know")
    if not unrated and not step:
        parts.append("Widen the search or look at the sales shown as context")
    return ". ".join(_sentence(p).rstrip(".") for p in parts) + "."


def _missing_rate(m, ctx):
    k = m.group(1)
    who = _names(m.group(2) or "", ctx)
    if k == "time":
        return ("There are not enough area sales to read the market trend, so it cannot bring "
                "older sales up to date. A wider pull would fix it.")
    if k.startswith("cond:"):
        a, b = k[5:].split("->")
        return (f"It has no measured price step from {cond(a)} to {cond(b)}"
                + (f", needed for {who}" if who else "") + ".")
    return (f"The area's sales do not show a reliable value for {line(k)}, so it cannot "
            f"adjust {who or 'the comps'} for it. More area sales, or comps that match "
            "on it, would fix it.")


def _gaps(m, ctx):
    fields = [g.strip().replace("garage stalls", "number of garage stalls")
              for g in m.group(1).split(",")]
    what = _join([line(f) if f in LINE else f for f in fields])
    return f"This house's {what} is not known. Fill it in under House facts."


# ------------------------------------------------------------ candidate reasons

def _months(m, ctx):
    lim = float(m.group(2))
    if lim >= 24:
        return f"Sold {float(m.group(1)):.0f} months ago, too long ago to use"
    return f"Sold {float(m.group(1)):.0f} months ago, older than {lim:.0f} months, so context only"


def _step(m, ctx):
    return (f"Rated {cond(m.group(1))}; there is no measured price step from there to "
            f"{cond(m.group(2))} yet")


PIECES: list[tuple[re.Pattern, Callable]] = [
    (re.compile(r"^R1 only (\d+) comp\(s\) survive screening"), _r1),
    (re.compile(r"^R1 only (\d+) comp\(s\) left after removing comps with gross"),
     lambda m, c: f"Only {m.group(1)} comps were left after dropping comps that needed too "
                  "many adjustments; it needs 3. Widen the search."),
    (re.compile(r"^cannot compute: missing rate '([^']+)'.*?needed by comp\(s\) (.*)$"), _missing_rate),
    (re.compile(r"^cannot compute: missing rate '([^']+)'()"), _missing_rate),
    (re.compile(r"^cannot compute: missing data for line '([^']+)' on the subject or comp\(s\) (.*)"),
     lambda m, c: f"{_names(m.group(2), c) or 'Some comps'}: {line(m.group(1))} is unknown, "
                  "so it cannot be adjusted. Fill it in or drop the comp."),
    (re.compile(r"^subject gate: subject (.+?) unknown for the \w+ premise"), _gaps),
    (re.compile(r"^(?:subject gate: subject|as-is value not computed: subject) as-is condition unknown"),
     lambda m, c: "Pick the condition the house is in today under House facts, or untick "
                  "'I have been inside' to get a range"),
    (re.compile(r"^R16 confidence D"),
     lambda m, c: "No automatic offer from this value; check it by hand"),
    (re.compile(r"^R19 ARV premise with no (.+?): grade D"),
     lambda m, c: f"An after-repair value needs the {m.group(1).replace(' and no ', ' and the ')}. "
                  "Add it under House facts"),
    (re.compile(r"^R11 ARV ([\d,]+) is above the highest candidate sale in 12 months \(([\d,]+)\)"),
     lambda m, c: f"The after-repair value {_usd(m.group(1))} is above every nearby sale in "
                  f"the last year (highest {_usd(m.group(2))}); check it before you use it"),
    (re.compile(r"^R11$"), lambda m, c: "The value is above every nearby sale in the last year"),
    (re.compile(r"^R12 value differs from the AVM median by ([\d.]+)%"),
     lambda m, c: f"The value is {m.group(1)}% away from the automated estimates; check why"),
    (re.compile(r"^R12$"), lambda m, c: "The value is far from the automated estimates"),
    (re.compile(r"^R14 "), lambda m, c: "The lot may be worth as much as the house; check a "
                                        "teardown or land value too"),
    (re.compile(r"^R15 "), lambda m, c: "Only part of the property is being sold; value the "
                                        "whole and discount separately"),
    (re.compile(r"^R17 data source '([^']*)'"),
     lambda m, c: f"Data from {m.group(1)} may not be used this way; it was left out"),
    (re.compile(r"^gate 8: adjusted range ([\d,]+) is slightly wider.*no stop"),
     lambda m, c: "Adjusting spread the comps out slightly, but they all stay within 3% "
                  "of the middle"),
    (re.compile(r"^gate 8: adjusted range ([\d,]+) is wider than the unadjusted range ([\d,]+)"),
     lambda m, c: f"Adjusting made the comps disagree more ({_usd(m.group(2))} spread became "
                  f"{_usd(m.group(1))}), so a rate looks wrong; it stopped to be safe"),
    (re.compile(r"^intake \(KB A\.1\): subject address missing"),
     lambda m, c: "The house has no address"),
    (re.compile(r"^intake: subject record unreadable"),
     lambda m, c: "The saved house record could not be read; pull fresh sales"),
    # candidate reasons (one piece of a '; '-joined reason)
    (re.compile(r"^contract ([\d.]+) months before the effective date \(> ([\d.]+)\)"), _months),
    (re.compile(r"^R5 GLA ([\d.]+) sf is outside \+/-25% of the subject's ([\d.]+) sf"),
     lambda m, c: f"At {float(m.group(1)):,.0f} sq ft, too far in size from this house's "
                  f"{float(m.group(2)):,.0f} sq ft"),
    (re.compile(r"^R5 GLA unknown"), lambda m, c: "Its size is unknown"),
    (re.compile(r"^condition from the assessor prior only"),
     lambda m, c: "No condition rating yet: only the assessor card was read, not the "
                  "listing photos"),
    (re.compile(r"^no condition rating at sale"), lambda m, c: "No condition rating from the time it sold"),
    (re.compile(r"^condition (C\d) differs from the subject's (C\d) and there is no supported rate"), _step),
    (re.compile(r"^KB 6\.2 condition (C\d) is more than one step from the subject's (C\d)"),
     lambda m, c: f"Rated {cond(m.group(1))}, too far from {cond(m.group(2))}"),
    (re.compile(r"^attachment (\w+) differs from the subject's (\w+) and there is no measured"),
     lambda m, c: f"A {ATT.get(m.group(1), m.group(1))}, and this house is a "
                  f"{ATT.get(m.group(2), m.group(2))}; the price difference is not measured "
                  "yet, so it is shown for context only"),
    (re.compile(r"^attachment (\w+) differs from the subject's (\w+) \((\d+) eligible"),
     lambda m, c: f"A {ATT.get(m.group(1), m.group(1))}; there are {m.group(3)} "
                  f"{ATT.get(m.group(2), m.group(2))} sales to use instead"),
    (re.compile(r"^condo-platted twin home"),
     lambda m, c: "A twin home recorded as a condo; shown for context, not used"),
    (re.compile(r"^condominium; the subject is"), lambda m, c: "A condo, not comparable to this house"),
    (re.compile(r"^R2 multi-parcel sale"), lambda m, c: "Sold together with another parcel, so "
                                                        "the price is not for this house alone"),
    (re.compile(r"^R2 quit claim"), lambda m, c: "A quit claim deed, not a normal sale"),
    (re.compile(r"^R2 sheriff"), lambda m, c: "A sheriff's sale, not a normal sale"),
    (re.compile(r"^R2 related-party"), lambda m, c: "A sale between related people"),
    (re.compile(r"^R2 fractional"), lambda m, c: "Only part of the property sold"),
    (re.compile(r"^R4 crosses a boundary"),
     lambda m, c: "In another town or area, with no measured price difference"),
    (re.compile(r"^R18 no source id"), lambda m, c: "No record number to check the sale against"),
    (re.compile(r"^no positive sale price"), lambda m, c: "No sale price"),
    (re.compile(r"^no closing date"), lambda m, c: "No closing date"),
    (re.compile(r"^contract date \S+ is after the effective date"),
     lambda m, c: "Went under contract after the valuation date"),
    (re.compile(r"^closed \S+, after the effective date"),
     lambda m, c: "Still pending on the valuation date"),
    (re.compile(r"^arm's-length status unclear"),
     lambda m, c: "Not clear it was a normal market sale; needs checking"),
    (re.compile(r"^investor sale is an as-is investor price"),
     lambda m, c: "Bought by an investor at an as-is price, not a retail after-repair price"),
    (re.compile(r"^R3 (\w+) sale without a condition-at-sale rating"),
     lambda m, c: f"A {SALE.get(m.group(1), m.group(1))} sale with no condition rating"),
    (re.compile(r"^R23 condition evidence"), lambda m, c: "Its condition rating is only a weak guess"),
    (re.compile(r"^R10 finish tier"), lambda m, c: "Finished to a different level than your plan"),
    (re.compile(r"^data gap: comp (\S+) unknown"), lambda m, c: f"Its {line(m.group(1))} is unknown"),
    (re.compile(r"^ranked below the selected comps"), lambda m, c: "A weaker match than the comps used"),
    (re.compile(r"^R8 gross adjustment > 40%"), lambda m, c: "Needed too many adjustments to be reliable"),
    (re.compile(r"^intake: not single-family \((.*)\)$"),
     lambda m, c: "A condo, not a single-family house" if "condo" in m.group(1).lower()
     else f"Not a single-family house ({m.group(1).lower()})"),
    (re.compile(r"^intake: listing text says multi-unit \(\"([^\"]+)\"\)"),
     lambda m, c: f"Its listing says {m.group(1)}: more than one unit"),
    (re.compile(r"^intake: assessor record: (\d+) dwelling units"),
     lambda m, c: f"The assessor shows {m.group(1)} units"),
    (re.compile(r"^intake: no honest price or sale date"), lambda m, c: "No reliable sale price or date"),
    (re.compile(r"^duplicate candidate"), lambda m, c: "The same sale twice; counted once"),
    (re.compile(r"^record unreadable"), lambda m, c: "Its saved record could not be read"),
    (re.compile(r"^not screened \(run stopped earlier\)"), lambda m, c: "Not checked: the run stopped first"),
    # flags and notes
    (re.compile(r"^KB 6\.4 not bracketed on: (.+)"),
     lambda m, c: f"No comp is on the other side of this house for "
                  f"{_join([line(x) for x in m.group(1).split(', ')])}, so that adjustment "
                  "carries more guesswork"),
    (re.compile(r"^(\w+) not bracketed: no candidate on the missing side"),
     lambda m, c: f"No sale was found on the other side of this house for {line(m.group(1))}"),
    (re.compile(r"^added (\S+) to bracket (\w+)"),
     lambda m, c: f"Added {c.get('names', {}).get(m.group(1), 'a comp')} so the comps surround "
                  f"this house on {line(m.group(2))}"),
    (re.compile(r"^added (\S+) \(score .* ties the top picks\)"),
     lambda m, c: f"Added {c.get('names', {}).get(m.group(1), 'a comp')}: as good a match as "
                  "the top picks"),
    (re.compile(r"^R9 adjusted range wider than \+/-10%"),
     lambda m, c: "Even after adjusting, the comps spread more than 10% either side, so the "
                  "value is less certain"),
    (re.compile(r"^attachment: (\d+) used comp\(s\) differ from the subject"),
     lambda m, c: f"{m.group(1)} comps are a different kind of home (twin vs detached) and were "
                  "not adjusted for it; confidence is capped"),
    (re.compile(r"^comp (\S+): contract ([\d.]+) months old \(same-type window"),
     lambda m, c: f"{c.get('names', {}).get(m.group(1), 'A comp')} sold "
                  f"{float(m.group(2)):.0f} months ago; used because sales like this house are "
                  "scarce, with less weight and no market-trend adjustment"),
    (re.compile(r"^KB 10\.4 ARV above every stale active listing"),
     lambda m, c: "The after-repair value is above every listing that has sat unsold"),
    (re.compile(r"^(\d+) (detached|zero-lot-line) comp\(s\) kept as context only"),
     lambda m, c: f"{m.group(1)} {'detached' if m.group(2) == 'detached' else 'twin-home'} "
                  "sales are shown for context only, because the price difference between "
                  "twin homes and detached houses is not measured yet"),
    (re.compile(r"^PROVISIONAL: condition ratings from listing text"),
     lambda m, c: "Provisional: comp conditions come from listing text, not photos, so "
                  "confidence is capped and the range is wider"),
    (re.compile(r"^PROVISIONAL: comp conditions from (.+?) \(no photo ratings\)"),
     lambda m, c: f"Capped at C because comp conditions come from {m.group(1)}, not photos"),
    (re.compile(r"^status needs_review: PROVISIONAL"),
     lambda m, c: "Provisional: check the comp conditions before relying on the value"),
    (re.compile(r"^(\w+): no usable rate \((.*)\); differences left unadjusted"),
     lambda m, c: f"Differences in {line(m.group(1))} are not adjusted: the area's sales do "
                  "not show a reliable value for it. Comps that match on it are preferred"),
    (re.compile(r"^area sales left out at intake: (\d+) \((.*)\)$"),
     lambda m, c: f"{m.group(1)} area sales were left out of the market study: "
                  + _join([f"{n} {INTAKE_KEYS.get(k.strip(), k.strip())}" for k, n in
                           re.findall(r"([^:,]+): (\d+)", m.group(2))])),
    (re.compile(r"^subject (\w+): using ([\d.]+) \(user\); the assessor record says ([\d.]+)"),
     lambda m, c: f"Using your {line(m.group(1))} of {float(m.group(2)):,.0f}; the public "
                  f"record says {float(m.group(3)):,.0f}"),
    (re.compile(r"^subject fact sources: (.*)"),
     lambda m, c: "Your numbers are used for "
                  + (_join([line(k) for k, v in re.findall(r"(\w+)=([^,]+(?:, (?!\w+=)[^,]+)*)",
                                                           m.group(1)) if v.startswith("user")])
                     or "nothing")
                  + "; the rest come from public records"),
    (re.compile(r"^rates: residual trim: (\d+) of (\d+) sales"),
     lambda m, c: f"{m.group(1)} unusual sales out of {m.group(2)} were set aside before "
                  "measuring what features are worth"),
    (re.compile(r"^rates: residual trim not applied: (\d+) of (\d+) sales"),
     lambda m, c: f"The area's sales are noisy ({m.group(1)} of {m.group(2)} look unusual), so "
                  "the measured feature values are less reliable"),
    (re.compile(r"^ratings to confirm before relying on the value"),
     lambda m, c: "Confirm the photo condition ratings before relying on the value"),
    (re.compile(r"^(\S+): photo rating skipped \(no ANTHROPIC_API_KEY\)"),
     lambda m, c: f"{c.get('names', {}).get(m.group(1), 'A comp')}: no photo rating, no "
                  "Anthropic key on this computer"),
    (re.compile(r"^(\S+): photo rating skipped"),
     lambda m, c: f"{c.get('names', {}).get(m.group(1), 'A comp')}: photo rating turned off"),
    (re.compile(r"^(\S+): photo rating failed"),
     lambda m, c: f"{c.get('names', {}).get(m.group(1), 'A comp')}: the photo rating failed"),
    (re.compile(r"^(\S+): human-reviewed rating applied"),
     lambda m, c: f"{c.get('names', {}).get(m.group(1), 'A comp')}: your condition rating is used"),
    (re.compile(r"^range widened past the adjusted comps"),
     lambda m, c: "The range is wider than the comps alone suggest, to allow for the guesses above"),
    (re.compile(r"^range extends past the adjusted comps"),
     lambda m, c: "The range was widened to include the value"),
    (re.compile(r"^R21 subject interior not seen: grade capped"),
     lambda m, c: "Nobody has been inside, so confidence is capped at C"),
    (re.compile(r"^effective date not given; used today"),
     lambda m, c: "Valued as of today"),
    (re.compile(r"^purpose not given"), lambda m, c: "No purpose given; treated as an offer"),
    (re.compile(r"^subject parcel id not given"), lambda m, c: "The house's parcel number is unknown"),
    (re.compile(r"^no post-rehab characteristics given"),
     lambda m, c: "No after-repair facts given, so the house is valued with today's size and rooms"),
    # grade reasons
    (re.compile(r"^([ABCD]): (\d+) comps; oldest contract ([\d.]+) mo; half-range ([\d.]+)% of point"),
     lambda m, c: f"Grade {m.group(1)}: {m.group(2)} comps, the oldest from "
                  f"{float(m.group(3)):.0f} months ago, range about ±{float(m.group(4)):.0f}% "
                  "of the value"),
    (re.compile(r"^only (\d+) comps \(< 3\)"), lambda m, c: f"Only {m.group(1)} comps"),
    (re.compile(r"^R23 ARV comp condition evidence weaker than inferred_strong"),
     lambda m, c: "Comp conditions are weak guesses (no photos), which caps confidence at C"),
    (re.compile(r"^R19 ARV premise with no written scope: cap (\w)"),
     lambda m, c: "There is no written list of the planned work, which caps confidence at "
                  f"{m.group(1)}"),
    (re.compile(r"^finish-level difference adjusted with a built-in typical step"),
     lambda m, c: "The step between finish levels is a typical figure, not one measured from "
                  "local sales, which caps confidence at C"),
    (re.compile(r"^typical figures, not measured here, used for (.*): cap (\w)"),
     lambda m, c: f"Typical figures, not ones measured from local sales, were used for "
                  f"{_join([line(x) for x in m.group(1).split(', ')])}, which caps confidence "
                  f"at {m.group(2)}"),
    (re.compile(r"^this house's condition today is not known and was taken as typical: cap (\w)"),
     lambda m, c: "This house's condition today is not known, so it was taken as typical, which "
                  f"caps confidence at {m.group(1)}"),
    (re.compile(r"^(\d+) comp\(s\) outside the usual size band: cap (\w)"),
     lambda m, c: f"{m.group(1)} comp{'s' if m.group(1) != '1' else ''} outside the usual size "
                  f"range, which caps confidence at {m.group(2)}"),
    (re.compile(r"^(\d+) comp\(s\) have no condition evidence and were taken as typical: cap (\w)"),
     lambda m, c: f"{m.group(1)} comp{'s have' if m.group(1) != '1' else ' has'} nothing on record "
                  f"about condition and {'were' if m.group(1) != '1' else 'was'} taken as "
                  f"typical, which caps confidence at {m.group(2)}"),
    (re.compile(r"^(\d+) comp\(s\) rated from the assessor record alone: cap (\w)"),
     lambda m, c: f"{m.group(1)} comp{'s are' if m.group(1) != '1' else ' is'} rated from the "
                  f"assessor record alone, which caps confidence at {m.group(2)}"),
    (re.compile(r"^only (\d+) comp\(s\) qualified \(3 wanted\): cap (\w)"),
     lambda m, c: f"Only {m.group(1)} comp{'s' if m.group(1) != '1' else ''} qualified, which "
                  f"caps confidence at {m.group(2)}"),
    (re.compile(r"^adjusting did not bring the comps closer together: cap (\w)"),
     lambda m, c: f"Adjusting did not bring the comps closer together, which caps confidence at "
                  f"{m.group(1)}"),
    (re.compile(r"^some feature differences could not be adjusted: cap (\w)"),
     lambda m, c: f"Some feature differences could not be adjusted, which caps confidence at "
                  f"{m.group(1)}"),
    (re.compile(r"^R20 (\d+ )?fallback rates? used \((cond:[^,)]*(?:, cond:[^,)]*)*)\): cap (\w)"),
     lambda m, c: "The step between finish levels is not measured from this area's sales, "
                  f"which caps confidence at {m.group(3)}"),
    (re.compile(r"^R20 (\d+ )?fallback rates? used \((.*)\): cap (\w)"),
     lambda m, c: f"Values for {_join([line(x) for x in m.group(2).split(', ')])} came from a "
                  f"fixed sheet, not this area's sales, which caps confidence at {m.group(3)}"),
    (re.compile(r"^R22 .*cap (\w)"),
     lambda m, c: f"Some feature values were measured over a wide region, which caps "
                  f"confidence at {m.group(1)}"),
    (re.compile(r"^R21 subject interior not seen: cap (\w)"),
     lambda m, c: f"Nobody has been inside, which caps confidence at {m.group(1)}"),
    (re.compile(r"^attachment difference left unadjusted"),
     lambda m, c: "The twin-home vs detached difference is not adjusted, which caps confidence at C"),
    # offer
    (re.compile(r"^no MAO inputs supplied"),
     lambda m, c: "Fill in Offer math (rehab cost, profit, costs) to get a maximum offer"),
    (re.compile(r"^no value: run stopped"), lambda m, c: "No value, so no maximum offer"),
]


def fallback(text: str, ctx: Optional[dict] = None) -> str:
    """Strip rule codes, flag names, t-statistics and ids; keep the words."""
    ctx = ctx or {}
    t = str(text)
    t = re.sub(r"\s*\((?:KB|see KB)[^)]*\)", "", t)
    t = re.sub(r"\bKB [A-Z]?[\d.]+\s*(?:#\d+)?:?\s*", "", t)
    t = re.sub(r"^(?:R\d+[a-z]?|gate \d+):?\s+", "", t)
    t = re.sub(r"\bR\d+\b:?\s*", "", t)
    t = t.replace("user (--extra)", "you").replace("(--extra)", "").replace("--extra", "")
    t = re.sub(r"cond:(C\d)->(C\d)", lambda m: f"the step from {cond(m.group(1))} to "
               f"{cond(m.group(2))}", t)
    t = re.sub(r"[;,]?\s*(?<![A-Za-z])\|?t\|?\s*=?\s*-?[\d.]+(?:\s*<\s*[\d.]+)?", "", t)
    t = re.sub(r"[;,]?\s*\b(?:min_)?n\s*=\s*\d+(?:\s*<\s*min_n\s*=\s*\d+)?", "", t)
    t = re.sub(r"\(\s*[;,]?\s*\)", "", t)
    t = COMP_ID.sub(lambda m: ctx.get("names", {}).get(m.group(0), "a comp"), t)
    t = re.sub(r"\b(C[1-6])\b", lambda m: cond(m.group(1)), t)
    t = re.sub(r"\b(" + "|".join(sorted((k for k in LINE if "_" in k), key=len, reverse=True))
               + r")\b", lambda m: LINE[m.group(1)], t)
    t = t.replace("arv premise", "after-repair value").replace("as_is premise", "as-is value")
    t = t.replace("_", " ")
    return _sentence(t)


def _split(reason: str) -> list[str]:
    """Split a '; '-joined reason, not inside parentheses."""
    out, depth, cur = [], 0, ""
    for ch in reason:
        depth += ch == "("
        depth -= ch == ")"
        if ch == ";" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


def _one(piece: str, ctx: dict) -> str:
    for pat, fn in PIECES:
        m = pat.search(piece)
        if m:
            return _plurals(_sentence(fn(m, ctx)))
    return _plurals(fallback(piece, ctx))


_WORD_S = re.compile(r"\b(\d[\d,]*) (\w+)\(s\)")


def _plurals(t: str) -> str:
    """'1 sale(s) show' -> '1 sale shows'; '4 comp(s)' -> '4 comps'."""
    def one(m):
        n = m.group(1)
        return f"{n} {m.group(2)}" if n == "1" else f"{n} {m.group(2)}s"
    t = _WORD_S.sub(one, t)
    t = re.sub(r"\b1 sale (show|have|differ)\b",
               lambda m: "1 sale " + {"show": "shows", "have": "has", "differ": "differs"}[m.group(1)], t)
    return re.sub(r"\bfinished basement sf\b", "finished basement", t)


def plain(text: Optional[str], ctx: Optional[dict] = None, split: bool = False) -> str:
    """Plain sentences for one pipeline message. split=True for candidate reasons,
    which join several independent reasons with '; '."""
    if not text:
        return ""
    ctx = ctx or {}
    t = str(text).strip()
    if not split:
        return _one(t, ctx)
    return " ".join(dict.fromkeys(_one(p, ctx) for p in _split(t)))


def plain_weight(reason: Optional[str]) -> str:
    """'base 1/(gross 0.6% + 2%); x0.5 (concessions unknown); x0.9 contract date
    estimated' -> 'Adjusted 0.6% in total. Less weight: seller concessions unknown,
    contract date estimated.'"""
    if not reason:
        return ""
    gross = re.search(r"gross ([\d.]+)%", reason)
    less, more = [], []
    for p in _split(reason):
        if p.startswith("x0.5 condition assumed"):
            less.append("nothing on record says what shape it was in")
        elif p.startswith("x0.75 condition from the assessor"):
            less.append("its condition comes from the assessor record alone")
        elif p.startswith("x0.5"):
            for i in _split(re.sub(r"^x0\.5\s*\((.*)\)$", r"\1", p)):
                less.append("seller concessions unknown" if "concessions unknown" in i else
                            "price not confirmed by a deed" if "summary field" in i else
                            "price not confirmed by a deed" if i.startswith("transaction/deed") else
                            re.sub(r"^unresolved issue:\s*", "", i))
        elif p.startswith("x0.8 finished basement"):
            less.append("its finished basement is an estimate")
        elif p.startswith("x0.9"):
            less.append("contract date estimated")
        elif p.startswith("x0.75"):
            mo = re.search(r"([\d.]+) months", p)
            less.append(f"sold {float(mo.group(1)):.0f} months ago with no trend adjustment"
                        if mo else "old sale with no trend adjustment")
        elif p.startswith("x1.25"):
            more.append("same subdivision")
    out = [f"Adjusted {gross.group(1)}% in total." if gross else ""]
    if less:
        out.append("Less weight: " + ", ".join(dict.fromkeys(less)) + ".")
    if more:
        out.append("More weight: " + ", ".join(more) + ".")
    return " ".join(x for x in out if x)


# ----------------------------------------------------------------- whole runs

def context(out: dict) -> dict:
    """Comp names and the condition problems behind a stop, from a run output."""
    names: dict = {}
    for b in ("arv", "market_as_is"):
        for c in ((out.get(b) or {}).get("comps") or []):
            names[c.get("comp_id")] = str(c.get("address") or "").split(",")[0] or None
    for c in out.get("candidates") or []:
        if c.get("address"):
            names.setdefault(c.get("comp_id"), str(c["address"]).split(",")[0])
    unrated, step = [], {}
    for c in out.get("candidates") or []:
        r = c.get("reason") or ""
        nm = names.get(c.get("comp_id")) or c.get("comp_id")
        if re.search(r"condition from the assessor prior only|no condition rating at sale", r):
            unrated.append(nm)
        m = re.search(r"condition (C\d) differs from the subject's (C\d) and there is no "
                      r"supported rate", r)
        if m:
            step.setdefault((m.group(1), m.group(2)), []).append(nm)
    return {"names": {k: v for k, v in names.items() if v}, "unrated": unrated,
            "step_blocked": step}


def plain_run(out: dict) -> dict:
    """{field: [{text, detail}], candidates: {comp_id: {text, detail}},
    weights: {comp_id: {text, detail}}} for one run output."""
    ctx = context(out)
    P = lambda t: {"text": plain(t, ctx), "detail": t}   # noqa: E731
    res: dict = {}
    for k in ("escalation_reasons", "flags", "notes", "assumptions", "grade_reasons"):
        res[k] = [P(t) for t in out.get(k) or [] if isinstance(t, str)
                  and not (k == "flags" and re.match(r"confidence (High|Fair|Low) \(", t))]
    # one "Provisional" line is enough: the status echo repeats the ratings note
    if any(t.startswith("PROVISIONAL: condition ratings") for t in out.get("notes") or []):
        res["notes"] = [x for x in res["notes"]
                        if not str(x["detail"]).startswith("status needs_review: PROVISIONAL")]
    for k in ("arv_reason", "market_as_is_reason", "investor_mao_reason"):
        if out.get(k):
            res[k] = P(out[k])
    for b in ("arv", "market_as_is"):
        bb = out.get(b) or {}
        if bb:
            res[b] = {"grade_reasons": [P(t) for t in bb.get("grade_reasons") or []]}
    res["candidates"] = {c["comp_id"]: {"text": plain(c["reason"], ctx, split=True),
                                         "detail": c["reason"]}
                         for c in out.get("candidates") or [] if c.get("reason")}
    w: dict = {}
    for b in ("arv", "market_as_is"):
        for c in ((out.get(b) or {}).get("comps") or []):
            if c.get("weight_reason"):
                w[c["comp_id"]] = {"text": plain_weight(c["weight_reason"]),
                                   "detail": c["weight_reason"]}
    res["weights"] = w
    key = "arv" if out.get("premise") == "arv" else "market_as_is"
    main = out.get(key) or out.get("arv") or out.get("market_as_is") or {}
    from comping.compute.confidence import summary
    sm = summary(main.get("evidence"))
    if sm:        # the evidence label (settled after the back-test)
        res["confidence"] = {"label": sm["label"], "line": sm["line"], "text": sm["why"],
                             "detail": "; ".join(f"{n} {w}" for n, w in
                                                 main["evidence"].get("points") or [])}
        return res
    line = confidence_line(out, ctx)     # older saved runs without the label
    if line:
        res["confidence"] = {"text": line, "detail": "; ".join(
            main.get("grade_reasons") or [])}
    return res


# ----------------------------------------------------------- confidence line

GRADE_WORD = {"A": "High", "B": "Good", "C": "Fair", "D": "Low"}
_NUM = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _months_old(contract: Optional[str], eff: Optional[str]) -> Optional[float]:
    from datetime import date
    try:
        a, b = date.fromisoformat(str(contract)[:10]), date.fromisoformat(str(eff)[:10])
    except (TypeError, ValueError):
        return None
    return (b - a).days / 30.44


def confidence_line(out: dict, ctx: Optional[dict] = None) -> Optional[str]:
    """One plain sentence: why the main value's confidence is what it is, and
    what would raise it. Built from the grade reasons and caps."""
    ctx = ctx or context(out)
    key = "arv" if out.get("premise") == "arv" else "market_as_is"
    b = out.get(key) or out.get("arv") or out.get("market_as_is") or {}
    g = b.get("grade")
    if g not in GRADE_WORD:
        return None
    reasons = [r for r in b.get("grade_reasons") or [] if isinstance(r, str)]
    comps = b.get("comps") or []
    names = ctx.get("names", {})
    nm = lambda c: names.get(c.get("comp_id")) or str(c.get("address") or "a comp").split(",")[0]  # noqa: E731
    why, fix = [], []
    if any(r.startswith("finish-level difference adjusted with a built-in") for r in reasons):
        stepped = [c for c in comps
                   if any(str(l.get("line") or "").startswith("cond") for l in c.get("lines") or [])]
        if stepped and len(stepped) < len(comps):
            k = len(stepped)
            why.append(f"{_NUM.get(k, k)} comp{'s were' if k != 1 else ' was'} at a different "
                       "finish level and adjusted with a typical step, not one measured here")
        else:
            why.append("no nearby sale was finished to this level, so the step up is a typical "
                       "figure and not one measured here")
            fix.append("a nearby sale finished to the same level")
    mt = next((re.match(r"typical figures, not measured here, used for (.*): cap", r)
               for r in reasons if r.startswith("typical figures")), None)
    if mt:
        why.append(f"{_join([line(x) for x in mt.group(1).split(', ')])} "
                   "adjusted with typical figures, since local sales could not measure "
                   f"{'it' if ',' not in mt.group(1) else 'them'}")
    assumed = [nm(c) for c in comps if c.get("rating_status") == "assumed_typical"]
    if assumed:
        why.append(f"nothing on record says what shape {_join(assumed) if len(assumed) <= 2 else str(len(assumed)) + ' comps'} "
                   f"{'was' if len(assumed) == 1 else 'were'} in")
        fix.append(f"setting the condition of {_join(assumed) if len(assumed) <= 2 else 'those comps'} under Comps used")
    if any(r.startswith("R19") for r in reasons):
        why.append("there is no written list of the planned work")
        fix.append("writing down the planned work under Edit")
    if any(r.startswith("some feature differences could not be adjusted") for r in reasons):
        why.append("some differences could not be adjusted because records do not show them")
    guessed = [nm(c) for c in comps if c.get("rating_status") in ("listing_text", "assessor_prior")]
    weak = [nm(c) for c in comps if c.get("rating_status") not in ("listing_text", "assessor_prior")
            and c.get("condition_confidence") in ("inferred_weak", "none")]
    if guessed:
        src = rated_from([c.get("rating_status") for c in comps
                          if c.get("rating_status") in ("listing_text", "assessor_prior")],
                         len(guessed))
        if len(guessed) <= 2:
            why.append(f"{_join(guessed)} {'is' if len(guessed) == 1 else 'are'} rated only "
                       f"{src}, not photos")
            fix.append(f"rating {_join(guessed)} yourself")
        else:
            why.append(f"{len(guessed)} comps are rated only {src}, not photos")
            fix.append("rating those comps yourself under Comps used")
    elif weak or any(r.startswith("R23") for r in reasons):
        why.append("some comp conditions are weak guesses")
        fix.append("rating those comps yourself")
    old = [c for c in comps if (_months_old(c.get("contract_date"), out.get("effective_date")) or 0) > 12]
    if old:
        n = len(old)
        why.append(f"{_NUM.get(n, n) if n < len(comps) else ('all ' + str(n) if n > 2 else 'both')} "
                   f"{'comp' if n == 1 else 'comps'} sold over a year ago")
        fix.append("a recent sale like this house")
    m = re.search(r"half-range ([\d.]+)% of point", " ".join(reasons))
    if m and float(m.group(1)) > 10:
        why.append(f"the comps spread about ±{float(m.group(1)):.0f}% around the value")
    if any(r.startswith("attachment difference left unadjusted") for r in reasons):
        why.append("the twin-home vs detached difference is not measured")
        fix.append("more twin-home sales")
    def _r20_other(r: str) -> bool:
        m = re.search(r"\((.*?)\)", r)
        return r.startswith("R20") and any(not x.strip().startswith("cond:")
                                           for x in (m.group(1) if m else "x").split(","))
    if any(_r20_other(r) for r in reasons):
        why.append("some feature values come from a fixed sheet, not this area's sales")
    if any(r.startswith("R22") for r in reasons):
        why.append("some feature values were measured over a wide region")
    if any(r.startswith("R21") for r in reasons):
        why.append("nobody has been inside this house")
        fix.append("seeing the inside")
    if any("KB 6.6" in r for r in reasons):
        why.append("the market is thin or moving fast")
    if len(comps) and len(comps) <= 3:
        why.append(f"only {len(comps)} comp{'s' if len(comps) != 1 else ''} qualified")
    word = GRADE_WORD[g]
    if not why:
        return f"{word}: {len(comps)} comps that agree closely." if g in "AB" else f"{word}."
    s = f"{word} because {_join(why[:3])}."
    if fix and g != "A":
        f = fix[0]
        s += f" {f[0].upper() + f[1:]} would raise it."
    return s


def rated_from(statuses: list, n: int) -> str:
    """Where a guessed condition came from, in words: 'from its listing description'."""
    kinds = set(statuses)
    if kinds == {"listing_text"}:
        return "from its listing description" if n == 1 else "from their listing descriptions"
    if kinds == {"assessor_prior"}:
        return "from the assessor record"
    if kinds == {"assumed_typical"}:
        return "as typical, with nothing on record"
    return "from listing descriptions or public records"
