"""capture rebuild on a folder that has only capture.json (no deal.json yet)."""
import json
from datetime import date


def test_rebuild_without_a_deal_file_dates_the_deal_today(tmp_path, monkeypatch):
    from comping.assessor import gather as g
    cap = {"details": {}, "comparables": [{"body": {"subjectPropertyId": 7}}]}
    (tmp_path / "capture.json").write_text(json.dumps(cap))
    seen = {}
    monkeypatch.setattr(g, "gather", lambda *a, **k: {})
    monkeypatch.setattr(g, "coverage", lambda *a, **k: {"note": ""})

    def build_deal(cap, **kw):
        seen.update(kw)
        return {"effective_date": kw["effective_date"]}
    monkeypatch.setattr(g.mapper, "build_deal", build_deal)
    g.rebuild(tmp_path, premise="arv", purpose="arv_for_lender", extra={},
              data_dir=tmp_path, log=lambda m: None)
    assert seen["effective_date"] == date.today().isoformat()
    assert json.loads((tmp_path / "deal.json").read_text())["effective_date"] == date.today().isoformat()


def test_rebuild_keeps_the_subject_when_twin_searches_are_merged(tmp_path, monkeypatch):
    from comping.assessor import gather as g
    (tmp_path / "capture.json").write_text(json.dumps(
        {"details": {}, "comparables": [{"body": {"subjectPropertyId": 7}}]}))
    (tmp_path / "capture_twins.json").write_text(json.dumps(
        {"details": {}, "comparables": [{"body": {"subjectPropertyId": 8}},
                                        {"body": {"subjectPropertyId": 9}}]}))
    seen = {}
    monkeypatch.setattr(g, "gather", lambda *a, **k: {})
    monkeypatch.setattr(g, "coverage", lambda *a, **k: {"note": ""})

    def build_deal(cap, **kw):
        seen.update(kw, n=len(cap["comparables"]))
        return {}
    monkeypatch.setattr(g.mapper, "build_deal", build_deal)
    g.rebuild(tmp_path, premise="arv", purpose="arv_for_lender", extra={},
              data_dir=tmp_path, log=lambda m: None)
    assert seen["subject_property_id"] == "7" and seen["n"] == 3
