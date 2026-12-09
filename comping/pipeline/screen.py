"""Candidate screening (KB 3.1, 3.7, 6.2, 11.1, 14.4 R2-R5, R10, R18, R23, 14.9).

``screen`` returns one (comp, status, reason) per candidate, in input order.
status is "used" (eligible; ranking decides which are finally used),
"support_only" or "rejected". Every non-eligible candidate carries a reason
naming the rule. Pure: no I/O.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from comping import sizes
from comping.compute import effective_contract_date, months_between
from comping.models import CONDITIONS, Comp, Subject

DISTRESSED = {"reo", "short_sale", "estate"}
FALLBACK_STATUSES = {"listing_text", "assessor_prior", "assumed_typical"}   # no-photo condition ratings
GLA_BAND = 0.25          # R5
LENIENT_GLA_BAND = 0.35  # best effort: same-type comps when fewer than 3 qualify at 25%
LENIENT_MIN_SAME = 3
SUPPORT_AGE_MONTHS = 12  # older -> support only (KB 6.2)
REJECT_AGE_MONTHS = 24   # older -> rejected
NOT_A_CONDO = "not a condo; the subject is a condo unit (houses are not used as comps for a condo)"
MIN_SAME_ATTACHMENT = 3  # fewer same-type comps: the attachment type is rare
RARE_TYPE_AGE_MONTHS = 24  # same-type window when the type is rare (KB 6.2 extension)
DATA_LINES = [("gla_sf", "gla"), ("baths_full", "bath_full"), ("baths_half", "bath_half"),
              ("bsmt_finished_sf", "bsmt_finish"), ("garage_stalls", "garage_stall")]


def _norm(s: Optional[str]) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def has_source_id(comp: Comp) -> bool:
    ids = comp.source_ids or {}
    return any(v is not None and str(v).strip() for v in ids.values())


def _r2(comp: Comp) -> Optional[str]:
    deed = _norm(comp.deed_type)
    if comp.sale_type == "related_party":
        return "R2 related-party sale"
    if "quit" in deed:
        return f"R2 quit claim deed ({comp.deed_type})"
    if "sheriff" in deed:
        return f"R2 sheriff's deed ({comp.deed_type})"
    if comp.multi_parcel:
        return "R2 multi-parcel sale"
    if comp.fractional_interest:
        return "R2 fractional interest"
    return None


def screen_one(comp: Comp, subject: Subject, premise: str,
               effective_date: date, *,
               support_age_months: float = SUPPORT_AGE_MONTHS,
               lenient: bool = False,
               gla_band: float = GLA_BAND) -> tuple[str, Optional[str]]:
    """lenient (best-effort runs): weak or assumed condition evidence, a
    condition more than one step away and unknown non-size facts no longer
    keep a comp out; the run adjusts, flags and down-weights instead."""
    support: list[str] = []

    # R18
    if not has_source_id(comp):
        return "rejected", "R18 no source id"
    # attachment: a condo is not comparable to a fee-simple house
    sa = subject.valued_characteristics(premise).attachment
    ca = comp.characteristics.attachment
    if sa == "condo" and ca != "condo":
        return "rejected", NOT_A_CONDO
    if ca == "condo" and sa != "condo":
        if comp.characteristics.condo_twin and sa == "zero_lot_line":
            support.append("condo-platted twin home: shown as support, kept out of the main "
                           "comps (a condo, not a fee-simple zero-lot-line parcel)")
        else:
            return "rejected", f"condominium; the subject is {sa or 'not a condo'}"
    # R2
    why = _r2(comp)
    if why:
        return "rejected", why
    # price and date
    if comp.sale_price is None or comp.sale_price <= 0:
        return "rejected", "no positive sale price"
    if comp.closing_date is None:
        return "rejected", "no closing date"
    contract, _est = effective_contract_date(comp)
    if contract > effective_date:
        return "rejected", (f"contract date {contract} is after the effective date "
                            f"{effective_date} (not known as of the effective date)")
    if comp.closing_date > effective_date:
        support.append(f"closed {comp.closing_date}, after the effective date (pending then)")
    # arm's-length unclear
    if comp.sale_type == "other":
        support.append("arm's-length status unclear (KB 14.9): support only until verified")
    if premise == "arv" and comp.sale_type == "investor":
        support.append("investor sale is an as-is investor price, not a retail ARV comp (KB 3.1)")
    # R4
    if comp.crosses_boundary and comp.location_adj_usd is None:
        return "rejected", "R4 crosses a boundary with no supported location adjustment"
    # R5
    sg, cg, basis = sizes.pair(subject.valued_characteristics(premise), comp.characteristics)
    on = " total finished (incl. lower level)" if basis == sizes.TOTAL else ""
    if sg is None or cg is None:
        support.append("R5 GLA unknown, cannot check the +/-25% band")
    elif sg > 0 and abs(cg - sg) / sg > gla_band:
        support.append(f"R5 GLA {cg:g} sf{on} is outside +/-{gla_band:.0%} of the subject's "
                       f"{sg:g} sf{on}")
    # condition at sale
    if comp.condition is None:
        if premise == "arv":
            return "rejected", "no condition rating at sale: cannot be an ARV comp (KB 14.9)"
        support.append("no condition rating at sale: support only for as-is (KB 14.9)")
    # condition from the no-photo fallback (comping.condition_fallback)
    if comp.rating_status == "assessor_prior" and premise == "arv" and not lenient:
        support.append("condition from the assessor prior only (no listing evidence): "
                       "support only for ARV")
    # R23 (a listing-text fallback rating is allowed through; the run is then
    # PROVISIONAL, grade capped at C, until photo ratings replace it)
    if (premise == "arv" and comp.condition_confidence in ("inferred_weak", "none")
            and comp.rating_status not in FALLBACK_STATUSES):
        support.append(f"R23 condition evidence '{comp.condition_confidence}' is weaker than "
                       "inferred_strong")
    # age
    age = months_between(contract, effective_date)
    if age > REJECT_AGE_MONTHS:
        return "rejected", f"contract {age:.1f} months before the effective date (> 24)"
    if age > support_age_months:
        support.append(f"contract {age:.1f} months before the effective date "
                       f"(> {support_age_months:g})")
    # R3
    if comp.sale_type in DISTRESSED and (comp.condition is None
                                         or comp.condition_confidence == "none"):
        support.append(f"R3 {comp.sale_type} sale without a condition-at-sale rating")
    # condition tier (KB 6.2, 11.1)
    sc = subject.valued_condition(premise)
    if comp.condition in CONDITIONS and sc in CONDITIONS:
        steps = abs(CONDITIONS.index(comp.condition) - CONDITIONS.index(sc))
        # KB 6.2 allows one condition step with an adjustment (KB 13 uses a C4
        # comp in a C3 ARV grid). Ranking prefers an exact match (KB 11.1).
        if steps > (3 if lenient else 1):
            support.append(f"KB 6.2 condition {comp.condition} is more than one step from the "
                           f"subject's {sc}")
    # R10 finish tier
    if (premise == "arv" and subject.finish_tier and comp.finish_tier
            and comp.finish_tier != subject.finish_tier):
        support.append(f"R10 finish tier {comp.finish_tier} differs from the funded scope "
                       f"({subject.finish_tier})")
    # data gaps: a used comp must be computable on every line the subject has
    sch = subject.valued_characteristics(premise)
    for attr, line in DATA_LINES:
        if lenient and line != "gla":
            continue
        if getattr(sch, attr) is not None and getattr(comp.characteristics, attr) is None:
            support.append(f"data gap: comp {line} unknown")

    if support:
        return "support_only", "; ".join(support)
    return "used", None


def screen(candidates: list[Comp], subject: Subject, premise: str,
           effective_date: date, *, lenient: bool = False,
           support_age_months: float = SUPPORT_AGE_MONTHS
           ) -> list[tuple[Comp, str, Optional[str]]]:
    """Apply the screening rules in order (SPEC 4). See module docstring.

    Attachment (after the per-comp rules), when the subject is zero lot line or
    detached:
    * rare type: fewer than MIN_SAME_ATTACHMENT eligible same-type comps within
      12 months. Same-type comps are then screened again with a 24-month window
      (RARE_TYPE_AGE_MONTHS) before any other-type comp counts; the run time-
      adjusts them when the trend is significant and otherwise flags them and
      lowers their weight (compute.reconcile.weights).
    * with at least MIN_SAME_ATTACHMENT eligible same-type comps, eligible comps
      of the other type become support only. With fewer, run.value_premise
      keeps them only if a measured attached rate exists (else support only,
      shown as context).

    support_age_months: a best-effort run that widened its search (run.WIDEN_STEPS)
    accepts sales up to that age."""
    from comping.pipeline.rank import attachment_mismatch
    out = [(c, *screen_one(c, subject, premise, effective_date, lenient=lenient,
                           support_age_months=support_age_months)) for c in candidates]
    sa = subject.valued_characteristics(premise).attachment
    typed = sa in ("detached", "zero_lot_line")

    def kin(c: Comp) -> bool:
        return (not typed) or c.characteristics.attachment == sa

    if not typed:
        if lenient and sum(1 for _, s, _ in out if s == "used") < LENIENT_MIN_SAME:
            out = _widen_gla(out, subject, premise, effective_date, kin, support_age_months)
        return out
    same = sum(1 for c, s, _ in out if s == "used" and c.characteristics.attachment == sa)
    age = support_age_months
    if same < MIN_SAME_ATTACHMENT:
        age = max(RARE_TYPE_AGE_MONTHS, support_age_months)
        out = [(c, *screen_one(c, subject, premise, effective_date,
                               support_age_months=age, lenient=lenient))
               if c.characteristics.attachment == sa and s != "used" else (c, s, r)
               for c, s, r in out]
        same = sum(1 for c, s, _ in out if s == "used" and c.characteristics.attachment == sa)
    if lenient and same < LENIENT_MIN_SAME:
        out = _widen_gla(out, subject, premise, effective_date, kin, age)
        same = sum(1 for c, s, _ in out if s == "used" and c.characteristics.attachment == sa)
    if same < MIN_SAME_ATTACHMENT:
        return out
    return [(c, "support_only", f"attachment {c.characteristics.attachment} differs from the "
             f"subject's {sa} ({same} eligible {sa} comps)")
            if s == "used" and attachment_mismatch(c, subject, premise) else (c, s, r)
            for c, s, r in out]


def _widen_gla(out, subject: Subject, premise: str, effective_date: date, kin, age):
    """Best effort only: too few comps of the subject's own kind qualify, so
    same-kind comps held back by size alone are screened again with the wider
    LENIENT_GLA_BAND. The GLA line then adjusts the size difference; the run
    flags it. Other-kind comps are never widened."""
    res = []
    for c, s, r in out:
        if s == "support_only" and kin(c) and (r or "").startswith("R5 GLA") and "; " not in r:
            s2, r2 = screen_one(c, subject, premise, effective_date, support_age_months=age,
                                lenient=True, gla_band=LENIENT_GLA_BAND)
            if s2 == "used":
                res.append((c, s2, r2))
                continue
        res.append((c, s, r))
    return res
