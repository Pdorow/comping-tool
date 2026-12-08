"""Condo subjects: only condo sales are comps (same building first), houses never
stand in, a plain stop when no condo qualifies, and the sanity checks every
valued run gets (PropStream estimate, same-building sales, price per sq ft)."""
import copy
from pathlib import Path

import pytest

from _synth import mult_deal
from comping.assessor.gather import targets
from comping.propstream import mapper
from comping.propstream import runner as R
from comping.models import Comp, Subject
from comping.pipeline.rank import attachment_mismatch, score_comp
from comping.pipeline.run import run_deal
from comping.pipeline.screen import NOT_A_CONDO, screen
from comping.store import Store

CONDO = "Condominium (Residential)"
SFR = "Single Family Residential"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


# ------------------------------------------------------------ kinds and buildings

def test_kind_follows_the_subject():
    assert mapper.is_same_kind({"landUse": CONDO}, None, "condo") is True
    assert mapper.is_same_kind({"landUse": SFR}, None, "condo") is False
    assert mapper.is_same_kind({"landUse": "Commercial (General)"}, None, "condo") is False
    assert mapper.is_same_kind({"landUse": CONDO}, None, "house") is False     # unchanged
    assert mapper.is_same_kind({"landUse": SFR}, None, "house") is True
    assert mapper.kind_reason({"landUse": SFR}, None, "condo") == f"not a condo ({SFR})"
    assert mapper.kind_reason({"landUse": CONDO}, None, "house") == f"not single-family ({CONDO})"


@pytest.mark.parametrize("a,b,same", [
    ("210 Remer Rd #104, Elkhorn, WI", "210 E Remer Rd #205", True),
    ("210 E REMER RD 205", "210 Remer Road Unit 101", True),
    ("212 Remer Rd #1", "210 Remer Rd #205", False),
    ("210 Remer Ct #1", "210 Remer Rd #205", False),
])
def test_building_key(a, b, same):
    assert (mapper.building_key(a) == mapper.building_key(b)) is same


def test_same_building_by_condo_plat():
    assert mapper.plat_key("YJCV1 00205") == "yjcv1"
    assert mapper.same_building("9 Other St", "YJCV1 00104", "210 Remer Rd #205", "YJCV1 00205")
    assert not mapper.same_building("9 Other St", "YUC2 00002", "210 Remer Rd #205", "YJCV1 00205")


# ------------------------------------------------------------ candidate picking

def _row(pid, use, lat, lon, street, apn=None, sub=None, sf=1200):
    return {"id": pid, "type": "U", "landUse": use, "squareFeet": sf, "latitude": lat,
            "longitude": lon, "lastSaleDate": 1773162000000, "streetAddress": street,
            "apn": apn, "subdivision": sub}


def test_condo_subject_picks_condos_same_building_first():
    subject = {"id": "99", "gla": 1207, "lat": 43.0, "lon": -89.0, "kind": "condo",
               "address": "210 E Remer Rd #205, Elkhorn, WI", "parcel": "YJCV1 00205",
               "subdivision": "JACKSON CREEK"}
    rows = [_row(1, SFR, 43.0, -89.0, "1722 Meadow Ln"),                 # a house next door
            _row(2, CONDO, 43.01, -89.0, "321 Davis St #2", "YUC2 00002"),
            _row(3, CONDO, 43.0, -89.0, "210 Remer Rd #104", "YJCV1 00104", sf=1142),
            _row(4, CONDO, 43.002, -89.0, "300 Other Rd #1", sub="JACKSON CREEK"),
            _row(5, "Commercial (General)", 43.0, -89.0, "209 Grant St")]
    got = [r["id"] for r in R.rank_rows(rows, subject, 10)]
    assert got == [3, 4, 2]


def test_house_subject_picking_is_unchanged():
    subject = {"id": "99", "gla": 1200, "lat": 43.0, "lon": -89.0}
    rows = [_row(1, SFR, 43.0, -89.0, "1 A St"), _row(3, CONDO, 43.0, -89.0, "2 B St #1")]
    assert [r["id"] for r in R.rank_rows(rows, subject, 10)] == [1]


# ------------------------------------------------------------ intake

def _sale(pid, use, units=12, street="210 Remer Rd #104", apn="YJCV1 00104"):
    return {"propertyId": pid, "id": pid, "type": "U", "squareFeet": 1150, "bedrooms": 2,
            "bathrooms": 2.0, "lastSaleAmount": 216000, "lastSaleDate": 1773162000000,
            "yearBuilt": 2004, "landUse": use, "residentialUnits": units,
            "streetAddress": street, "apn": apn, "cityName": "Elkhorn"}


def test_area_sales_for_a_condo_are_condos_and_ignore_building_unit_counts():
    rows = [_sale("1", CONDO), _sale("2", SFR, units=1, street="1722 Meadow Ln", apn="X 1")]
    a, rej = mapper.area_sales_split(rows, kind="condo")
    assert [x["price"] for x in a] == [216000]
    assert rej == [{"property_id": "2", "sale_date": rej[0]["sale_date"],
                    "reason": f"not a condo ({SFR})"}]
    a2, rej2 = mapper.area_sales_split(rows)                      # a house: unchanged
    assert {r["reason"] for r in rej2} == {f"not single-family ({CONDO})"}


def test_row_candidates_for_a_condo_subject():
    subj = Subject(address="210 E Remer Rd #205, Elkhorn, WI", parcel_id="YJCV1 00205",
                   lat=43.0, lon=-89.0)
    subj.characteristics.attachment = "condo"
    cap = {"details": {}, "comparables": [{"rows": [
        _sale("1", CONDO), _sale("2", SFR, units=1, street="1722 Meadow Ln", apn="X 1")]}]}
    got = mapper._row_candidates(cap, "99", subj, "condo")
    assert [c.source_ids["propstream_id"] for c in got] == ["1"]
    assert got[0].same_building and got[0].characteristics.attachment == "condo"


def test_assessor_targets_for_a_condo_subject():
    det = {"id": 99, "landUse": CONDO, "apn": "YJCV1 00205", "subdivision": "JACKSON CREEK",
           "address": {"streetAddress": "210 E Remer Rd #205", "cityName": "Elkhorn"}}
    cap = {"details": {"99": det}, "comparables": [{"rows": [
        _sale("1", CONDO), _sale("2", SFR, units=1, street="1722 Meadow Ln", apn="X 1"),
        _sale("3", CONDO, street="321 Davis St #2", apn="YUC2 00002")]}]}
    t = {x["pid"]: x["kind"] for x in targets(cap, "99")}
    assert t == {"99": "subject", "1": "candidate", "3": "area"}       # no house looked up


# ------------------------------------------------------------ the pipeline

def _condo_deal(comp_kind="condo"):
    deal = mult_deal()
    for k in ("characteristics",):
        deal["subject"][k]["attachment"] = "condo"
    deal["subject"]["address"] = "210 E Remer Rd #205, Elkhorn, WI"
    deal["premise"] = "as_is"
    deal["subject"]["condition"] = deal["subject"].get("target_condition") or "C3"
    deal["subject"]["condition_confidence"] = "photos"
    deal["interior_seen"] = True
    for c in deal["candidates"]:
        c["characteristics"]["attachment"] = comp_kind
    return deal


def test_house_comp_is_rejected_for_a_condo_subject_in_both_modes():
    deal = _condo_deal("detached")
    subj = Subject.from_dict(deal["subject"])
    comps = [Comp.from_dict(c) for c in deal["candidates"]]
    from datetime import date
    for lenient in (False, True):
        st = screen(comps, subj, "as_is", date.fromisoformat(deal["effective_date"]),
                    lenient=lenient)
        assert {(s, r) for _, s, r in st if "R18" not in r} == {("rejected", NOT_A_CONDO)}
    assert attachment_mismatch(comps[0], subj, "as_is")


def test_condo_with_only_houses_stops_plainly_even_in_best_effort(store):
    deal = _condo_deal("detached")
    for be in (False, True):
        d = copy.deepcopy(deal)
        d["best_effort"] = be
        out = run_deal(d, store, rate=False)
        assert out["market_as_is"] is None and out["status"] == "needs_human"
        assert out["escalation_reasons"][0].startswith(
            "No condo sales were found near this unit, so it cannot be valued. Houses are "
            "not used as comps for a condo.")


def test_condo_found_but_none_qualify_says_why(store):
    deal = _condo_deal("condo")
    for c in deal["candidates"]:
        c["characteristics"]["gla_sf"] = None
    out = run_deal(deal, store, rate=False)
    r = out["escalation_reasons"][0]
    assert "condo sale(s) were found near this unit but none qualified" in r
    assert "size not on record" in r and "Houses are not used" in r


def test_same_building_bonus_ranks_first():
    deal = _condo_deal("condo")
    subj = Subject.from_dict(deal["subject"])
    c = Comp.from_dict(deal["candidates"][5])
    from datetime import date
    eff = date.fromisoformat(deal["effective_date"])
    base = score_comp(c, subj, "as_is", eff)[0]
    c.same_building = True
    assert score_comp(c, subj, "as_is", eff)[0] == base + 3.0


def test_condo_valued_from_condos_with_passing_sanity_checks(store):
    deal = _condo_deal("condo")
    out = run_deal(deal, store, rate=False)
    b = out["market_as_is"]
    assert b is not None, out["escalation_reasons"]
    assert all(not c["failed"] for c in out["sanity"])


def test_sanity_estimate_and_same_building_fail_and_cap_low(store):
    deal = _condo_deal("condo")
    deal["subject_estimate"] = {"value": 100000, "source": "PropStream estimated value"}
    deal["candidates"][0]["same_building"] = True
    deal["candidates"][0]["sale_price"] = 120000
    out = run_deal(deal, store, rate=False)
    names = {c["name"]: c for c in out["sanity"]}
    assert names["estimate"]["failed"] and names["estimate"]["text"].startswith("This is ")
    assert "above PropStream's estimate of $100,000" in names["estimate"]["text"]
    assert names["same_building"]["failed"] and names["same_building"]["n"] == 1
    assert "recent sale(s) in the same building" in names["same_building"]["text"]
    assert out["confidence"] == "D"
    assert any(f.startswith("sanity check: This is") for f in out["flags"])


def test_sanity_checks_skip_an_after_repair_value(store):
    deal = _condo_deal("condo")
    deal["premise"] = "arv"
    deal["subject"]["target_condition"] = "C3"
    deal["subject_estimate"] = {"value": 10000}
    out = run_deal(deal, store, rate=False)
    assert not any(c["name"] == "estimate" for c in out.get("sanity") or [])


def test_report_small_screen_rule_does_not_apply_in_print():
    css = (Path(__file__).parents[1] / "comping/web/static/report.css").read_text()
    assert "@media screen and (max-width: 760px)" in css
    assert "@media (max-width: 760px)" not in css
