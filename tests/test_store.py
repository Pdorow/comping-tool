from datetime import date

import pytest

from comping.models import Characteristics, Comp
from comping.store import Store


def _comp(**kw):
    d = dict(comp_id="p1-2025-01-02", source_ids={"propstream_id": "123"},
             address="1 Main St", sale_price=300000.0,
             closing_date=date(2025, 1, 2), contract_date=date(2024, 11, 20),
             concessions_usd=None,
             characteristics=Characteristics(gla_sf=1500, beds=3))
    d.update(kw)
    return Comp(**d)


def test_comp_round_trip(tmp_path):
    s = Store(tmp_path)
    c = _comp()
    s.save_comp(c)
    got = s.get_comp(c.comp_id)
    assert got == c
    assert got.concessions_usd is None
    assert s.get_comp("nope") is None


@pytest.mark.parametrize("ids", [{}, {"propstream_id": ""}, {"a": "  "}, {"a": None}])
def test_comp_without_source_id_refused(tmp_path, ids):
    s = Store(tmp_path)
    with pytest.raises(ValueError):
        s.save_comp(_comp(source_ids=ids))
    assert s.get_comp("p1-2025-01-02") is None


def test_run_save_get_list(tmp_path):
    s = Store(tmp_path)
    s.save_run({"run_id": "r1", "subject_address": "9 Elm", "purpose": "offer",
                "premise": "arv", "effective_date": "2025-06-01",
                "subject": {"address": "9 Elm"}, "grid": [{"x": 1}],
                "escalation_reasons": ["R19"], "status": "needs_human"})
    r = s.get_run("r1")
    assert r["subject"] == {"address": "9 Elm"}
    assert r["grid"] == [{"x": 1}]
    assert r["escalation_reasons"] == ["R19"]
    assert r["market_memo"] is None
    s.save_run({"run_id": "r1", "status": "complete"})  # update in place
    assert s.get_run("r1")["status"] == "complete"
    assert [x["run_id"] for x in s.list_runs()] == ["r1"]
    assert s.get_run("zz") is None


def test_candidates(tmp_path):
    s = Store(tmp_path)
    s.set_candidates("r1", [
        {"comp_id": "a", "status": "used", "weight": 0.6, "rank_score": 4.0},
        {"comp_id": "b", "status": "rejected", "reject_reason": "R2 quit claim"}])
    c = s.get_candidates("r1")
    assert [x["comp_id"] for x in c] == ["a", "b"]
    assert c[1]["reject_reason"] == "R2 quit claim"
    assert c[0]["weight"] == 0.6 and c[1]["weight"] is None
    s.set_candidates("r1", [{"comp_id": "c", "status": "used"}])
    assert [x["comp_id"] for x in s.get_candidates("r1")] == ["c"]


def test_ratings(tmp_path):
    s = Store(tmp_path)
    rating = {"condition_rating": "C3", "prompt_version": "v1", "model": "m"}
    s.save_rating("a", "L1", rating)
    g = s.get_rating("a", "L1")
    assert g["rating"] == rating
    assert g["prompt_version"] == "v1" and g["rating_status"] == "auto"
    s.save_rating("a", "L1", {"condition_rating": "C4"},
                  rating_status="human_changed", reviewer_reason="dated kitchen")
    g = s.get_rating("a", "L1")
    assert g["rating"]["condition_rating"] == "C4"
    assert g["rating_status"] == "human_changed"
    assert g["reviewer_reason"] == "dated kitchen"
    assert s.get_rating("a", "L2") is None


def test_backtests(tmp_path):
    s = Store(tmp_path)
    s.save_backtest("r1", "a", 300000, 310000, 295000, 320000, 0.0333, "B", "photos")
    s.save_backtest("r2", None, 250000, None)
    b = s.backtests()
    assert len(b) == 2 and b[0]["grade"] == "B"
    assert b[1]["predicted_point"] is None


def test_import_photo(tmp_path):
    s = Store(tmp_path / "data")
    src = tmp_path / "x.jpg"
    src.write_bytes(b"abc")
    p1 = s.import_photo("c1", str(src))
    p2 = s.import_photo("c1", str(src))
    assert p1.endswith("c1/1.jpg") and p2.endswith("c1/2.jpg")
    assert open(p1, "rb").read() == b"abc"
    assert str(tmp_path / "data" / "photos") in p1
    with pytest.raises(FileNotFoundError):
        s.import_photo("c1", str(tmp_path / "missing.jpg"))


def test_env_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPING_DATA_DIR", str(tmp_path / "envdata"))
    s = Store()
    assert (tmp_path / "envdata" / "comping.db").exists()
    s.close()
