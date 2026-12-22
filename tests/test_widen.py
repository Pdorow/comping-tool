"""A short comp list widens itself: best effort brings in the deal's saved
reserve sales (same kind only) a step at a time, weights the farther and older
ones lower, caps the grade and says plainly that the search was widened. The
capture counts usable sales (not raw rows) before it stops widening, and the
stop card offers one wider PropStream search."""
import copy
from datetime import date, timedelta
from pathlib import Path

import pytest

from _synth import mult_deal
from comping.compute.reconcile import weights
from comping.models import Comp, Subject
from comping.pipeline.run import run_deal, widened_line
from comping.propstream import mapper
from comping.propstream import runner as R
from comping.store import Store

SFR = "Single Family Residential"
CONDO = "Condominium (Residential)"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


# ------------------------------------------------------------ reserve sales

def _sale(pid, use=SFR, street="1 Oak St", city="Sun Prairie", sf=1500, lat=43.18,
          lon=-89.21, apn=None):
    return {"id": pid, "type": "P", "landUse": use, "squareFeet": sf, "latitude": lat,
            "longitude": lon, "lastSaleDate": 1773162000000, "lastSaleAmount": 450000,
            "streetAddress": street, "cityName": city, "apn": apn or f"0810-{pid}",
            "address": {"streetAddress": street, "cityName": city}}


def test_reserve_sales_are_the_subjects_kind_only():
    subj = Subject(address="3510 Whytecliff Way, Sun Prairie, WI", lat=43.18, lon=-89.21)
    subj.characteristics.attachment = "detached"
    cap = {"details": {"7": {"id": 7}},
           "comparables": [{"rows": [
               _sale("1", street="818 Edgemore Dr"),
               _sale("2", CONDO, street="567 Kelvington Dr #1"),          # a condo
               _sale("3", street="9 Main St", city="Deforest"),           # another town
               _sale("7", street="3519 Swansee Rdg"),                     # already a candidate
               _sale("99", street="3510 Whytecliff Way"),                 # the subject
               _sale("4", "Commercial (General)", street="1 Shop Rd")]}]}
    got = mapper.reserve_candidates(cap, "99", subj, "detached", town="Sun Prairie")
    assert [c.source_ids["propstream_id"] for c in got] == ["1"]
    assert got[0].from_reserve and got[0].characteristics.attachment == "detached"


def test_condo_subject_never_gets_house_reserves():
    subj = Subject(address="210 E Remer Rd #205, Elkhorn, WI", lat=43.18, lon=-89.21)
    subj.characteristics.attachment = "condo"
    cap = {"details": {}, "comparables": [{"rows": [
        _sale("1", SFR, street="1722 Meadow Ln", city="Elkhorn"),
        _sale("2", CONDO, street="321 Davis St #2", city="Elkhorn")]}]}
    got = mapper.reserve_candidates(cap, "99", subj, "condo", town="Elkhorn")
    assert [c.source_ids["propstream_id"] for c in got] == ["2"]


# ------------------------------------------------------------ the run widens

def _short_deal(months_old=None):
    """A detached as-is deal whose own candidates are all far too big, with the
    good sales held in the reserve (optionally all `months_old` months back)."""
    deal = mult_deal()
    deal["premise"] = "as_is"
    deal["subject"]["condition"] = deal["subject"].get("target_condition") or "C3"
    deal["subject"]["condition_confidence"] = "photos"
    deal["interior_seen"] = True
    deal["best_effort"] = True
    eff = date.fromisoformat(deal["effective_date"])
    good = copy.deepcopy(deal["candidates"])
    for c in deal["candidates"]:
        c["characteristics"]["gla_sf"] = c["characteristics"]["gla_sf"] * 3
    for i, c in enumerate(good):
        c["comp_id"] = f"r{i}"
        c["source_ids"] = {"propstream_id": f"9{i}"}
        c["from_reserve"] = True
        c["distance_mi"] = 0.4 + 0.1 * i
        if months_old:
            d = eff - timedelta(days=int(months_old * 30.4))
            c["closing_date"] = d.isoformat()
            c["contract_date"] = (d - timedelta(days=30)).isoformat()
    deal["reserve_candidates"] = good
    return deal


def test_best_effort_widens_into_saved_sales_and_says_so(store):
    out = run_deal(_short_deal(), store, rate=False)
    b = out["market_as_is"]
    assert b is not None, out["escalation_reasons"]
    w = out["widened"]
    assert w["close_sales"] == 0 and w["months"] == 12 and len(w["reserves_used"]) >= 3
    assert all(c["comp_id"].startswith("r") for c in out["comps"])
    assert b["grade"] in ("C", "D", "F")
    assert any(g.startswith("wider search: sales from the saved area pull were used")
               for g in b["grade_reasons"])
    assert out["flags"][0].startswith("No close sales qualified, so the search was widened: "
                                      "sales up to")
    assert b["high"] - b["point"] >= 0.099 * b["point"]          # range at least +/-10%


def test_older_saved_sales_come_in_only_at_the_later_step(store):
    out = run_deal(_short_deal(months_old=15), store, rate=False)
    assert out["market_as_is"] is not None, out["escalation_reasons"]
    assert out["widened"]["months"] == 18


def test_strict_run_does_not_widen(store):
    d = _short_deal()
    d["best_effort"] = False
    out = run_deal(d, store, rate=False)
    assert out["market_as_is"] is None and "widened" not in out


def test_no_widening_when_enough_close_sales(store):
    d = _short_deal()
    d["candidates"] = copy.deepcopy(mult_deal()["candidates"])
    out = run_deal(d, store, rate=False)
    assert "widened" not in out


def test_widened_line_wording():
    def comp(d, months_ago):
        c = Comp(comp_id="x", source_ids={"propstream_id": "1"}, address="a",
                 sale_price=1, closing_date=date(2026, 12, 1) - timedelta(days=months_ago * 30),
                 distance_mi=d)
        c.contract_date = c.closing_date
        return c
    t = widened_line(1, [comp(0.5, 3), comp(1.4, 17)], date(2026, 12, 1))
    assert t.startswith("Only 1 close sale qualified, so the search was widened: sales up to "
                        "17 months old and up to 1.4 miles away were used")


def test_far_reserve_sale_weighs_less():
    from comping.compute.grid import GridRow
    deal = mult_deal()
    a, b = (Comp.from_dict(c) for c in deal["candidates"][:2])
    a.from_reserve = b.from_reserve = True
    a.distance_mi, b.distance_mi = 0.5, 1.6
    rows = [GridRow(comp_id=a.comp_id, sale_price=1, adjusted=1, months=2, gross_pct=0.05),
            GridRow(comp_id=b.comp_id, sale_price=1, adjusted=1, months=2, gross_pct=0.05)]
    w, why = weights(rows, [a, b])
    assert w[b.comp_id] < w[a.comp_id]
    assert "x0.8 from the wider search (1.6 mi away)" in why[b.comp_id]


# ------------------------------------------------------------ the capture

def test_tight_ladder_order():
    lad = R.tight_ladder()
    assert lad[:3] == [(0.5, 0.20, 12), (1.0, 0.20, 12), (2.0, 0.20, 12)]
    assert lad[3] == (0.5, 0.25, 12) and lad[-3:] == [(2.0, 0.35, 12), (2.0, 0.35, 18),
                                                      (2.0, 0.35, 24)]


def test_usable_sales_count_kind_and_size_not_raw_rows():
    subj = {"id": "99", "gla": 1520, "kind": "house"}
    rows = [_sale("1", sf=1500), _sale("2", CONDO, sf=1500), _sale("3", sf=None),
            _sale("4", sf=2783), _sale("5", sf=1700)]
    assert [r["id"] for r in R.usable_sales(rows, subj, 0.20)] == ["1", "5"]
    assert [r["id"] for r in R.usable_sales(rows, subj, 0.85)] == ["1", "4", "5"]


class _Rec:
    def __init__(self, details):
        self.details, self.log = details, []

    def capture(self):
        return {"details": self.details, "comparables": [], "runner_log": self.log}


class _FakeRunner:
    """Recorded rows per (miles, months, band) instead of a browser."""
    calls: list = []
    opened: list = []
    table: dict = {}

    def __init__(self, page, out):
        self.rec = _Rec({"99": {"id": 99, "landUse": SFR, "latitude": 43.18,
                                "longitude": -89.21,
                                "address": {"streetAddress": "3510 Whytecliff Way",
                                            "cityName": "Sun Prairie"}}})

    def log(self, m):
        self.rec.log.append(m)

    def open_search(self):
        pass

    address_match = None

    def search_address(self, a, by_hand=False):
        return "99"

    def open_comparables_tab(self):
        pass

    def set_data_set_both(self):
        pass

    def apply_filters(self, want, label):
        _FakeRunner.calls.append(want)
        return _FakeRunner.table(want)

    def open_viewer(self, pid):
        _FakeRunner.opened.append(pid)
        return True


def _recorded(want):
    """Ten sold rows near the subject, only two of them usable (the rest are
    condos or much bigger); 2 mi at +/-35% and 18 months adds six usable ones."""
    near = ([_sale(f"c{i}", CONDO, sf=1500) for i in range(4)]
            + [_sale(f"b{i}", sf=3000) for i in range(4)]
            + [_sale("u1", sf=1500), _sale("u2", sf=1600)])
    far = [_sale(f"w{i}", sf=1300 + 50 * i) for i in range(6)]
    lo = date(int(want["saleDateMin"][6:]), int(want["saleDateMin"][:2]),
              int(want["saleDateMin"][3:5]))
    wide = float(want["distanceFromSubjectMax"]) >= 2 and lo < date(2025, 12, 1)
    return near + (far if wide else [])


def test_capture_keeps_stepping_until_enough_usable_sales(tmp_path, monkeypatch):
    _FakeRunner.calls, _FakeRunner.opened, _FakeRunner.table = [], [], _recorded
    monkeypatch.setattr(R, "Runner", _FakeRunner)
    monkeypatch.setattr(R, "AREA_LADDER", ((2.0, 18),))
    monkeypatch.setattr(R, "MIN_USABLE", 6)       # the stepping logic, at the old target
    monkeypatch.setattr(mapper, "build_deal", lambda *a, **k: {"candidates": [],
                                                              "area_sales": []})
    summary = R.capture_deal(None, address="3510 Whytecliff Way, Sun Prairie, WI",
                             out=tmp_path, extra={"subject": {"characteristics":
                                                              {"gla_sf": 1520}}},
                             effective=date(2026, 12, 8), download_photos=False)
    tp = summary["tight_pull"]
    assert tp["months"] == 18 and tp["miles"] == 2.0 and tp["usable"] >= R.MIN_USABLE
    # the old rule (10 raw sold rows) would have stopped at the first pull
    first = _FakeRunner.calls[0]
    assert first["distanceFromSubjectMax"] == "0.5" and first["squareFeetMin"] == "1216"
    # photo viewers only for usable sales, never the condos or the oversized ones
    assert set(_FakeRunner.opened) == {"u1", "u2"} | {f"w{i}" for i in range(6)}


def test_capture_without_a_subject_size_skips_the_band_steps(tmp_path, monkeypatch):
    _FakeRunner.calls, _FakeRunner.opened = [], []
    _FakeRunner.table = lambda want: []
    monkeypatch.setattr(R, "Runner", _FakeRunner)
    monkeypatch.setattr(R, "AREA_LADDER", ((2.0, 18),))
    monkeypatch.setattr(R, "assessor_subject_gla", lambda det, log: None)
    monkeypatch.setattr(mapper, "build_deal", lambda *a, **k: {"candidates": [],
                                                              "area_sales": []})
    R.capture_deal(None, address="x, y", out=tmp_path, effective=date(2026, 12, 8),
                   download_photos=False)
    tight = [c for c in _FakeRunner.calls if c["saleDateMax"] == "12/08/2026"
             and c["saleDateMin"] in ("12/08/2025", "06/08/2025", "12/08/2024")]
    assert len(tight) == 5                     # 3 distances, then 18 and 24 months
