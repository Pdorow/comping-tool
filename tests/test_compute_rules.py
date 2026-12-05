"""Rule tests for comping.compute: grid edge cases, QC, weights, grades, caps.

All rates and prices are synthetic test fixtures, not market rates.
"""
from datetime import date

import pytest

from comping.compute import (apply_caps, base_grade, bracketing, build_row,
                             cash_equivalent, effective_contract_date,
                             gross_flags, months_between, reconcile,
                             round_half_up, time_factor, used_rate_lines,
                             weights)
from comping.models import (Characteristics, Comp, GridRow, Rate, RateTable,
                            Reconciliation, Subject)

EFF = date(2026, 12, 1)


def ch(**kw):
    base = dict(gla_sf=1500, baths_full=2, baths_half=0, bsmt_finished_sf=0, garage_stalls=2)
    base.update(kw)
    return Characteristics(**base)


def subject(cond="C3", **kw):
    return Subject(address="s", characteristics=ch(**kw), condition=cond,
                   condition_confidence="photos")


def comp(cid="X", price=300000, cond="C3", conc=0.0, **kw):
    extra = {k: kw.pop(k) for k in list(kw) if k in Comp.__dataclass_fields__}
    return Comp(comp_id=cid, source_ids={"retr_doc": "D-" + cid}, sale_price=price,
                closing_date=date(2026, 10, 1), contract_date=date(2026, 9, 1),
                concessions_usd=conc, condition=cond, condition_confidence="photos",
                characteristics=ch(**kw), **extra)


def table(*extra, time=0.0, **kw):
    rates = [Rate(line="time", value=time, unit="pct_per_month"),
             Rate(line="gla", value=50, unit="usd_per_sf"),
             Rate(line="bath_full", value=7000, unit="usd"),
             Rate(line="bath_half", value=3000, unit="usd"),
             Rate(line="bsmt_finish", value=15, unit="usd_per_sf"),
             Rate(line="garage_stall", value=6000, unit="usd"),
             *extra]
    return RateTable(rates=rates, **kw)


def amt(row, line):
    return sum(g.amount for g in row.lines if g.line == line)


# ------------------------------------------------------------ helpers / dates

def test_round_half_up():
    assert round_half_up(1675, 100) == 1700
    assert round_half_up(2167.5, 100) == 2200
    assert round_half_up(2250, 100) == 2300          # banker's would give 2200
    assert round_half_up(2.5) == 3
    assert round_half_up(-2.5) == -3
    assert round_half_up(335000 * 0.005, 100) == 1700  # float noise tolerated
    assert round_half_up(1234.5, 0) == 1234.5


def test_months_and_time_factor():
    assert months_between(date(2026, 1, 1), date(2026, 1, 31)) == pytest.approx(30 / 30.44)
    f = time_factor(date(2026, 1, 1), date(2026, 7, 1), rate_pct_per_month=0.5)
    assert f == pytest.approx(1 + 0.005 * 181 / 30.44)
    series = {"2026-01": 200.0, "2026-07": 210.0}
    assert time_factor(date(2026, 1, 15), date(2026, 7, 2), series=series) == pytest.approx(1.05)
    with pytest.raises(ValueError):
        time_factor(date(2026, 2, 1), date(2026, 7, 1), series=series)
    with pytest.raises(ValueError):
        time_factor(date(2026, 1, 1), EFF)
    with pytest.raises(ValueError):
        time_factor(date(2026, 1, 1), EFF, rate_pct_per_month=0.1, series=series)


def test_effective_contract_date():
    c = comp()
    assert effective_contract_date(c) == (date(2026, 9, 1), False)
    c.contract_date = None
    assert effective_contract_date(c) == (date(2026, 8, 22), True)
    assert effective_contract_date(c, 30) == (date(2026, 9, 1), True)


# ------------------------------------------------------------ concessions

def test_negative_concessions_raise():
    with pytest.raises(ValueError):
        cash_equivalent(300000, -5000)
    with pytest.raises(ValueError):
        build_row(comp(conc=-5000), subject(), "as_is", EFF, table())


def test_cash_equivalent_unknown_and_reaction():
    assert cash_equivalent(300000, None) == 300000
    assert cash_equivalent(300000, 6000, 0.5) == 297000
    row = build_row(comp(conc=6000), subject(), "as_is", EFF,
                    table(Rate(line="concessions", value=0.5, unit="ratio")))
    assert amt(row, "concessions") == -3000
    row = build_row(comp(conc=None), subject(), "as_is", EFF, table())
    assert not any(g.line == "concessions" for g in row.lines)
    assert row.cash_equivalent == 300000


def test_sequential_transactional_lines():
    # KB 7.3 mini-example mechanics: time applies to the cash-equivalent price.
    c = comp(conc=6000, conditions_of_sale_pct=2.0, expenditures_after_usd=1000)
    row = build_row(c, subject(), "as_is", EFF, table(time=1.0), months_override=2)
    assert amt(row, "conditions_of_sale") == pytest.approx(294000 * 0.02)
    running = 294000 + 5880 + 1000
    assert amt(row, "time") == round_half_up(running * 0.02, 100)
    assert [g.line for g in row.lines] == ["concessions", "conditions_of_sale",
                                           "expenditures_after", "time"]


# ------------------------------------------------------------ gross never netted

def test_gross_not_netted_with_offsetting_baths():
    # comp has +1 full, -1 half vs subject: lines -7000 and +3000.
    row = build_row(comp(baths_full=3, baths_half=0), subject(baths_full=2, baths_half=1),
                    "as_is", EFF, table())
    assert amt(row, "bath_full") == -7000
    assert amt(row, "bath_half") == 3000
    assert row.net == -4000
    assert row.gross == 10000
    assert row.lines_adjusted == 2


# ------------------------------------------------------------ missing rates / data

def test_missing_rate_reported_not_zero():
    rt = RateTable(rates=[Rate(line="time", value=0, unit="pct_per_month")])
    row = build_row(comp(gla_sf=1400, garage_stalls=1), subject(), "as_is", EFF, rt)
    assert "gla" in row.missing_rates
    assert "garage_stall" in row.missing_rates
    assert "bath_full" not in row.missing_rates      # no difference, no rate needed
    assert row.lines == []


def test_missing_time_rate_vs_flat_time():
    rt = table()
    rt.rates = [r for r in rt.rates if r.line != "time"]
    assert "time" in build_row(comp(), subject(), "as_is", EFF, rt).missing_rates
    flat = build_row(comp(), subject(), "as_is", EFF, table(time=0.0))
    assert "time" not in flat.missing_rates
    assert not any(g.line == "time" for g in flat.lines)


def test_time_series_used():
    series = {"2026-09": 100.0, "2026-12": 102.0}
    row = build_row(comp(), subject(), "as_is", EFF, table(), time_series=series)
    assert amt(row, "time") == 6000
    with pytest.raises(ValueError):
        build_row(comp(), subject(), "as_is", EFF, table(), time_series={"2026-12": 1.0})


def test_unknown_data_recorded():
    row = build_row(comp(gla_sf=None), subject(), "as_is", EFF, table())
    assert "data:gla" in row.missing_rates
    row = build_row(comp(cond=None), subject(), "as_is", EFF, table())
    assert "condition" in row.missing_rates


def test_no_source_id_rejected_r18():
    c = comp()
    c.source_ids = {"mls": "", "retr_doc": None}
    with pytest.raises(ValueError, match="R18"):
        build_row(c, subject(), "as_is", EFF, table())


def test_wrong_unit_raises():
    rt = table()
    rt.rates = [r for r in rt.rates if r.line != "gla"] + [Rate(line="gla", value=5, unit="pct")]
    with pytest.raises(ValueError):
        build_row(comp(gla_sf=1400), subject(), "as_is", EFF, rt)


# ------------------------------------------------------------ condition ladder

def test_condition_ladder_multi_step_and_direction():
    steps = [Rate(line="cond:C5->C4", value=20000, unit="usd"),
             Rate(line="cond:C4->C3", value=10, unit="pct")]
    rt = table(*steps)
    worse = build_row(comp(cond="C5"), subject("C3"), "as_is", EFF, rt)
    assert amt(worse, "condition") == pytest.approx(20000 + 30000)   # 10% of 300000
    assert worse.lines[-1].rate_line == "cond:C5->C4+cond:C4->C3"
    better = build_row(comp(cond="C3"), subject("C4"), "as_is", EFF, rt)
    assert amt(better, "condition") == pytest.approx(-30000)         # CBS


def test_condition_missing_step_no_adjustment():
    rt = table(Rate(line="cond:C4->C3", value=10000, unit="usd"))
    row = build_row(comp(cond="C5"), subject("C3"), "as_is", EFF, rt)
    assert "cond:C5->C4" in row.missing_rates
    assert amt(row, "condition") == 0


def test_arv_uses_post_rehab_facts():
    s = subject("C5")
    s.post_rehab = ch(baths_full=3)
    s.target_condition = "C3"
    rt = table(Rate(line="cond:C4->C3", value=10000, unit="usd"))
    row = build_row(comp(cond="C4"), s, "arv", EFF, rt)
    assert amt(row, "condition") == 10000
    assert amt(row, "bath_full") == 7000


# ------------------------------------------------------------ QC

def _row(cid, adjusted, gross_pct, months=1.0):
    return GridRow(comp_id=cid, sale_price=100000, adjusted=adjusted, gross_pct=gross_pct,
                   gross=gross_pct * 100000, months=months)


def test_gross_flags():
    flags = gross_flags([_row("a", 1, 0.10), _row("b", 1, 0.30), _row("c", 1, 0.45)])
    assert flags == {"a": None, "b": ">25%: explain", "c": ">40%: support only"}


def test_bracketing():
    s = subject(gla_sf=1500)
    comps = [comp("a", gla_sf=1400, cond="C2"), comp("b", gla_sf=1600, cond="C3"),
             comp("c", gla_sf=1550, garage_stalls=2, cond="C3")]
    b = bracketing(comps, s, "as_is")
    assert b["gla"] == {"superior": True, "inferior": True, "bracketed": True,
                        "equal": False, "n_known": 3}
    assert b["condition"]["superior"] and not b["condition"]["inferior"]
    assert not b["condition"]["bracketed"]
    assert b["garage"]["bracketed"]              # every comp equals the subject


# ------------------------------------------------------------ weights / reconcile

def test_weights_factors():
    rows = [_row("a", 300000, 0.05), _row("b", 300000, 0.05),
            _row("c", 300000, 0.05), _row("d", 300000, 0.05)]
    cs = [comp("a"), comp("b", conc=None), comp("c"), comp("d", same_subdivision=True)]
    cs[2].contract_date = None
    w, why = weights(rows, cs)
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["b"] / w["a"] == pytest.approx(0.5)
    assert w["c"] / w["a"] == pytest.approx(0.9)
    assert w["d"] / w["a"] == pytest.approx(1.25)
    assert "concessions unknown" in why["b"]
    # unresolved issue and unknown concessions together: x0.5 once
    cs[1].unresolved_issue = "condition uncertain"
    w2, _ = weights(rows, cs)
    assert w2["b"] / w2["a"] == pytest.approx(0.5)


def test_reconcile_point_clamped_and_range():
    rows = [_row("a", 300400, 0.02), _row("b", 300450, 0.02)]
    rec = reconcile(rows, [comp("a"), comp("b")], round_to=1000)
    assert rec.point == 300400          # 300000 rounded, clamped up to min adjusted
    assert rec.range_low == 300400 and rec.range_high == 300450
    rows = [_row("a", 300000, 0.0), _row("b", 310000, 0.0), _row("c", 200000, 0.0)]
    rec = reconcile(rows, [comp(x) for x in "abc"],
                    weights_override={"a": 0.5, "b": 0.4, "c": 0.1})
    assert rec.point == 294000
    assert (rec.range_low, rec.range_high) == (247000, 310000)   # holds the point, splits the gap to c
    assert rec.weight_reasons["a"] == "manual override"


def test_base_grade():
    rows = [_row("a", 300000, 0.05, 3), _row("b", 305000, 0.05, 4), _row("c", 302000, 0.20, 5)]
    cs = [comp(x) for x in "abc"]
    rec = Reconciliation(point=302000, range_low=300000, range_high=305000)
    assert base_grade(rows, cs, rec, EFF)[0] == "A"
    rows[2].months = 9
    assert base_grade(rows, cs, rec, EFF)[0] == "B"
    rec2 = Reconciliation(point=300000, range_low=260000, range_high=310000)
    assert base_grade(rows, cs, rec2, EFF)[0] == "C"
    rec3 = Reconciliation(point=300000, range_low=200000, range_high=310000)
    assert base_grade(rows, cs, rec3, EFF)[0] == "D"
    assert base_grade(rows[:2], cs, rec, EFF)[0] == "D"


# ------------------------------------------------------------ caps R19-R23

def caps_table(**overrides):
    rates = [Rate(line="gla", value=1, unit="usd_per_sf", level="local"),
             Rate(line="bath_full", value=1, unit="usd", level="local"),
             Rate(line="garage_stall", value=1, unit="usd", level="local")]
    for line, kw in overrides.items():
        for r in rates:
            if r.line == line:
                for k, v in kw.items():
                    setattr(r, k, v)
    return RateTable(rates=rates)


def good_comps():
    return [comp(x) for x in "abc"]


def test_cap_r19_arv_without_scope():
    g, why = apply_caps("A", caps_table(), good_comps(), "arv", has_scope=False)
    assert g == "D" and any("R19" in r for r in why)
    assert apply_caps("A", caps_table(), good_comps(), "as_is", has_scope=False)[0] == "A"


def test_cap_r20_fallback():
    one = caps_table(gla={"is_fallback": True})
    assert apply_caps("A", one, good_comps(), "as_is")[0] == "B"
    # unused fallback does not cap
    assert apply_caps("A", one, good_comps(), "as_is", used_lines={"bath_full"})[0] == "A"
    two = caps_table(gla={"is_fallback": True}, bath_full={"is_fallback": True})
    g, why = apply_caps("A", two, good_comps(), "as_is")
    assert any("R20" in r for r in why)
    assert g == "C"                      # R20: two or more fallback lines -> C


def test_cap_r22_levels():
    assert apply_caps("A", caps_table(gla={"level": "county"}), good_comps(), "as_is")[0] == "B"
    assert apply_caps("A", caps_table(gla={"level": "region"}), good_comps(), "as_is")[0] == "C"
    assert apply_caps("A", caps_table(gla={"level": "state"}), good_comps(), "as_is")[0] == "C"
    g, why = apply_caps("A", caps_table(gla={"level": "state"}, bath_full={"level": "none"}),
                        good_comps(), "as_is")
    assert g == "D" and any("R22" in r for r in why)


def test_cap_r21_interior_not_seen():
    g, why = apply_caps("A", caps_table(), good_comps(), "as_is", subject_interior_seen=False)
    assert g == "C" and any("R21" in r for r in why)


def test_cap_r23_weak_condition_evidence():
    cs = good_comps()
    cs[1].condition_confidence = "inferred_weak"
    g, why = apply_caps("A", caps_table(), cs, "arv")
    assert g == "C" and any("R23" in r for r in why)
    assert apply_caps("A", caps_table(), cs, "as_is")[0] == "A"


def test_cap_thin_market_and_never_raises():
    assert apply_caps("A", caps_table(), good_comps(), "as_is", market_thin_or_fast=True)[0] == "B"
    g, why = apply_caps("D", caps_table(gla={"level": "county"}), good_comps(), "as_is")
    assert g == "D" and "no change" in why[0]


def test_used_rate_lines():
    rt = table(Rate(line="cond:C5->C4", value=1, unit="usd"),
               Rate(line="cond:C4->C3", value=1, unit="usd"))
    row = build_row(comp(cond="C5", gla_sf=1400), subject("C3"), "as_is", EFF, rt)
    assert used_rate_lines([row]) == {"gla", "cond:C5->C4", "cond:C4->C3"}
