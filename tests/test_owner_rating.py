"""The owner rates a sale's condition from the interface: stored as a human
rating (owner knowledge, dated), used by the next run, never silently over a
photo rating, and the PROVISIONAL rule (only listing-text / assessor ratings
that can enter the value make a run provisional)."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from _synth import mult_deal
from comping.models import Comp
from comping.pipeline.review import (RatingConflict, clear_owner_rating, describe_rating,
                                     set_owner_rating)
from comping.pipeline.run import listing_key, run_deal
from comping.store import Store
from comping.web import server as web
from test_pipeline import _text_rated


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _comps(deal):
    return {c["comp_id"]: Comp.from_dict(c) for c in deal["candidates"]}


def _rate_all(store, deal, skip=()):
    for cid, comp in _comps(deal).items():
        if cid not in skip:
            set_owner_rating(store, comp, deal["condition_fallbacks"][cid]["condition"],
                             "saw it before it sold", today="2026-12-06")


def test_owner_rating_is_stored_as_dated_human_rating(store):
    deal = _text_rated(mult_deal())
    comp = _comps(deal)["c01"]
    d = set_owner_rating(store, comp, "C3", "  I was inside   in May ", today="2026-12-06")
    assert d == {"condition": "C3", "status": "human_confirmed", "kind": "owner",
                 "note": "I was inside in May", "rated_on": "2026-12-06"}
    raw = store.get_rating("c01", listing_key(comp))
    assert raw["rating_status"] == "human_confirmed"
    assert raw["reviewer_reason"] == "owner knowledge 2026-12-06: I was inside in May"
    assert raw["rating"]["source"] == "owner knowledge"
    assert raw["rating"]["condition_confidence"] == "inferred_strong"
    with pytest.raises(ValueError):
        set_owner_rating(store, comp, "C9")


def test_assessor_only_comps_become_usable_once_the_owner_rates_them(store):
    deal = _text_rated(mult_deal(), source="assessor_prior")
    assert run_deal(deal, store, rate=False)["arv"] is None       # support only
    _rate_all(store, deal)
    out = run_deal(deal, store, rate=False)
    assert out["arv"] is not None, out["escalation_reasons"]
    assert "provisional" not in out
    assert all(c["rating_status"] == "human_confirmed" for c in out["arv"]["comps"])
    assert not any("R23" in r or "PROVISIONAL" in r for r in out["arv"]["grade_reasons"])
    assert out["status"] != "needs_review" or not any("PROVISIONAL" in n for n in out["notes"])


def test_listing_text_comp_that_can_enter_the_value_keeps_the_run_provisional(store):
    deal = _text_rated(mult_deal())
    _rate_all(store, deal, skip=("c01",))
    out = run_deal(deal, store, rate=False)
    st = {c["comp_id"]: c for c in out["candidates"]}
    assert st["c01"]["status"] in ("used", "support_only")
    assert out.get("provisional"), "a listing-text rating still in play keeps it provisional"


def test_listing_text_comp_held_back_by_screening_does_not_make_it_provisional(store):
    deal = _text_rated(mult_deal())
    odd = deal["candidates"][0]
    odd["characteristics"]["gla_sf"] = odd["characteristics"]["gla_sf"] * 3   # outside +/-25%
    _rate_all(store, deal, skip=(odd["comp_id"],))
    out = run_deal(deal, store, rate=False)
    assert "provisional" not in out
    assert out["arv"] is not None


def test_photo_rating_is_never_overwritten_silently(store):
    deal = mult_deal()
    comp = _comps(deal)["c02"]
    key = listing_key(comp)
    store.save_rating("c02", key, {"condition_rating": "C3", "condition_confidence": "photos",
                                   "finish_tier": "standard", "rationale": ["photos"]},
                      model="m", rating_status="auto")
    with pytest.raises(RatingConflict) as e:
        set_owner_rating(store, comp, "C2")
    assert e.value.existing["condition"] == "C3" and e.value.existing["kind"] == "photos"
    same = set_owner_rating(store, comp, "C3", "agree")           # same condition: fine
    assert same["status"] == "human_confirmed"
    changed = set_owner_rating(store, comp, "C2", "remodeled after the photos", replace=True)
    assert changed["status"] == "human_changed" and changed["condition"] == "C2"
    assert clear_owner_rating(store, comp)                        # photo rating comes back
    back = describe_rating(store.get_rating("c02", key))
    assert back["kind"] == "photos" and back["condition"] == "C3"
    assert not clear_owner_rating(store, comp)                    # never removes a photo rating


# ------------------------------------------------------------------ endpoint

class FakeProc:
    def __init__(self, out=""):
        import io
        self.stdout, self.stderr = io.StringIO(out), io.StringIO("")

    def wait(self):
        return 0

    def terminate(self):
        pass


def _deal_app(tmp_path):
    calls = []

    def spawn(argv, **kw):
        calls.append(argv)
        return FakeProc(json.dumps({"run_id": f"r{len(calls)}", "status": "complete"}))
    deal = _text_rated(mult_deal())
    d = tmp_path / "deals" / "1-main-st-madison-wi"
    d.mkdir(parents=True)
    (d / "capture.json").write_text("{}")
    (d / "deal.json").write_text(json.dumps(deal, default=str))
    (d / "ui.json").write_text(json.dumps({"address": "1 Main St, Madison, WI",
                                           "premise": "arv"}))
    app = web.App(tmp_path / "deals", tmp_path / "data", cwd=tmp_path, spawn=spawn)
    return app, calls, "1-main-st-madison-wi"


def _wait(job):
    for _ in range(200):
        if job.state != "running":
            return
        threading.Event().wait(0.02)
    raise AssertionError("job did not finish")


def test_rate_endpoint_stores_and_reruns_from_saved_data_only(tmp_path):
    app, calls, slug = _deal_app(tmp_path)
    res = app.rate(slug, {"comp_id": "c01", "condition": "C3", "note": "neighbor"})
    assert res["rating"]["kind"] == "owner"
    _wait(app.jobs[slug])
    assert [c[3] for c in calls] == ["run"]               # no capture, no assessor lookups
    view = app.get_deal(slug)
    r = view["ratings"]["c01"]
    assert r["rating"]["condition"] == "C3" and r["guess_source"] == "listing text"
    assert r["evidence"] == ['"test phrase"']
    assert view["ratings"]["c02"]["rating"] is None
    with pytest.raises(web.BadRequest):
        app.rate(slug, {"comp_id": "nope", "condition": "C3"})
    with pytest.raises(web.BadRequest):
        app.rate(slug, {"comp_id": "c01", "condition": "C7"})
    with pytest.raises(web.BadRequest):
        app.rate(slug, {"comp_id": "c02", "condition": None})   # nothing of theirs to remove
    app.rate(slug, {"comp_id": "c01", "condition": "C4"})       # their own rating: no conflict
    _wait(app.jobs[slug])
    app.rate(slug, {"comp_id": "c01", "condition": None})       # remove it again
    _wait(app.jobs[slug])
    assert app.get_deal(slug)["ratings"]["c01"]["rating"] is None


def test_rate_endpoint_over_http_is_guarded(tmp_path):
    app, _, slug = _deal_app(tmp_path)
    srv = web.make_server(app, 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def call(body, headers):
        req = urllib.request.Request(base + f"/api/deals/{slug}/rate",
                                     data=json.dumps(body).encode(), headers=headers)
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    try:
        ok = {"X-Comping-Token": app.token, "Content-Type": "application/json"}
        assert call({"comp_id": "c01", "condition": "C3"}, {})[0] == 403
        assert call({"comp_id": "c01", "condition": "C3"},
                    {**ok, "Host": "evil.example"})[0] == 403
        assert call({"comp_id": "zz", "condition": "C3"}, ok)[0] == 400
        code, body = call({"comp_id": "c01", "condition": "C3"}, ok)
        assert code == 200 and body["rating"]["condition"] == "C3"
        _wait(app.jobs[slug])
        store = Store(tmp_path / "data")
        comp = Comp.from_dict(json.loads((tmp_path / "deals" / slug / "deal.json").read_text())
                              ["candidates"][1])
        store.save_rating(comp.comp_id, listing_key(comp),
                          {"condition_rating": "C3", "condition_confidence": "photos"},
                          rating_status="auto")
        store.close()
        code, body = call({"comp_id": comp.comp_id, "condition": "C2"}, ok)
        assert code == 409 and body["existing"] == {**body["existing"], "condition": "C3",
                                                    "kind": "photos"}
    finally:
        srv.shutdown()
        srv.server_close()
