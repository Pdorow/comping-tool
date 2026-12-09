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


def test_bath_check_uses_grouped_value_on_weak_support_and_halves_the_half_bath():
    t = RateTable(rates=[
        Rate(line="bath_full", value=93742.0, basis="log-price model: +24.67% per full bath; "
             "grouped-data check +10.32% ($39,209): grouped data differs by a factor of 2.4 "
             "(> 2) [weak support]"),
        Rate(line="bath_half", value=83634.0, basis="log-price model: no check"),
        Rate(line="gla", value=150.0, unit="usd_per_sf")])
    with dials.whatif("bath_check"):
        assert t.get("bath_full").value == 39209.0
        assert t.get("bath_half").value == pytest.approx(39209.0 / 2)
        assert t.get("gla").value == 150.0
    assert t.get("bath_full").value == 93742.0        # restored after the what-if
    ok = RateTable(rates=[Rate(line="bath_full", value=12000.0, basis="grouped-data check "
                               "+3% ($11,000): within a factor of 2")])
    with dials.whatif("bath_check"):
        assert ok.get("bath_full").value == 12000.0   # supported rate kept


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
