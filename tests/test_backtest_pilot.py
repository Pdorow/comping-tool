"""Back-test pilot: leakage rules of the hidden-answer run and the fixed pick rule."""
import copy
import json
from datetime import date, datetime, timezone

import pytest

from _synth import BT_EFF, holdout_deal
from comping.backtest import pilot as bp
from comping.backtest.harness import effective_of, prepare_holdout, scrub_prices
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def test_effective_date_is_closing_minus_30_days():
    assert effective_of({"actual_closing_date": "2026-07-31"}) == date(2026, 7, 1)
    # a contract date, when known, wins
    assert effective_of({"actual_closing_date": "2026-07-31",
                         "actual_contract_date": "2026-06-20"}) == date(2026, 6, 20)


def test_hidden_answer_drops_estimate_actives_prices_and_later_sales():
    deal = holdout_deal(1)
    deal.pop("actual_contract_date")
    deal["actual_closing_date"] = "2026-04-01"
    eff = date(2026, 3, 2)
    deal["subject_estimate"] = {"value": 999999, "source": "PropStream estimated value"}
    deal["actives"] = [{"list_price": 1, "dom": 40}]
    deal["subject"]["remarks"] = "Charming ranch. Listed at $349,900! Sold for 351,000. Big yard."
    deal["reserve_candidates"] = [dict(deal["candidates"][0], comp_id="r1",
                                       closing_date="2026-03-20", contract_date="2026-02-20")]
    deal["attachment_sales"] = [{"date": "2026-03-05", "price": 1}, {"date": "2026-01-05", "price": 2}]
    deal["candidates_rejected"] = [{"comp_id": "x"}]
    d, log = prepare_holdout(deal, best_effort=True)
    for k in ("actual_price", "actual_closing_date", "subject_estimate", "actives",
              "candidates_rejected"):
        assert k not in d
    assert d["effective_date"] == eff.isoformat() and d["best_effort"] is True
    rem = d["subject"]["remarks"]
    assert "349" not in rem and "351" not in rem and "Big yard" in rem
    assert d["reserve_candidates"] == []          # closed after the effective date
    assert [s["price"] for s in d["attachment_sales"]] == [2]
    for c in d["candidates"]:
        assert date.fromisoformat(c["closing_date"]) < eff
        assert c["address"] != deal["subject"]["address"]
    assert all(date.fromisoformat(s["date"]) < eff for s in d["area_sales"])
    assert "c42" in log["dropped_own_sale"]


def test_own_sale_matched_by_street_even_with_city_suffix():
    deal = holdout_deal(2)
    own = next(c for c in deal["candidates"] if c["comp_id"] == "c42")
    own["source_ids"] = {}
    own["address"] = "2 Holdout Ave, Somewhere, WI 53000"
    deal["subject"]["parcel_id"] = None
    d, log = prepare_holdout(deal)
    assert "c42" in log["dropped_own_sale"]


def test_scrub_prices_keeps_plain_words():
    assert scrub_prices("3 bed ranch on a quiet street") == "3 bed ranch on a quiet street"
    assert "$" not in scrub_prices("Priced to sell at $299k")


def _row(pid, street, city, sold, price, **kw):
    ms = int(datetime(sold.year, sold.month, sold.day, 12, tzinfo=timezone.utc).timestamp() * 1000)
    r = {"id": pid, "propertyId": pid, "type": "M", "lastSaleDate": ms, "saleDate": ms,
         "lastSaleAmount": price, "saleAmount": price, "squareFeet": 1500, "status": "SOLD",
         "landUse": "Residential (General) (Single)", "residentialUnits": 1,
         "streetAddress": street, "address": {"streetAddress": street, "cityName": city}}
    r.update(kw)
    return r


def test_pick_rule_newest_first_nth_and_filters():
    area = {"name": "T", "towns": ["elkhorn"], "price": (200000, 500000)}
    lo, hi = date(2026, 4, 9), date(2026, 10, 9)
    rows = [_row(i, f"{100 + i} Oak St", "Elkhorn", date(2026, 9, 1 + i), 300000) for i in range(8)]
    rows += [_row(50, "1 Far Rd", "Delavan", date(2026, 9, 28), 300000),          # other town
             _row(51, "437 Patricia St", "Elkhorn", date(2026, 9, 29), 300000),   # tuning house
             _row(52, "2 Big Rd", "Elkhorn", date(2026, 9, 27), 900000),          # price band
             _row(53, "3 Old Rd", "Elkhorn", date(2026, 1, 2), 300000),           # outside window
             _row(54, "4 Bank Rd", "Elkhorn", date(2026, 9, 26), 300000, distressed=True),
             _row(55, "5 Two Rd", "Elkhorn", date(2026, 9, 25), 300000, multiParcel=True)]
    chosen, listed = bp.pick(rows, area, 3, lo, hi)
    assert [x["address"].split(",")[0] for x in listed][:3] == ["107 Oak St", "106 Oak St", "105 Oak St"]
    assert len(listed) == 8
    assert chosen["address"] == "105 Oak St, Elkhorn, WI"
    assert chosen["effective_date"] == "2026-08-07"     # sold 2026-09-06 minus 30 days
    # fewer than N qualify: the last one
    chosen, _ = bp.pick(rows[:2], area, 7, lo, hi)
    assert chosen["address"].startswith("100 Oak St")


def test_window_is_2_to_8_months_back():
    lo, hi = bp.window({"months_min": 2, "months_max": 8}, date(2026, 12, 9))
    assert date(2026, 4, 8) <= lo <= date(2026, 4, 11)
    assert date(2026, 10, 8) <= hi <= date(2026, 10, 11)


def test_run_house_hides_answer_and_rates_subject_once(tmp_path, store):
    deal = holdout_deal(3)
    price = deal.pop("actual_price")
    deal.pop("actual_contract_date")
    deal["subject"]["condition"] = None
    deal["subject"]["condition_confidence"] = "none"
    deal["subject_estimate"] = {"value": price * 2}
    f = tmp_path / "h"
    (f / "photos" / "subject").mkdir(parents=True)
    for n in (1, 2, 3):
        (f / "photos" / "subject" / f"{n}.jpg").write_bytes(b"\xff\xd8\xff")
    (f / "deal.json").write_text(json.dumps(deal))
    (f / "answer.json").write_text(json.dumps({"price": price, "sold": (BT_EFF.replace(day=1)
                                               if BT_EFF.day > 28 else BT_EFF).isoformat(),
                                               "property_id": "x"}))
    calls = []

    def rater(paths, remarks):
        calls.append(paths)
        return {"condition_rating": "C3", "condition_confidence": "photos", "finish_tier": None,
                "coverage": {"kitchen": True, "baths_shown": 1, "living": True,
                             "basement": False, "exterior": True}}
    res = bp.run_house(f, store, rater=rater)
    assert res["subject_condition"]["condition"] == "C3"
    assert len(calls) == 1
    assert res["point"] and res["miss_pct"] is not None
    assert all(c["sale_price"] != price or c["address"] != deal["subject"]["address"]
               for c in res["comps"])
    bp.run_house(f, store, rater=rater)        # saved rating reused, not paid twice
    assert len(calls) == 1
    assert json.loads((f / "result.json").read_text())["effective_date"] < res["sold"]


def test_security_stop_is_a_capture_error_and_check_raises_it():
    from comping.propstream import runner

    class FakeLoc:
        def inner_text(self, timeout=None):
            return "Sign in to PropStream Email Password Forgot password"

    class FakePage:
        url = "https://login.propstream.com/"
        frames = []

        def locator(self, sel):
            return FakeLoc()

        def on(self, *a):
            pass

    assert issubclass(runner.SecurityStop, runner.CaptureError)
    r = runner.Runner(FakePage(), None)
    with pytest.raises(runner.SecurityStop):
        r.check("test")
    with pytest.raises(runner.CaptureError) as e:
        r.fail("a selector was not found")
    assert not isinstance(e.value, runner.SecurityStop)


def test_plan_exclude_list_blocks_used_houses():
    area = {"name": "T", "towns": ["elkhorn"], "price": (200000, 500000),
            "exclude": ["105 oak st"]}
    rows = [_row(i, f"{100 + i} Oak St", "Elkhorn", date(2026, 9, 1 + i), 300000) for i in range(8)]
    chosen, listed = bp.pick(rows, area, 3, date(2026, 4, 9), date(2026, 10, 9))
    assert "105 Oak St, Elkhorn" not in [x["address"] for x in listed]
    assert chosen["address"].startswith("104 Oak St")
