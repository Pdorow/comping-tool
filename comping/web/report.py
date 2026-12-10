"""Printable comp report: the value, this house, each comp with every
adjustment, the feature values used, and the sales left out.

One self-contained HTML page, laid out for paper. The browser's own "Save as
PDF" turns it into a file, so there is nothing to install. No owner or seller
names are printed: only addresses, sale facts and the tool's own arithmetic.
"""
from __future__ import annotations

import html
import re
from datetime import date
from typing import Any, Optional

from comping.web.plain import context as plain_context, plain, plain_weight, rated_from

COND = {"C1": "New construction", "C2": "Fully remodeled", "C3": "Updated, move-in ready",
        "C4": "Dated but livable", "C5": "Needs major work", "C6": "Not livable"}
KIND = {"detached": "Detached house", "zero_lot_line": "Twin home (zero lot line)",
        "condo": "Condo"}
CONFIDENCE = {"A": "High", "B": "Good", "C": "Fair", "D": "Low"}
LINE = {"time": "Market movement since sale", "gla": "Size", "bath_full": "Full baths",
        "bath_half": "Half baths", "bsmt_finish": "Finished basement",
        "garage_stall": "Garage", "cond": "Condition", "concessions": "Seller concessions",
        "conditions_of_sale": "Sale terms", "expenditures": "Repairs the buyer faced",
        "attachment": "Attached home", "lot": "Lot size", "style": "House style"}
STYLE = {"ranch": "Ranch", "1.5_story": "1.5 story", "2_story": "2 story",
         "bi_level": "Bi-level", "split_level": "Split level"}
# feature rows of the grid: (label, adjustment-line key, how to show the fact)
ROWS = [
    ("Size", "gla", lambda c, x: _size(c, x)),
    ("Bedrooms", None, lambda c, x: _n(c.get("beds"))),
    ("Full baths", "bath_full", lambda c, x: _n(c.get("baths_full"))),
    ("Half baths", "bath_half", lambda c, x: _n(c.get("baths_half"))),
    ("Finished basement", "bsmt_finish", lambda c, x: _bsmt(c, x)),
    ("Garage", "garage_stall", lambda c, x: _garage(c, x)),
    ("Lot", "lot", lambda c, x: (f"{float(c['lot_acres']):.2f} acres"
                                 if c.get("lot_acres") else "–")),
    ("Year built", None, lambda c, x: _n(c.get("year_built"), plain=True)),
    ("Kind of home", "attachment", lambda c, x: KIND.get(c.get("attachment") or "", "–")),
    ("Style", "style", lambda c, x: STYLE.get(c.get("style") or "", "–")),
    ("Condition", "cond", lambda c, x: COND.get(x.get("condition") or "", "–")),
]
PER_PAGE = 3


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _usd(v: Optional[float]) -> str:
    return "–" if v is None else f"${round(v):,}"


def _signed(v: Optional[float]) -> str:
    if v is None or round(v) == 0:
        return ""
    return f"{'+' if v > 0 else '−'}${abs(round(v)):,}"


def _n(v: Any, plain: bool = False) -> str:
    if v is None:
        return "–"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return _e(v)
    return str(int(f)) if plain or f == int(f) and abs(f) < 1000 else f"{f:,.0f}"


def _sf(v: Any, zero: Optional[str] = None) -> str:
    if v is None:
        return "–"
    if zero and float(v) == 0:
        return zero
    return f"{float(v):,.0f} sq ft"


BSMT_TAG = {"owner": "your figure", "stated": "per listing", "listing": "per listing",
            "photos": "per photos", "estimate": "estimated",
            "assumed": "not on record, assumed typical"}


def _size(c: dict, x: dict) -> str:
    """The size with its basis in plain words: above ground, or a total that
    includes the finished lower level."""
    x = x or {}
    v = x.get("gla_sf") if x.get("gla_sf") is not None else c.get("gla_sf")
    if v is None:
        return "–"
    basis = x.get("gla_basis") or c.get("gla_basis")
    if basis == "total":
        return f"{float(v):,.0f} sq ft including finished lower level"
    return f"{float(v):,.0f} sq ft above ground"


def _bsmt(c: dict, x: dict) -> str:
    """A comp's finished basement as the run used it, with where it came from
    when that is not the record; this house's own figure plain."""
    src = (x or {}).get("bsmt_source") or {}
    if (x or {}).get("size_basis") == "total":
        return "Counted in the size"
    if src:
        v = src.get("sf")
        tag = BSMT_TAG.get(src.get("basis"))
        if v is None:
            return "Not known"
        if src.get("basis") == "estimate":
            if "photo" in str(src.get("note") or ""):
                tag = "estimated from photos"
            return f"About {float(v):,.0f} sq ft ({tag})"
        shown = _sf(v, zero="None")
        return f"{shown} ({tag})" if tag else shown
    return _sf(c.get("bsmt_finished_sf"), zero="None")


def _garage(c: dict, x: Optional[dict] = None) -> str:
    x = x or {}
    n = x.get("garage_stalls") if x.get("garage_stalls") is not None else c.get("garage_stalls")
    t = c.get("garage_type")
    if n is None:
        return "–"
    tail = " (not on record, assumed)" if (x.get("garage_source") or {}).get(
        "basis") == "assumed" else ""
    if int(n) == 0 or t == "none":
        return "None" + tail
    return f"{int(n)}-car" + (f" {str(t).replace('_', ' ')}" if t else "") + tail


def _moves(pos: Optional[dict]) -> str:
    """What would move the value: one-fact re-runs (comping.compute.position)."""
    if not pos or not (pos.get("lower") or pos.get("higher")):
        return ""
    def block(title: str, xs: list) -> str:
        if not xs:
            return ""
        items = "".join(f"<li>{_e(x['text'])}</li>" for x in xs)
        return f"<h3>{_e(title)}</h3><ul>{items}</ul>"
    return ('<section class="moves"><h2>What would move it</h2>'
            "<p>Each line is the tool re-run with one fact changed.</p>"
            + block("What would put it lower", pos.get("lower") or [])
            + block("What would put it higher", pos.get("higher") or []) + "</section>")


def _street(a: Any) -> str:
    return str(a or "").split(",")[0]


def _day(iso: Any) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return "–"
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _line_key(name: str) -> str:
    n = str(name or "")
    for k in ("cond", "gla", "bath_full", "bath_half", "bsmt_finish", "garage_stall"):
        if n.startswith(k):
            return k
    return n


def _worth_sub(rates: list) -> str:
    if any(not r.get("n") for r in rates):
        return ("Measured from the area's own recent sales where they show it; the rest are "
                "typical figures, marked as such.")
    return "Measured for this house from the area's own recent sales."


def _rate_name(r: dict) -> str:
    m = re.match(r"cond:(C[1-6])->(C[1-6])$", str(r.get("line") or ""))
    if m:
        return f"Finish level, {COND[m.group(1)]} to {COND[m.group(2)].lower()}"
    return LINE.get(_line_key(r.get("line")), str(r.get("line")))


def _rate_source(r: dict) -> str:
    if r.get("n"):
        return f"Measured from {r['n']:,} area sales"
    if r.get("source") == "default":
        return "Typical figure, not measured here"
    return "Fallback sheet"


def _rate_text(r: dict) -> str:
    u, v = str(r.get("unit") or ""), r.get("value")
    if v is None:
        return "–"
    if u == "pct" and str(r.get("line") or "").startswith("cond:"):
        return f"{float(v):g}% of price"
    if u.startswith("pct") and abs(float(v)) < 0.005 and "mo" in u:
        return "Flat, no measurable change"
    if u.startswith("pct"):
        return f"{float(v):.2f}% " + u.replace("pct_", "").replace("_", " ").replace("per ", "a ")
    if "usd" in u:
        tail = u.replace("usd_", "").replace("usd", "").replace("_", " ").replace("per sf", "a sq ft")
        return f"{_usd(v)} {tail}".strip()
    return f"{float(v):,.3g} {u.replace('_', ' ')}"


def main_block(out: dict) -> Optional[tuple[str, dict]]:
    if not out:
        return None
    if out.get("premise") == "arv" and out.get("arv"):
        return "Value after repairs", out["arv"]
    if out.get("market_as_is"):
        return "Value as it sits", out["market_as_is"]
    if out.get("arv"):
        return "Value after repairs", out["arv"]
    return None


def _grid(subject_ch: dict, subject_x: dict, comps: list[dict], facts: dict, total: int,
          start: int) -> str:
    head = "".join(f'<th colspan="2">Comp {start + i + 1}<br><span>{_e(_street(c.get("address")))}'
                   "</span></th>" for i, c in enumerate(comps))
    rows = [f'<tr><th></th><th class="subj">This house</th>{head}</tr>']

    def row(label: str, subj: str, cells: list[tuple[str, str]], cls: str = "") -> None:
        tds = "".join(f"<td>{a}</td><td class=\"adj\">{b}</td>" for a, b in cells)
        rows.append(f'<tr class="{cls}"><th>{_e(label)}</th><td class="subj">{subj}</td>{tds}</tr>')

    lines = [{_line_key(ln.get("line")): ln for ln in (c.get("lines") or [])} for c in comps]
    row("Sold price", "", [(_usd(c.get("sale_price")), "") for c in comps])
    row("Under contract", "", [(_day(c.get("contract_date")) + (" (estimated)" if c.get(
        "contract_date_estimated") else ""), _signed((lines[i].get("time") or {}).get("amount")))
        for i, c in enumerate(comps)])
    row("Distance", "", [(f'{c["distance_mi"]:.2f} mi' if c.get("distance_mi") is not None
                          else "–", "") for c in comps])
    used = {"time"}
    for label, key, show in ROWS:
        cells = []
        for i, c in enumerate(comps):
            ch = (facts.get(c.get("comp_id")) or {})
            amt = (lines[i].get(key) or {}).get("amount") if key else None
            cells.append((_e(show(ch, c)), _signed(amt)))
        if key:
            used.add(key)
        subj = _e(show(subject_ch, subject_x))
        if subj == "–" and all(a == "–" and not b for a, b in cells):
            continue                      # nothing known for anyone: no empty row
        row(label, subj, cells)
    extra = []
    for ls in lines:
        for k in ls:
            if k not in used and k not in extra:
                extra.append(k)
    for k in extra:
        row(LINE.get(k, k.replace("_", " ").capitalize()), "",
            [("", _signed((ls.get(k) or {}).get("amount"))) for ls in lines])
    row("Total adjustments", "", [(f'{(c.get("gross_pct") or 0) * 100:.1f}% of price',
                                   _signed(c.get("net")) or "$0") for c in comps], "sum")
    row("Adjusted to this house", "", [("", f"<strong>{_usd(c.get('adjusted'))}</strong>")
                                       for c in comps], "total")
    row("Share of the value", "", [("", f'{(c.get("weight") or 0) * 100:.0f}%') for c in comps])
    more = f" ({start + 1} to {start + len(comps)} of {total})" if total > PER_PAGE else ""
    return (f'<section class="block grid-block"><h2>Comps and adjustments{more}</h2>'
            f'<table class="grid"><tbody>{"".join(rows)}</tbody></table></section>')


def render_report(payload: dict, deal: dict, *, today: Optional[date] = None) -> str:
    """payload: App.get_deal(); deal: the deal file (for each comp's facts)."""
    out = payload.get("run") or {}
    mb = main_block(out)
    today = today or date.today()
    addr = payload.get("address") or ""
    ctx = plain_context(out) if out else {}
    P = payload.get("plain") or {}
    parts = [f"""<header class="top">
<div><p class="kicker">Comp report</p><h1>{_e(_street(addr))}</h1>
<p class="where">{_e(', '.join(x.strip() for x in addr.split(',')[1:]))}</p></div>
<div class="meta"><p>Prepared {_e(_day(today.isoformat()))}</p>
<p>Value as of {_e(_day(out.get('effective_date') or today.isoformat()))}</p></div></header>"""]

    f, rec = payload.get("facts") or {}, (payload.get("subject") or {}).get("characteristics") or {}
    sch = {**rec, **{k: v for k, v in f.items() if v not in (None, "") and k in rec or
                     k in ("gla_sf", "beds", "baths_full", "baths_half", "bsmt_finished_sf",
                           "garage_stalls", "garage_type", "year_built", "attachment", "style")
                     and v not in (None, "")}}
    premise = out.get("premise") or payload.get("premise")
    target = f.get("target_condition") or (payload.get("subject") or {}).get("target_condition")
    now = f.get("condition") or (payload.get("subject") or {}).get("condition")
    sx = {"condition": target if premise == "arv" else now}

    if mb:
        label, b = mb
        finish = f", finished as {COND.get(target, target)}" if premise == "arv" and target else ""
        conf = b.get("label") or CONFIDENCE.get(b.get("grade") or "", "Not graded")
        pc = P.get("confidence") or {}
        why = for_paper(" ".join(x for x in (pc.get("line"), pc.get("text")) if x))
        guessed = [_street(c.get("address")) for c in b.get("comps") or []
                   if c.get("rating_status") in ("listing_text", "assessor_prior", "assumed_typical")]
        who = (_join(guessed) + (" was" if len(guessed) == 1 else " were")) if guessed \
            else "Some sales were"
        src = rated_from([c.get("rating_status") for c in b.get("comps") or []
                          if c.get("rating_status") in ("listing_text", "assessor_prior",
                                                        "assumed_typical")], len(guessed))
        prov = ('<p class="flag"><strong>Provisional.</strong> '
                f"{_e(who)} rated {_e(src)} because photos were not "
                "available, so the range is wider.</p>" if out.get("provisional") else "")
        mao = out.get("investor_mao") or {}
        side = "".join(f"<div><span>{_e(k)}</span><strong>{_usd(v)}</strong></div>" for k, v in [
            ("Most to pay for a flip", mao.get("flip")),
            ("Most to pay to wholesale", mao.get("wholesale"))] if v is not None)
        prov += "".join(f'<p class="flag"><strong>Check this value.</strong> {_e(c["text"])}.</p>'
                        for c in out.get("sanity") or [] if c.get("failed"))
        prov += "".join(f'<p class="flag"><strong>Worth a second look.</strong> {_e(c["text"])}.</p>'
                        for c in out.get("sanity") or [] if c.get("warned"))
        parts.append(f"""<section class="value">
<div><p class="label">{_e(label + finish)}</p><p class="figure">{_usd(b.get('point'))}</p>
<p class="range">Likely between <strong>{_k(b.get('low'))}</strong> and
<strong>{_k(b.get('high'))}</strong></p></div>
<div class="conf"><p><strong>{_e(conf)} confidence</strong>, from {b.get('n_comps')} comps</p>
<p>{_e(why)}</p>{prov}<div class="side">{side}</div></div></section>""")
        parts.append(_moves(payload.get("position")))
    else:
        reasons = "".join(f"<li>{_e(for_paper(plain(r, ctx)))}</li>"
                          for r in out.get("escalation_reasons") or [])
        parts.append('<section class="value none"><div><p class="label">No value yet</p>'
                     '<p class="range">The tool stopped instead of guessing.</p>'
                     f"<ul>{reasons}</ul></div></section>")

    facts = {c.get("comp_id"): (c.get("characteristics") or {})
             for c in deal.get("candidates") or [] if isinstance(c, dict)}
    comps = (mb[1].get("comps") or []) if mb else []
    for i in range(0, len(comps), PER_PAGE):
        parts.append(_grid(sch, sx, comps[i:i + PER_PAGE], facts, len(comps), i))
    if comps:
        notes = []
        for i, c in enumerate(comps):
            bits = [f"{LINE.get(_line_key(ln.get('line')), str(ln.get('line')))}: "
                    f"{_signed(ln.get('amount')) or '$0'}" + (f" ({_tidy(ln.get('note'))})"
                                                              if ln.get("note") else "")
                    for ln in c.get("lines") or []]
            w = plain_weight(c.get("weight_reason")) if c.get("weight_reason") else ""
            notes.append(f"<li><strong>Comp {i + 1}, {_e(_street(c.get('address')))}.</strong> "
                         f"{_e('; '.join(bits)) + '.' if bits else 'No adjustments.'} {_e(w)}</li>")
        parts.append('<section class="block"><h2>How each comp was adjusted</h2>'
                     f'<ol class="plainlist">{"".join(notes)}</ol></section>')

    rates = [r for r in out.get("rates_used") or [] if r.get("used") and r.get("value") is not None]
    if rates:
        trs = "".join(
            f"<tr><td>{_e(_rate_name(r))}</td>"
            f"<td class=\"num\">{_e(_rate_text(r))}</td><td>"
            f"{_e(_rate_source(r))}"
            "</td></tr>" for r in rates)
        parts.append('<section class="block"><h2>What each feature is worth here</h2>'
                     f"<p class=\"sub\">{_e(_worth_sub(rates))}</p>"
                     f'<table class="simple"><tbody>{trs}</tbody></table></section>')

    left = [c for c in out.get("candidates") or [] if c.get("status") != "used"]
    if left:
        pc = P.get("candidates") or {}
        trs = "".join(f"<tr><td>{_e(_street(c.get('address')) or 'Unnamed sale')}</td><td>"
                      f"{_e(for_paper((pc.get(c.get('comp_id')) or {}).get('text') or plain(c.get('reason'), ctx)))}"
                      "</td></tr>" for c in left)
        parts.append(f'<section class="block"><h2>Sales looked at and left out ({len(left)})</h2>'
                     f'<table class="simple"><tbody>{trs}</tbody></table></section>')

    items = [for_paper(x.get("text")) for k in ("flags", "notes", "assumptions")
             for x in P.get(k) or []]
    # the provisional flag above already says it; drop the repeats
    items = [t for t in items if t and not (mb and out.get("provisional") and t.startswith("Provisional"))]
    cov = (payload.get("coverage") or {}).get("note")
    if items or cov:
        lis = "".join(f"<li>{_e(t)}</li>" for t in _collapse(items))
        parts.append('<section class="block"><h2>Notes</h2>'
                     f'<ul class="plainlist">{lis}</ul>{f"<p class=sub>{_e(cov)}</p>" if cov else ""}'
                     "</section>")
    parts.append('<footer><p>This is a comp analysis, not an appraisal.</p>'
                 f"<p>Run {_e(str(out.get('run_id') or '')[:8])}</p></footer>")
    title = f"Comp report, {_street(addr)}"
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{_e(title)}</title>'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<link rel="stylesheet" href="/static/report.css"></head><body>'
            '<div class="bar"><button id="save" type="button">Save as PDF or print</button>'
            '<span>In the print window, choose "Save as PDF".</span></div>'
            f'<main class="sheet">{"".join(parts)}</main>'
            '<script src="/static/report.js"></script></body></html>')


UI_SENTENCE = re.compile(r"[^.]*\b(Set condition|under House facts|under Comps used|under Left out|"
                         r"check the list under|listed under|Fill it in)\b[^.]*\.\s*")
INTERNAL_FACTS = ("after-repair facts", "rehab scope", "finished condition")


def _join(xs: list) -> str:
    xs = [x for x in xs if x]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


def for_paper(text: Any) -> str:
    """The interface's wording made fit for a printed report: no instructions
    about buttons on the page, and the owner in the third person."""
    t = re.sub(r"Rating those comps yourself under Comps used would raise it",
               "Confirming those comps' condition would raise it", str(text or ""))
    t = re.sub(r"Rating (.+?) yourself would raise it", r"Confirming the condition of \1 would raise it", t)
    t = UI_SENTENCE.sub("", t).strip()
    t = re.sub(r"\(listed under [^)]*\)", "", t)
    m = re.match(r"^Your numbers are used for (.+); the rest come from public records\.?$", t)
    if m:
        keep = [x for x in re.split(r", | and ", m.group(1)) if x not in INTERNAL_FACTS]
        t = f"The owner supplied: {_join(keep)}. The rest come from public records."
    t = re.sub(r"\bUsing your\b", "Using the owner's", t)
    t = re.sub(r"\byour condition rating\b", "the owner's condition rating", t)
    t = re.sub(r"\byour\b", "the owner's", t)
    t = re.sub(r"\byourself\b", "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def _tidy(note: Any) -> str:
    s = re.sub(r"\s*\(linear\)", "", str(note or ""))
    s = re.sub(r"\b(C[1-6])\s*->\s*(C[1-6])\b",
               lambda m: f"{COND[m.group(1)]} to {COND[m.group(2)]}".lower().capitalize(), s)
    s = s.replace("%/mo", "% a month")
    s = re.sub(r"\bmo\b", "months", s)
    s = re.sub(r"\bbsmt\b", "basement", s)
    s = re.sub(r"\bsf\b", "sq ft", s)
    s = re.sub(r" @ \$?(\d)", r" at $\1", s).replace(" x ", " × ")

    def money(m):
        v = float(m.group(1).replace(",", ""))
        return f"${v:,.0f}" if v >= 1000 else f"${v:,.2f}".replace(".00", "")
    s = re.sub(r"\$(\d[\d,]*(?:\.\d+)?)", money, s)
    return re.sub(r"(?<![\d$,])\d+\.\d{3,}", lambda m: f"{float(m.group(0)):.2f}", s)


def _k(v: Optional[float]) -> str:
    """Range ends, to the nearest $1,000 like the headline figure."""
    return "–" if v is None else f"${round(v / 1000) * 1000:,}"


def _collapse(items: list) -> list[str]:
    """'101 Main St: same note' repeated for many sales becomes one line."""
    groups: dict[str, list[str]] = {}
    order: list[tuple[str, str]] = []
    for t in items:
        m = re.match(r"^(\d[^:]{2,60}): (.+)$", str(t or ""))
        if m:
            if m.group(2) not in groups:
                order.append(("g", m.group(2)))
            groups.setdefault(m.group(2), []).append(m.group(1))
        elif t and ("t", str(t)) not in order:
            order.append(("t", str(t)))
    out = []
    for kind, v in order:
        if kind == "t":
            out.append(v)
        elif len(groups[v]) <= 2:
            out.append(f"{' and '.join(groups[v])}: {v}")
        else:
            out.append(f"{len(groups[v])} sales: {v}")
    return out
