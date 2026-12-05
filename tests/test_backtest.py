"""Back-test harness on synthetic hold-out deals (tests/_synth.py)."""
from datetime import date

import pytest

from _synth import BT_EFF, holdout_deal
from comping.backtest.harness import backtest, prepare_holdout
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def test_prepare_holdout_leakage_rules():
    deal = holdout_deal(1)
    d, log = prepare_holdout(deal)
    assert "actual_price" not in d and "actual_contract_date" not in d
    assert d["effective_date"] == BT_EFF.isoformat() and d["premise"] == "as_is"
    ids = {c["comp_id"] for c in d["candidates"]}
    assert {"c40", "c41"}.isdisjoint(ids) and set(log["dropped_after"]) == {"c40", "c41"}
    assert "c42" not in ids and log["dropped_own_sale"] == ["c42"]
    for c in d["candidates"]:
        assert date.fromisoformat(c["contract_date"]) < BT_EFF
        assert date.fromisoformat(c["closing_date"]) < BT_EFF
    assert all(date.fromisoformat(s["date"]) < BT_EFF for s in d["area_sales"])
    assert log["area_sales_dropped"] >= 5
    # the input deal is not modified
    assert len(deal["candidates"]) == 11


def test_backtest_never_uses_later_sales_and_reports_sensible_error(store):
    deals = [holdout_deal(s) for s in range(6)]
    res = backtest(deals, store)
    assert res["n"] == 6
    assert res["n_valued"] + res["n_needs_human"] == 6
    assert res["n_valued"] >= 5
    assert res["median_abs_error"] < 0.05
    assert res["within_10"] >= 0.8
    assert 0.0 <= res["inside_range"] <= 1.0
    for r in res["results"]:
        assert {"c40", "c41", "c42"}.isdisjoint(r["comps_used"])
        cands = {c["comp_id"] for c in store.get_candidates(r["run_id"])}
        assert {"c40", "c41", "c42"}.isdisjoint(cands)
        run = store.get_run(r["run_id"])
        assert run["effective_date"] == BT_EFF.isoformat()
        assert run["premise"] == "as_is"
    assert set(res["by_grade"]) <= {"A", "B", "C", "D"}
    assert sum(v["n"] for v in res["by_grade"].values()) == res["n_valued"]
    assert set(res["by_condition_confidence"]) == {"photos"}
    rows = store.backtests()
    assert len(rows) == res["n_valued"]
    assert all(r["actual_price"] > 0 and r["error_pct"] is not None for r in rows)


def test_backtest_counts_stopped_runs_separately(store):
    good = holdout_deal(2)
    thin = holdout_deal(3)
    thin["candidates"] = thin["candidates"][:2]
    res = backtest([good, thin, {"subject": {}}], store)
    assert res["n"] == 3
    assert res["n_valued"] == 1
    assert res["n_needs_human"] == 2
    reasons = " ".join(" ".join(s["reasons"]) for s in res["stopped"])
    assert "R1" in reasons and "actual_contract_date" in reasons
