"""A first value fast: comps' records first, value, then area sales and a
refined value; lookups that add nothing are skipped; cancel keeps the value."""
import copy
import io
import json
import threading
from pathlib import Path

import pytest

from comping.assessor import gather as G
from comping.web import server as web

PS_FIX = Path(__file__).parent / "fixtures" / "propstream" / "capture.json"


def _cap(city="Sheboygan"):
    cap = json.loads(PS_FIX.read_text())
    for d in cap["details"].values():
        if isinstance(d.get("address"), dict):
            d["address"]["cityName"] = city
    rows = cap["comparables"][0]["rows"]
    base = {"type": "SFR", "cityName": city, "bedrooms": 3, "bathrooms": 2}
    rows.append({**base, "id": 3001, "propertyId": "3001", "apn": "59281-3001",
                 "streetAddress": "301 Area St", "squareFeet": 1200, "yearBuilt": 1950})
    rows.append({**base, "id": 3002, "propertyId": "3002", "apn": "59281-3002",
                 "streetAddress": "302 Area St", "squareFeet": 1250})          # no year built
    return cap


class Fake:
    def __init__(self):
        self.calls = []

    def lookup(self, parcel, address="", city=None):
        self.calls.append(address)
        return {"found": True, "gla_sf": 1000}


def test_area_sale_with_size_and_year_is_not_looked_up_on_a_thin_source(tmp_path):
    cap = _cap()
    kinds = {t["pid"]: t["kind"] for t in G.targets(cap, "1000")}
    assert kinds["1000"] == "subject" and kinds["2001"] == "candidate" and kinds["3001"] == "area"
    fake, msgs = Fake(), []
    recs = G.gather(cap, "1000", tmp_path, log=msgs.append, clients={"assessordata": fake})
    assert "301 Area St" not in fake.calls                 # adds nothing over PropStream
    assert "302 Area St" in fake.calls                     # year built missing: worth it
    assert "100 Test St" in fake.calls and "201 Test St" in fake.calls   # always checked
    assert "3001" not in recs and any("skipped" in m for m in msgs)


def test_comps_scope_leaves_area_sales_for_later(tmp_path):
    fake, msgs = Fake(), []
    G.gather(_cap(), "1000", tmp_path, log=msgs.append, clients={"assessordata": fake},
             scope="comps")
    assert "302 Area St" not in fake.calls and "100 Test St" in fake.calls
    assert any("left for later" in m for m in msgs)
    est_all = G.lookup_estimate(_cap(), tmp_path)
    est_first = G.lookup_estimate(_cap(), tmp_path, scope="comps")
    assert est_first["new"] == est_all["new"] - 1          # 302 waits; 301 never looked up


# --- the interface job ------------------------------------------------------

class Proc:
    def __init__(self, out="", gate=None):
        self.stdout, self.stderr, self.gate = io.StringIO(out), io.StringIO(""), gate

    def wait(self):
        if self.gate:
            self.gate.wait(5)
        return 0

    def terminate(self):
        if self.gate:
            self.gate.set()


def _run(rid, point):
    return Proc(json.dumps({"run_id": rid, "status": "complete", "premise": "arv",
                            "arv": {"point": point}}))


def _app(tmp_path, procs, refine=True):
    calls = []

    def spawn(argv, **kw):
        calls.append(argv)
        return procs[len(calls) - 1]
    app = web.App(tmp_path / "deals", tmp_path / "data", cwd=tmp_path, spawn=spawn)
    app._refine_needed = lambda d: refine
    return app, calls


def _wait(job, until=lambda j: j.state != "running"):
    for _ in range(250):
        if until(job):
            return
        threading.Event().wait(0.02)
    raise AssertionError("job did not get there")


def test_first_value_then_area_sales_then_refined_value(tmp_path):
    app, calls = _app(tmp_path, [Proc("pulled\n"), Proc("comps checked\n"), _run("first", 300000),
                                 Proc("assessor: 10 to look up\n"), _run("final", 310000)])
    slug = app.create({"address": "1721 Elm Ave, Sheboygan, WI", "premise": "arv",
                       "facts": {"target_condition": "C3"}})["slug"]
    job = app.jobs[slug]
    _wait(job)
    steps = [c[3:5] for c in calls]
    assert steps[:2] == [["capture", "deal"], ["capture", "rebuild"]] and "--scope" in calls[1]
    assert calls[1][calls[1].index("--scope") + 1] == "comps"
    assert steps[2][0] == "run" and steps[3] == ["capture", "rebuild"] and "--scope" not in calls[3]
    assert steps[4][0] == "run"
    d = job.to_dict()
    assert job.state == "done" and d["first_value"] and job.first_point == 300000
    assert d["moved"] == "The value moved from $300,000 to $310,000 after checking the area sales."
    assert json.loads((tmp_path / "deals" / slug / "ui.json").read_text())["last_run_id"] == "final"


def test_small_move_says_nothing():
    assert web.moved_note(300000, 305000) is None
    assert web.run_point({"premise": "as_is", "market_as_is": {"point": 1.0}}) == 1.0


def test_cancel_while_refining_keeps_the_first_value(tmp_path):
    gate = threading.Event()
    app, calls = _app(tmp_path, [Proc("pulled\n"), Proc("ok\n"), _run("first", 300000),
                                 Proc("assessor: 40 to look up\nassessor: 10/40 looked up\n",
                                      gate=gate)])
    slug = app.create({"address": "1721 Elm Ave, Sheboygan, WI", "premise": "arv",
                       "facts": {"target_condition": "C3"}})["slug"]
    job = app.jobs[slug]
    _wait(job, lambda j: j.refining() and any("10/40" in ln for ln in j.log))
    d = job.to_dict()
    assert d["refining"] and d["progress"]["done"] == 10 and d["progress"]["total"] == 40
    assert json.loads((tmp_path / "deals" / slug / "ui.json").read_text())["last_run_id"] == "first"
    app.cancel(slug)
    _wait(job)
    assert job.state == "done" and job.refine_stopped and job.error is None
    assert len(calls) == 4                                   # the refined run never started
    assert json.loads((tmp_path / "deals" / slug / "ui.json").read_text())["last_run_id"] == "first"


def test_nothing_new_to_check_ends_with_the_first_value(tmp_path):
    app, calls = _app(tmp_path, [Proc(""), Proc(""), _run("first", 300000)], refine=False)
    slug = app.create({"address": "1721 Elm Ave, Sheboygan, WI", "premise": "arv",
                       "facts": {"target_condition": "C3"}})["slug"]
    job = app.jobs[slug]
    _wait(job)
    assert job.state == "done" and len(calls) == 3
    assert [s["state"] for s in job.to_dict()["steps"]][-2:] == ["skipped", "skipped"]


def test_cancel_before_the_first_value_still_cancels(tmp_path):
    gate = threading.Event()
    app, calls = _app(tmp_path, [Proc("", gate=gate)])
    slug = app.create({"address": "1721 Elm Ave, Sheboygan, WI", "premise": "arv",
                       "facts": {"target_condition": "C3"}})["slug"]
    job = app.jobs[slug]
    _wait(job, lambda j: j.proc is not None)
    app.cancel(slug)
    _wait(job)
    assert job.state == "cancelled"
