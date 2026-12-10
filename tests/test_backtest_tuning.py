"""Back-test tuning tools: one-fact override, dial what-ifs, listed-sale check."""
import json

import pytest

from _synth import BT_EFF, holdout_deal
from comping.backtest import dials, pilot as bp
from comping.backtest.scorecard import listed_sale
from comping.models import Rate, RateTable
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _house(tmp_path, n=3):
    deal = holdout_deal(n)
    price = deal.pop("actual_price")
    deal.pop("actual_contract_date")
    f = tmp_path / "h"
    f.mkdir()
    (f / "deal.json").write_text(json.dumps(deal))
    sold = (BT_EFF.replace(day=1) if BT_EFF.day > 28 else BT_EFF).isoformat()
    (f / "answer.json").write_text(json.dumps({"price": price, "sold": sold,
                                               "property_id": "x"}))
    return f


def test_override_changes_one_fact_and_never_writes(tmp_path, store):
    f = _house(tmp_path)
    base = bp.run_house(f, store, rate=False)
    saved = (f / "result.json").read_text()
    r = bp.run_house(f, store, rate=False, override={"condition": "C2"})
    assert r["subject_condition"]["condition"] == "C2"
    assert (f / "result.json").read_text() == saved      # the saved result is untouched
    r2 = bp.run_house(f, store, rate=False, override={"gla_sf": 9000})
    assert r2["subject_facts"]["gla_sf"] == 9000
    assert base["subject_facts"]["gla_sf"] != 9000


def test_bath_guard_uses_check_value_caps_share_and_halves_the_half_bath():
    from comping.pipeline.rates_gate import _guard_baths
    rates = [Rate(line="bath_full", value=93742.0, source="derived", basis="fit"),
             Rate(line="bath_half", value=83634.0, source="derived", basis="fit"),
             Rate(line="gla", value=150.0, unit="usd_per_sf", source="derived")]
    fl = {"bath_full": {"weak_support": True, "check": {"value_usd": 39209.0}},
          "bath_half": {"weak_support": False, "check": {"value_usd": 1.0}}}
    info = {"lines": {}}
    _guard_baths(rates, fl, {"price_level": 380000.0}, info)
    v = {r.line: r.value for r in rates}
    assert v["bath_full"] == 30400.0                  # check value 39,209, then 8% of 380k
    assert v["bath_half"] == 15200.0                  # half a full bath
    assert v["gla"] == 150.0
    assert "grouped-data check" in info["lines"]["bath_full"]["guard"] or \
        "capped" in info["lines"]["bath_full"]["guard"]
    ok = [Rate(line="bath_full", value=12000.0, source="derived", basis="fit"),
          Rate(line="bath_half", value=5000.0, source="derived", basis="fit")]
    _guard_baths(ok, {"bath_full": {"weak_support": False}}, {"price_level": 300000.0},
                 {"lines": {}})
    assert [r.value for r in ok] == [12000.0, 5000.0]   # plausible rates untouched


def test_cap_shares_moves_the_excess_to_the_others():
    from comping.compute.reconcile import cap_shares
    w = cap_shares({"a": 0.8, "b": 0.1, "c": 0.1}, 0.5)
    assert w["a"] == pytest.approx(0.5) and w["b"] == pytest.approx(0.25)
    assert sum(w.values()) == pytest.approx(1.0)
    assert cap_shares({"a": 0.9, "b": 0.1}, 0.4) == {"a": 0.9, "b": 0.1}   # cannot cap 2 comps at 40%


def test_listing_status_tells_listed_from_deed_only():
    from datetime import date
    from comping.propstream.mapper import listing_status
    d = date(2026, 7, 30)
    assert listing_status({"type": "M+U"}, None, d)[0] is True
    assert listing_status({"type": "U", "daysOnMarket": 30,
                           "mlsListingDate": 1780000000000}, None, d)[0] is True
    listed, note = listing_status({"type": "U"}, {"mlsLastSaleDate": 1590753600000,
                                                 "mlsLastSaleAmount": 285000}, d, 234300)
    assert listed is False and "below its earlier listed sale" in note
    listed, note = listing_status({"type": "U"}, {}, d, 300000)
    assert listed is False and "below" not in note
    assert listing_status({}, None, d) == (None, None)


def test_deed_only_comp_is_down_weighted():
    import importlib
    rec = importlib.import_module("comping.compute.reconcile")
    from comping.models import Comp, GridRow
    comps = [Comp(comp_id=k, concessions_usd=0, contract_date_estimated=False,
                  listed=(False if k == "d" else True)) for k in ("a", "b", "d")]
    rows = [GridRow(comp_id=k, gross_pct=0.05) for k in ("a", "b", "d")]
    w, why = rec.weights(rows, comps)
    assert w["d"] < w["a"] and "deed-only" in why["d"]


def test_local_first_keeps_town_and_plat_when_three_exist():
    from comping.models import Comp, Subject
    from comping.pipeline import rank
    s = Subject(address="1 Main St, Elkhorn, WI 53121")
    near = [Comp(comp_id=f"n{i}", address=f"{i} A St, Elkhorn, WI", distance_mi=0.5) for i in range(3)]
    far = [Comp(comp_id="f", address="9 B St, Elkhorn, WI", distance_mi=1.6),
           Comp(comp_id="t", address="2 C St, Delavan, WI", distance_mi=0.4)]
    kept, rest, note = rank.local_first(near + far, s)
    assert {c.comp_id for c in kept} == {"n0", "n1", "n2"} and len(rest) == 2 and note
    kept, rest, note = rank.local_first(near[:2] + far, s)
    assert len(kept) == 4 and not rest            # too few local: widen, never no value


def test_dial_off_hides_lines_only_inside_the_block():
    t = RateTable(rates=[Rate(line="lot", value=0.05, unit="ratio"),
                         Rate(line="cond:C4->C3", value=8.0, unit="pct"),
                         Rate(line="time", value=0.1, unit="pct_per_month")])
    with dials.dial_off("condition"):
        assert t.get("cond:C4->C3") is None and t.get("lot") is not None
    with dials.dial_off("lot"):
        assert t.get("lot") is None and t.get("time") is not None
    assert t.get("cond:C4->C3") is not None


def test_listed_sale_tells_deed_only_transfers_apart(tmp_path):
    f = tmp_path / "s"
    f.mkdir()
    (f / "answer.json").write_text(json.dumps({"price": 1, "sold": "2026-07-30",
                                               "property_id": "9"}))

    def cap(mls_ms):
        (f / "capture.json").write_text(json.dumps({"details": {"9": {"mlsLastSaleDate": mls_ms}}}))
    cap(1785412800000)                  # 2026-07-30: the listed sale itself
    assert listed_sale(f) is True
    cap(1590753600000)                  # 2020 listing: the 2026 sale is deed only
    assert listed_sale(f) is False


def test_pick_rule_listed_only_and_fixer_pick():
    from datetime import date
    def row(pid, street, price, sqft, typ, ms):
        return {"id": pid, "propertyId": pid, "streetAddress": street, "cityName": "Elkhorn",
                "saleAmount": price, "lastSaleAmount": price, "saleDate": ms, "lastSaleDate": ms,
                "status": "SOLD", "type": typ, "livingSquareFeet": sqft, "squareFeet": sqft,
                "landUse": "Single Family Residential", "residentialUnits": 1}
    ms = 1785412800000                                # 2026-07-30
    rows = [row("1", "1 A St", 300000, 1500, "M", ms), row("2", "2 B St", 250000, 1600, "M", ms - 864e5),
            row("3", "3 C St", 210000, 1500, "U", ms - 2 * 864e5)]
    area = {"towns": ["elkhorn"], "price": [200000, 500000], "exclude": [], "listed_only": True}
    lo, hi = date(2026, 4, 1), date(2026, 10, 1)
    assert bp.why_not(rows[2], area, lo, hi).startswith("not a listed sale")
    chosen, ok = bp.pick(rows, area, 7, lo, hi)
    assert len(ok) == 2 and chosen["property_id"] == "2"           # last of 2 (7th or the last)
    chosen, _ = bp.pick(rows, dict(area, pick="fixer"), 7, lo, hi)
    assert chosen["property_id"] == "2"                             # lowest $/sf: 156 vs 200
    chosen, ok = bp.pick(rows, dict(area, listed_only=False), 7, lo, hi)
    assert len(ok) == 3


def test_pick_rule_rejects_unit_numbers():
    from datetime import date
    r = {"streetAddress": "129 S Curtis St #1121", "cityName": "Lake Geneva"}
    assert bp.why_not(r, {"towns": ["lake geneva"]}, date(2026, 1, 1),
                      date(2026, 12, 1)).startswith("unit number")


def test_strict_words_keeps_soft_phrases_from_overriding_praise():
    import comping.condition_fallback as cf
    praise = "Move in NOW! Gorgeous floors. Bring your ideas. Sold As-Is."
    strong = "Diamond in the rough, needs TLC. Newer roof."
    assert cf.listing_check("C4", "photos", praise)[0] == "C5"      # current rule
    with dials.whatif("strict_words"):
        assert cf.listing_check("C4", "photos", praise)[0] == "C4"
        assert cf.listing_check("C4", "photos", strong)[0] == "C5"
        assert cf.listing_check("C4", "photos", "Sold as-is. Bring your ideas.")[0] == "C5"
    assert cf.STRICT_WORDS is False


def test_market_answer_rejects_comp_only_listings_and_duplexes(tmp_path):
    from comping.backtest.scorecard import market_answer
    f = tmp_path / "m"
    f.mkdir()
    (f / "answer.json").write_text(json.dumps({"price": 1, "sold": "2026-09-17",
                                               "property_id": "9"}))

    def cap(text):
        (f / "capture.json").write_text(json.dumps({"details": {"9": {
            "mlsLastSaleDate": 1789700000000, "details": text}}}))
    cap("1- Party Listing - For comp purposes only.")
    assert market_answer(f)[0] is False
    cap("This duplex is a rare find with two spacious units.")
    assert "duplex" in market_answer(f)[1]
    cap("Charming ranch with a big yard.")
    assert market_answer(f) == (True, None)
