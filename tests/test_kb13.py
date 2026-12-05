"""KB Section 13 worked example, reproduced exactly.

Every number here is ILLUSTRATIVE (KB 13) and lives only in this test fixture.
"""
from datetime import date

import pytest

from comping.compute import (build_row, mao, reconcile, sensitivity,
                             tightening_test)
from comping.models import (Characteristics, Comp, MaoInputs, Rate, RateTable,
                            Subject)

EFFECTIVE = date(2026, 12, 1)
MONTHS = {"C1": 2, "C2": 5, "C3": 1, "C4": 3}


def kb13_rates() -> RateTable:
    return RateTable(
        rates=[
            Rate(line="time", value=0.25, unit="pct_per_month", source="manual"),
            Rate(line="concessions", value=1.0, unit="ratio", source="manual"),
            Rate(line="cond:C4->C3", value=25000, unit="usd", source="manual"),
            Rate(line="gla", value=60, unit="usd_per_sf", source="manual"),
            Rate(line="bath_full", value=8000, unit="usd", source="manual"),
            Rate(line="bath_half", value=4000, unit="usd", source="manual"),
            Rate(line="bsmt_finish", value=20, unit="usd_per_sf", source="manual"),
            Rate(line="garage_stall", value=9000, unit="usd", source="manual"),
        ],
        gla_threshold_sf=25,
        time_round_to=100,
    )


def kb13_subject() -> Subject:
    as_is = Characteristics(gla_sf=1250, beds=3, baths_full=1, baths_half=1,
                            bsmt_total_sf=1250, bsmt_finished_sf=500, garage_stalls=2,
                            year_built=1962, style="ranch", quality="Q4")
    post = Characteristics(**as_is.to_dict())
    return Subject(address="Illustrative subject", characteristics=as_is,
                   condition="C5", condition_confidence="photos",
                   post_rehab=post, target_condition="C3", finish_tier="retail_flip",
                   rehab_scope={"items": ["kitchen", "baths", "flooring", "paint",
                                          "lighting", "roof", "furnace"],
                                "budget_usd": 48000})


def _comp(cid, price, conc, cond, gla, full, half, bsmt_fin, garage, **kw) -> Comp:
    return Comp(comp_id=cid, source_ids={"retr_doc": f"TEST-{cid}"}, sale_price=price,
                closing_date=date(2026, 11, 1), concessions_usd=conc, condition=cond,
                condition_confidence="photos",
                characteristics=Characteristics(gla_sf=gla, beds=3, baths_full=full,
                                                baths_half=half, bsmt_total_sf=gla,
                                                bsmt_finished_sf=bsmt_fin,
                                                garage_stalls=garage),
                **kw)


def kb13_comps() -> list[Comp]:
    return [
        _comp("C1", 335000, 0, "C3", 1300, 1, 1, 400, 2),
        _comp("C2", 318000, 6000, "C3", 1180, 1, 0, 0, 2),
        _comp("C3", 352000, 0, "C3", 1400, 2, 0, 600, 3,
              crosses_boundary=True, location_adj_usd=-10000,
              location_adj_basis="superior school zone across arterial"),
        _comp("C4", 289000, 0, "C4", 1240, 1, 1, 0, 1, sale_type="reo"),
    ]


@pytest.fixture
def grid():
    rates, subject = kb13_rates(), kb13_subject()
    return [build_row(c, subject, "arv", EFFECTIVE, rates, months_override=MONTHS[c.comp_id])
            for c in kb13_comps()]


def amount(row, line):
    return sum(gl.amount for gl in row.lines if gl.line == line)


def test_cash_equivalent(grid):
    assert [r.cash_equivalent for r in grid] == [335000, 312000, 352000, 289000]
    assert amount(grid[1], "concessions") == -6000


def test_time_lines(grid):
    assert [amount(r, "time") for r in grid] == [1700, 3900, 900, 2200]
    assert [r.time_adjusted for r in grid] == [336700, 315900, 352900, 291200]


def test_property_lines(grid):
    c1, c2, c3, c4 = grid
    assert (amount(c1, "gla"), amount(c1, "bsmt_finish")) == (-3000, 2000)
    assert (amount(c2, "gla"), amount(c2, "bath_half"), amount(c2, "bsmt_finish")) == (4200, 4000, 10000)
    assert [amount(c3, k) for k in ("location", "gla", "bath_full", "bath_half",
                                     "bsmt_finish", "garage_stall")] == \
        [-10000, -9000, -8000, 4000, -2000, -9000]
    assert [amount(c4, k) for k in ("condition", "gla", "bsmt_finish", "garage_stall")] == \
        [25000, 0, 10000, 9000]
    assert not any(gl.line == "gla" for gl in c4.lines)   # 10 sf, below threshold


def test_adjusted_net_gross(grid):
    assert [r.adjusted for r in grid] == [335700, 334100, 318900, 335200]
    assert [r.net for r in grid] == [700, 16100, -33100, 46200]
    assert [r.gross for r in grid] == [6700, 28100, 42900, 46200]
    assert [r.lines_adjusted for r in grid] == [3, 5, 7, 4]
    assert [round(r.net_pct * 100, 1) for r in grid] == [0.2, 5.1, -9.4, 16.0]
    assert [round(r.gross_pct * 100, 1) for r in grid] == [2.0, 8.8, 12.2, 16.0]
    assert all(r.missing_rates == [] for r in grid)


def test_line_order_transactional_first(grid):
    names = [gl.line for gl in grid[1].lines]
    assert names[:2] == ["concessions", "time"]


def test_reconciliation(grid):
    rec = reconcile(grid, kb13_comps(),
                    weights_override={"C1": 0.4, "C2": 0.3, "C3": 0.1, "C4": 0.2})
    assert rec.weighted_value == pytest.approx(333440, abs=1e-6)
    assert rec.point == 333000
    # range over comps with weight >= 0.15 (C1, C2, C4), inside the adjusted min/max
    # low end splits the gap toward lightly weighted C3 (KB 13.6 states 325,000-336,000)
    assert (rec.range_low, rec.range_high) == (325950, 335700)


def test_sensitivity_gla():
    out = sensitivity(kb13_comps(), kb13_subject(), "arv", EFFECTIVE, kb13_rates(),
                      "gla", [40, 60, 80], exclude=["C3"], months_override=MONTHS)
    got = [[o["adjusted"][c] for c in ("C1", "C2", "C3", "C4")] for o in out]
    assert got == [[336700, 332700, 321900, 335200],
                   [335700, 334100, 318900, 335200],
                   [334700, 335500, 315900, 335200]]
    assert [o["range_all"] for o in out] == [14800, 16800, 19600]
    assert [o["range_excl"] for o in out] == [4000, 1600, 800]


def test_tightening(grid):
    t = tightening_test([r.sale_price for r in grid], [r.adjusted for r in grid])
    assert t["unadj_range"] == 63000
    assert t["adj_range"] == 16800
    assert t["tightened"] is True
    assert t["adj_std"] < t["unadj_std"]


def test_mao():
    inp = MaoInputs(rehab_usd=48000, selling_cost_pct=0.07, contingency_pct_of_rehab=0.10,
                    holding_months=5, holding_per_month=2200, buy_closing_usd=2800,
                    target_profit_pct_of_arv=0.15, assignment_fee_usd=10000)
    m = mao(333000, inp)
    assert m["seventy_pct_screen"] == 185100
    assert m["selling"] == 23300
    assert m["contingency"] == 4800
    assert m["holding"] == 11000
    assert m["target_profit"] == 49950
    assert m["flip"] == 193150
    assert m["wholesale"] == 183150
