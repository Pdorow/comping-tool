"""Short markdown memo for a run (KB 14.8 gate 12, SPEC 4).

Built only from the computed output dict: every number in the memo is a
number the code produced. The memo never names owners or sellers (no remarks,
verification logs or party fields are printed) and uses the word "appraisal"
only in the disclaimer sentence.
"""
from __future__ import annotations

import re
from typing import Optional

DISCLAIMER = "This is a comp analysis, not an appraisal."
_APPR = re.compile(r"apprais\w*", re.I)


def _safe(text) -> str:
    """Dynamic text: replace any form of the forbidden word, flatten pipes/newlines."""
    s = "" if text is None else str(text)
    s = _APPR.sub("valuation", s)
    return s.replace("|", "/").replace("\n", " ")


def _usd(x: Optional[float]) -> str:
    return "n/a" if x is None else f"${x:,.0f}"


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _rate_value(r: dict) -> str:
    v = float(r["value"])
    if r["unit"] == "usd":
        return f"${v:,.0f}"
    if r["unit"] == "usd_per_sf":
        return f"${v:,.2f}/sf"
    return f"{v:g}"


def _effect_cells(r: dict) -> tuple[str, str]:
    """(market percent effect, grouped-data check) for a derived rate; blank otherwise."""
    e = r.get("effect")
    if not e or e.get("pct") is None:
        return "", ""
    line = r["line"]
    t = e.get("t_stat")
    tt = f", t={t:.1f}" if t is not None else ""
    if line == "gla":
        eff = f"elasticity {e['elasticity']:.3f} ({e['pct']:.4f}%/sf){tt}"
        chk = "" if e.get("check_pct") is None else f"elasticity {e['check_pct']:.3f}"
    else:
        digits = 4 if line == "bsmt_finish" else 2
        unit = {"bath_full": "/bath", "bath_half": "/half bath", "garage_stall": "/stall",
                "bsmt_finish": "/sf"}.get(line, "/step")
        eff = f"{e['pct']:+.{digits}f}%{unit}{tt}"
        chk = "" if e.get("check_pct") is None else f"{e['check_pct']:+.{digits}f}%{unit}"
    if e.get("price_level"):
        where = "GLA band" if e.get("price_level_basis") == "subject_gla_band" else "all sales"
        eff += f" at {_usd(e['price_level'])} ({where})"
    if chk and e.get("check_usd") is not None:
        chk += f" ({_usd(e['check_usd'])})" if line not in ("gla", "bsmt_finish") else \
            f" (${e['check_usd']:,.2f}/sf)"
    if e.get("weak_support"):
        chk = (chk + " weak support").strip()
    return _safe(eff), _safe(chk)


def _value_rows(out: dict) -> list[str]:
    lines = ["| Value | Point | Low | High | Grade |", "|---|---|---|---|---|"]
    for key, label in (("market_as_is", "Market as-is"), ("arv", "ARV")):
        b = out.get(key)
        if b:
            lines.append(f"| {label} | {_usd(b['point'])} | {_usd(b['low'])} | "
                         f"{_usd(b['high'])} | {b['grade']} |")
        else:
            reason = out.get(f"{key}_reason") or "not computed"
            lines.append(f"| {label} | n/a | | | {_safe(reason)} |")
    m = out.get("investor_mao")
    if m:
        lines.append(f"| Investor MAO (flip) | {_usd(m['flip'])} | | | |")
        lines.append(f"| Investor MAO (wholesale) | {_usd(m['wholesale'])} | | | |")
        lines.append(f"| 70% screen | {_usd(m['seventy_pct_screen'])} | | | |")
    else:
        lines.append(f"| Investor MAO | n/a | | | "
                     f"{_safe(out.get('investor_mao_reason') or 'not computed')} |")
    return lines


def _main_block(out: dict) -> Optional[dict]:
    return out.get("arv") if out.get("premise") == "arv" else out.get("market_as_is")


def _top_reasons(out: dict) -> list[str]:
    b = _main_block(out)
    if not b:
        return []
    r = []
    ur, ar = b.get("unadjusted_range"), b.get("adjusted_range")
    if ur and ar:
        r.append(f"{b['n_comps']} comps; adjustments tightened the spread from "
                 f"{_usd(ur[1] - ur[0])} to {_usd(ar[1] - ar[0])}")
    if b.get("weights"):
        top = max(b["weights"], key=lambda w: w["weight"])
        r.append(f"heaviest weight {top['weight']:.2f} on {top['comp_id']} "
                 f"({_safe(top['reason'])})")
    derived = [x for x in b.get("rates_used", []) if x["used"] and x["source"] == "derived"]
    if derived:
        r.append("rates derived from local sales for: "
                 + ", ".join(f"{x['line']} (n={x['n']})" for x in derived))
    elif b.get("grade_reasons"):
        r.append(_safe(b["grade_reasons"][0]))
    return r[:3]


def _top_risks(out: dict) -> list[str]:
    risks: list[str] = []
    b = _main_block(out)
    if b:
        risks += [g for g in b.get("grade_reasons", []) if "cap" in g and "no change" not in g]
        cr = out.get("condition_range")
        if cr:
            risks.append(f"subject condition range {'-'.join(cr['conditions'])}: value spread "
                         f"{_usd(cr['spread'])}")
        unknown = [c["comp_id"] for c in b.get("comps", []) if c.get("concessions_usd") is None]
        if unknown:
            risks.append("concessions unknown on " + ", ".join(unknown) + " (weight x0.5)")
    risks += out.get("flags") or []
    risks += [g for g in (b or {}).get("grade_reasons", []) if "no change" in g]
    return [_safe(x) for x in risks[:3]]


def _provisional_section(prov: dict) -> list[str]:
    L = ["## Provisional condition ratings (no photos)",
         "| Comp | Rating | Source | Evidence |", "|---|---|---|---|"]
    for cid, f in sorted((prov.get("fallback_ratings") or {}).items()):
        ev = "; ".join(str(x) for x in (f.get("evidence") or [])[:6])
        L.append(f"| {_safe(cid)} | {_safe(f.get('condition'))} | {_safe(f.get('source'))} | "
                 f"{_safe(ev)} |")
    L.append("")
    un = prov.get("unadjusted_by_comp") or {}
    if prov.get("unadjusted_lines"):
        L.append("Lines with no usable rate, left unadjusted (comps ranked toward matching): "
                 + ", ".join(prov["unadjusted_lines"]) + ".")
        for cid, items in sorted(un.items()):
            L.append(f"- {_safe(cid)}: " + "; ".join(_safe(x) for x in items))
        L.append("")
    sens = prov.get("sensitivity") or {}
    if sens:
        L.append("Sensitivity (weighted value with the market estimate that was not usable "
                 "applied, same comps and weights):")
        for line, d in sorted(sens.items()):
            L.append(f"- {line} at {_usd(d['rate_usd'])}{'/sf' if 'sf' in d['unit'] else ''} "
                     f"(t {d.get('t_stat') or 0:.2f}): without {_usd(d['weighted_without'])}, "
                     f"with {_usd(d['weighted_with'])} ({d['difference']:+,.0f})")
        L.append("")
    return L


def build_memo(out: dict) -> str:
    L: list[str] = []
    prov = out.get("provisional")
    L.append(f"# {'PROVISIONAL ' if prov else ''}Comp analysis: "
             f"{_safe(out.get('subject_address') or 'unknown subject')}")
    L.append("")
    L.append(DISCLAIMER)
    L.append("")
    if prov:
        L.append("**PROVISIONAL**: " + _safe(prov.get("reason")) + ". Grade capped at C; range "
                 f"widened to at least +/-{prov.get('range_band_pct', 8):g}%.")
        L.append("")
    L.append(f"- Run: {_safe(out.get('run_id'))}")
    L.append(f"- Status: {_safe(out.get('status'))}")
    L.append(f"- Purpose / premise: {_safe(out.get('purpose'))} / {_safe(out.get('premise'))}")
    L.append(f"- Effective date: {_safe(out.get('effective_date'))}")
    if out.get("confidence"):
        L.append(f"- Confidence grade: {out['confidence']} (before caps: "
                 f"{out.get('grade_before_caps')})")
    L.append(f"- Code version: {_safe(out.get('code_version'))}")
    fs = out.get("fact_sources") or {}
    if fs.get("note"):
        L.append(f"- Property facts: {_safe(fs['note'])}")
    sa = out.get("subject_attachment") or {}
    if sa.get("type"):
        L.append(f"- Attachment: {_safe(sa['type'])}"
                 + (f" ({_safe(sa['source'])})" if sa.get("source") else ""))
    L.append("")

    if out.get("escalation_reasons"):
        L.append("## Needs a person")
        L += [f"- {_safe(r)}" for r in out["escalation_reasons"]]
        L.append("")

    L.append("## Value")
    L += _value_rows(out)
    cr = out.get("condition_range")
    if cr:
        pts = ", ".join(f"{k}: {_usd(v)}" for k, v in cr["points"].items())
        L.append("")
        L.append(f"Subject interior not seen (R21): as-is at {pts}; spread "
                 f"{_usd(cr['spread'])}; the lower value ({cr['chosen']}) is reported.")
    L.append("")

    if prov:
        L += _provisional_section(prov)
    reasons = _top_reasons(out)
    if reasons:
        L.append("## Top reasons")
        L += [f"{i}. {_safe(x)}" for i, x in enumerate(reasons, 1)]
        L.append("")
    risks = _top_risks(out)
    if risks:
        L.append("## Top risks")
        L += [f"{i}. {x}" for i, x in enumerate(risks, 1)]
        L.append("")

    comps = out.get("comps") or []
    if comps:
        L.append("## Comps used")
        L.append("| Comp | Address | Sale price | Contract | Adjusted | Net % | Gross % | Weight "
                 "| Condition (evidence, status) |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for c in comps:
            est = " (est.)" if c.get("contract_date_estimated") else ""
            w = "n/a" if c.get("weight") is None else f"{c['weight']:.2f}"
            L.append(f"| {_safe(c['comp_id'])} | {_safe(c['address'])} | {_usd(c['sale_price'])} "
                     f"| {c.get('contract_date')}{est} | {_usd(c['adjusted'])} | "
                     f"{_pct(c['net_pct'])} | {_pct(c['gross_pct'])} | {w} | "
                     f"{c.get('condition')} ({c.get('condition_confidence')}, "
                     f"{c.get('rating_status')}) |")
        L.append("")
        L.append("Adjustments per comp:")
        for c in comps:
            parts = [f"{_safe(gl['line'])} {gl['amount']:+,.0f}" for gl in c.get("lines", [])]
            L.append(f"- {_safe(c['comp_id'])}: " + (", ".join(parts) if parts else "none"))
        L.append("")

    rates = [r for r in out.get("rates_used") or []]
    if rates:
        L.append("## Rates used")
        L.append("| Line | Market effect | Rate used | Unit | Second check | Source | Level | n "
                 "| Fallback | Used | Basis |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for r in rates:
            eff, chk = _effect_cells(r)
            L.append(f"| {_safe(r['line'])} | {eff} | {_rate_value(r)} | {r['unit']} | {chk} "
                     f"| {_safe(r['source'])} "
                     f"| {_safe(r['level'])} | {r['n'] if r.get('n') is not None else ''} | "
                     f"{'yes' if r.get('is_fallback') else 'no'} | "
                     f"{'yes' if r.get('used') else 'no'} | {_safe(r.get('basis'))} |")
        L.append("")

    others = [c for c in out.get("candidates") or [] if c["status"] != "used"]
    if others:
        L.append("## Rejected and support-only candidates")
        L.append("| Comp | Status | Reason |")
        L.append("|---|---|---|")
        for c in others:
            L.append(f"| {_safe(c['comp_id'])} | {c['status']} | {_safe(c['reason'])} |")
        L.append("")

    cc = out.get("cross_checks") or {}
    if cc:
        L.append("## Cross-checks")
        L.append(f"- Actives and pendings: {_safe(cc.get('actives_pendings'))}")
        L.append(f"- Highest candidate sale in 12 months: {_usd(cc.get('neighborhood_ceiling'))}")
        L.append(f"- Highest area sale in 12 months: {_usd(cc.get('area_max_price_12mo'))}")
        if cc.get("avm_gap_pct") is not None:
            L.append(f"- AVM gap: {_pct(cc['avm_gap_pct'])}")
        L.append(f"- Prior subject sales: {_safe(cc.get('prior_subject_sales'))}")
        L.append("")

    if out.get("assumptions"):
        L.append("## Assumptions")
        L += [f"- {_safe(a)}" for a in out["assumptions"]]
        L.append("")
    if out.get("notes"):
        L.append("## Notes")
        L += [f"- {_safe(n)}" for n in out["notes"]]
        L.append("")
    return "\n".join(L).rstrip() + "\n"
