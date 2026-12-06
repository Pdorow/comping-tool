"""Plain-language wording (comping/web/plain.py), on strings taken from real runs
(437 Patricia St, Elkhorn; 866 Steven St, Sun Prairie) and from the pipeline source."""
import re

import pytest

from comping.web.plain import fallback, plain, plain_run, plain_weight

JARGON = re.compile(r"\bR\d+\b|\bKB\b|--extra|cond:|\|t\||\bmin_n\b|\bn=\d|\bt \d|_|\bps\d{6,}")

REAL = [
    # stop reasons and value reasons
    "R1 only 0 comp(s) survive screening for the arv premise (need 3 verified closed comps <= 12 months); widen the search or review the support-only list",
    "cannot compute: missing rate 'gla' (no derived rate: |t| 0.76 < 2; and no starter sheet value) needed by comp(s) ps1854064611-2026-08-24, ps1854073333-2026-09-30",
    "subject gate: subject finished basement sf unknown for the as_is premise (every grid line needs the subject's value)",
    "subject gate: subject garage stalls unknown for the arv premise (every grid line needs the subject's value)",
    "R16 confidence D: no automated offer; human review required",
    "as-is value not computed: subject as-is condition unknown (give subject.condition, or interior_seen false with subject_condition_range)",
    "no MAO inputs supplied", "no value: run stopped",
    # candidate reasons
    "condition C3 differs from the subject's C2 and there is no supported rate for cond:C3->C2 (a provisional run does not invent one)",
    "condition from the assessor prior only (no listing evidence): support only for ARV; KB 6.2 condition C4 is more than one step from the subject's C2",
    "KB 6.2 condition C4 is more than one step from the subject's C2",
    "R5 GLA 1900 sf is outside +/-25% of the subject's 1344 sf",
    "R2 multi-parcel sale",
    "arm's-length status unclear (KB 14.9): support only until verified",
    "attachment detached differs from the subject's zero_lot_line (3 eligible zero_lot_line comps)",
    "attachment detached differs from the subject's zero_lot_line and there is no measured attachment rate: shown as context, not blended into the value",
    "contract 64.8 months before the effective date (> 24)",
    'intake: listing text says multi-unit ("duplex")',
    "intake: not single-family (Condominium (Residential))",
    "no condition rating at sale: cannot be an ARV comp (KB 14.9)",
    "ranked below the selected comps (score -2.5)",
    # flags
    "KB 6.4 not bracketed on: gla",
    "R9 adjusted range wider than +/-10% of the median",
    "attachment: 3 used comp(s) differ from the subject on zero lot line vs detached and are not adjusted (no measured rate: |t| 0.35 < 2; only 3 sales on one side (< 5)); grade capped at C",
    "comp ps1854064606-2025-06-18: contract 18.9 months old (same-type window widened to 24 months, subject type rare); not time-adjusted (trend not significant), weight x0.75",
    # notes
    "5 detached comp(s) kept as context only: no measured attachment rate",
    "PROVISIONAL: condition ratings from listing text (no photos); grade capped at C, range widened; photo ratings will replace them",
    "added ps1854075039-2026-06-11 to bracket baths (KB 6.4)",
    "area sales left out at intake: 73 (multi-parcel sale: 8, no honest price or sale date: 4, not arm's length: 8, not single-family: 50, sale date outside the pull window: 3)",
    "bath_half: no usable rate (n=91 < min_n=150); differences left unadjusted, comps ranked toward matching",
    "bath_half: no usable rate (|t| 1.31 < 2; n=99 < min_n=150); differences left unadjusted, comps ranked toward matching",
    "garage not bracketed: no candidate on the missing side",
    "gate 8: adjusted range 16,228 is slightly wider than the unadjusted range 7,500, but both are within 3% of the median; no stop",
    "rates: residual trim not applied: 10 of 99 sales beyond 2.5 MAD exceeds the 10% cap (sample too dirty: weak support)",
    "rates: residual trim: 8 of 99 sales beyond 2.5 MAD removed before the fit",
    "status needs_review: PROVISIONAL value (no photo condition ratings)",
    "subject gla_sf: using 1344 (user); the assessor record says 1418.0",
    "subject fact sources: attachment=user (--extra): owner-stated 2026-12-05: zero lot line, not a condo, baths_full=user (--extra), beds=user (--extra), year_built=assessor",
    # grade reasons, assumptions
    "C: 3 comps; oldest contract 18.9 mo; half-range 2.6% of point; 0 comp(s) gross >= 15%",
    "PROVISIONAL: comp conditions from listing text (no photo ratings); grade capped at C",
    "R23 ARV comp condition evidence weaker than inferred_strong (ps1854064606-2025-06-18): cap C (no change)",
    "attachment difference left unadjusted (no measured attached rate): cap C (no change)",
    "range extends past the adjusted comps to contain the point",
]

SOURCE_ONLY = [
    "R18 no source id", "no positive sale price", "no closing date",
    "contract date 2026-12-20 is after the effective date 2026-12-05",
    "R4 crosses a boundary (Elkhorn vs Delavan) with no measured boundary rate",
    "R3 reo sale without a condition-at-sale rating",
    "R8 gross adjustment > 40%: support only (KB 10.1)",
    "R1 only 2 comp(s) left after removing comps with gross adjustments > 40% (ps1-2026-01-01)",
    "gate 8: adjusted range 40,000 is wider than the unadjusted range 20,000; investigate rates and comps (KB 8.5, 10.5 #6)",
    "R19 ARV premise with no written rehab scope and no target condition: grade D; stop and ask for the scope (KB A.1)",
    "R11 ARV 410,000 is above the highest candidate sale in 12 months (380,000): written justification and human review required",
    "R12 value differs from the AVM median by 22.0%: review",
    "R20 2 fallback rates used (gla, bath_full): cap C",
    "R22 rate 'gla' from region level: cap B",
    "cannot compute: missing rate 'time' (trend not significant)",
    "effective date not given; used today (2026-12-05)",
    "ps1-2026-01-01: photo rating skipped (no ANTHROPIC_API_KEY)",
    "R10 finish tier luxury differs from the plan",
    "data gap: comp garage_stalls unknown",
    "some brand-new message with R7 and KB 9.9 and cond:C4->C3 in it",
]


@pytest.mark.parametrize("text", REAL + SOURCE_ONLY)
def test_every_message_reads_plain(text):
    out = plain(text, split=True) if not text.startswith(("R1 ", "cannot", "gate", "subject")) else plain(text)
    assert out and not out[0].islower() and out.endswith((".", "!", "?"))
    assert not JARGON.search(out), out


def test_before_after_examples():
    assert plain("condition C3 differs from the subject's C2 and there is no supported rate for "
                 "cond:C3->C2 (a provisional run does not invent one)", split=True) == (
        'Rated "Updated, move-in ready"; there is no measured price step from there to '
        '"Fully remodeled" yet.')
    assert plain("R5 GLA 1900 sf is outside +/-25% of the subject's 1344 sf", split=True) == (
        "At 1,900 sq ft, too far in size from this house's 1,344 sq ft.")
    assert plain("subject gate: subject garage stalls unknown for the arv premise (every grid line "
                 "needs the subject's value)") == (
        "This house's number of garage stalls is not known. Fill it in under House facts.")
    assert plain_weight("base 1/(gross 0.6% + 2%); x0.5 (concessions unknown); x0.9 contract date "
                        "estimated; x0.75 contract 18.9 months old, not time-adjusted") == (
        "Adjusted 0.6% in total. Less weight: seller concessions unknown, contract date "
        "estimated, sold 19 months ago with no trend adjustment.")


def test_fallback_strips_codes_keeps_words():
    t = fallback("R7 something odd happened (KB 9.9); see cond:C4->C3, |t| 0.5 < 2")
    assert "R7" not in t and "KB" not in t and "|t|" not in t
    assert '"Dated but livable"' in t and "omething odd happened" in t


def _run_437():
    """The stored 437 Patricia St run at C2 (trimmed): no comp at C2, two twin
    homes rated only from the assessor card."""
    r1 = ("R1 only 0 comp(s) survive screening for the arv premise (need 3 verified closed "
          "comps <= 12 months); widen the search or review the support-only list")
    prior = ("condition from the assessor prior only (no listing evidence): support only for ARV; "
             "KB 6.2 condition C4 is more than one step from the subject's C2")
    return {"premise": "arv", "escalation_reasons": [r1], "flags": [], "notes": [],
            "candidates": [
                {"comp_id": "ps1854074096-2025-07-21", "status": "support_only",
                 "address": "425 Patricia St, Elkhorn, WI 53121", "reason": prior},
                {"comp_id": "ps1854064606-2025-06-18", "status": "support_only",
                 "address": "410 E 3rd Ave, Elkhorn, WI 53121", "reason": prior},
                {"comp_id": "ps1854064611-2026-08-24", "status": "rejected",
                 "address": "418 E 3rd Ave, Elkhorn, WI 53121",
                 "reason": "condition C3 differs from the subject's C2 and there is no supported "
                           "rate for cond:C3->C2 (a provisional run does not invent one)"}]}


def test_437_stop_names_the_unrated_comps():
    p = plain_run(_run_437())
    stop = p["escalation_reasons"][0]
    assert stop["detail"].startswith("R1 only 0")
    assert "425 Patricia St and 410 E 3rd Ave have no condition rating" in stop["text"]
    assert 'No comp is rated "Fully remodeled"' in stop["text"]
    assert 'value it as "Updated, move-in ready"' in stop["text"]
    assert not JARGON.search(stop["text"])
    c = p["candidates"]["ps1854074096-2025-07-21"]
    assert c["detail"].startswith("condition from the assessor prior only")
    assert not JARGON.search(c["text"])


def test_long_unrated_list_is_counted_not_listed():
    out = {"escalation_reasons": ["R1 only 0 comp(s) survive screening for the arv premise"],
           "candidates": [{"comp_id": f"ps18540{i:05d}-2026-01-01", "address": f"{i} Main St",
                           "reason": "no condition rating at sale: cannot be an ARV comp (KB 14.9)"}
                          for i in range(9)]}
    t = plain_run(out)["escalation_reasons"][0]["text"]
    assert "9 nearby sales have no condition rating" in t and "Main St" not in t


def test_confidence_line_says_why_and_what_would_raise_it():
    from comping.web.plain import confidence_line
    # the 437 Patricia St copy after rating 425 Patricia and 410 E 3rd yourself
    comp = lambda cid, addr, st, cd: {"comp_id": cid, "address": addr, "rating_status": st,  # noqa: E731
                                      "contract_date": cd, "condition_confidence":
                                      "inferred_weak" if st == "listing_text" else "inferred_strong"}
    out = {"premise": "arv", "effective_date": "2026-12-05", "arv": {
        "grade": "C", "grade_reasons": [
            "C: 3 comps; oldest contract 18.9 mo; half-range 2.6% of point; 0 comp(s) gross >= 15%",
            "R23 ARV comp condition evidence weaker than inferred_strong (ps1854064611-2026-08-24): cap C (no change)",
            "PROVISIONAL: comp conditions from listing text (no photo ratings); grade capped at C"],
        "comps": [comp("ps1854064611-2026-08-24", "418 E 3rd Ave, Elkhorn, WI", "listing_text", "2026-07-15"),
                  comp("ps1854064606-2025-06-18", "410 E 3rd Ave, Elkhorn, WI", "human_confirmed", "2025-05-09"),
                  comp("ps1854074096-2025-07-21", "425 Patricia St, Elkhorn, WI", "human_confirmed", "2025-06-11")]}}
    assert confidence_line(out) == (
        "Fair because 418 E 3rd Ave is rated only from its listing description, not photos, two comps sold over a year ago "
        "and only 3 comps qualified. Rating 418 E 3rd Ave yourself would raise it.")
    assert plain_run(out)["confidence"]["text"].startswith("Fair because")
    out["arv"]["grade"] = None
    assert confidence_line(out) is None


def test_provisional_is_said_once_in_notes():
    from comping.web.plain import plain_run
    out = {"notes": ["PROVISIONAL: condition ratings from listing text (no photos); grade capped at C",
                     "status needs_review: PROVISIONAL value (no photo condition ratings)"]}
    texts = [x["text"] for x in plain_run(out)["notes"]]
    assert sum(t.startswith("Provisional") for t in texts) == 1


def test_counts_read_as_words_not_sale_s():
    from comping.web.plain import plain
    t = plain("not adjusted because a record does not show it: bsmt_finish (4 comp(s))")
    assert "comp(s)" not in t and "4 comps" in t
    t = plain("1 sale(s) show no finished basement on the assessor card but the listing "
              "describes a finished lower level, so their finished basement is treated as "
              "unknown and not adjusted: 1 Main St")
    assert t.startswith("1 sale shows")
    assert "Dated but livable\", dated" not in plain(
        "this house's condition today is not known, so it is valued as typical (C4); tell the "
        "tool its real condition to firm this up")
