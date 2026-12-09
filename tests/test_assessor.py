"""Accurate Appraisal record parsing and the assessor facts merge (no network)."""
import copy
from pathlib import Path

import pytest

from comping.assessor import accurate as A
from comping.assessor.gather import fill_rates, subject_id_of, targets
from comping.models import Characteristics
from comping.propstream.mapper import build_deal, comp_from, merge_facts

FIX = Path(__file__).parent / "fixtures" / "accurate_437_patricia.txt"
PS_FIX = Path(__file__).parent / "fixtures" / "propstream" / "capture.json"
EFF = "2026-12-05"


@pytest.fixture
def cap():
    import json
    return json.loads(PS_FIX.read_text())


def test_parse_record_437_patricia():
    r = A.parse_record(FIX.read_text())
    assert r["parcel"] == "YRE2 00002A"
    assert r["year_built"] == 1996 and r["stories"] == 1.0 and r["grade"] == "C"
    assert (r["beds"], r["baths_full"], r["baths_half"]) == (2, 2, 0)
    assert r["gla_sf"] == 1418 and r["bsmt_finished_sf"] == 0
    assert r["kitchen_condition"] == "Average" and r["bath_condition"] == "Average"
    assert (r["garage_type"], r["garage_sf"], r["garage_stalls_est"]) == ("attached", 484, 2)
    assert r["sales"][0] == {"date": "2023-06-04", "document": "1079693", "price": 171300.0,
                             "validity": "invalid", "conveyance": "Other",
                             "sale_type": "Land and Improvements"}
    assert r["sales"][1]["validity"] == "valid" and r["sales"][1]["price"] == 135500


def test_scrub_text_drops_owner_block():
    text = ("Parcel Number:\nX1\nMunicipality:\nElkhorn, City of\n\nJANE DOE\n1 MAIN ST\n"
            "ELKHORN, WI\nLegal Description:\nLOT 1\nOwner Name: JANE DOE\nYear Built: 1/2/1990")
    s = A.scrub_text(text)
    assert "JANE" not in s and "MAIN" not in s
    assert "Elkhorn, City of" in s and "LOT 1" in s and "Year Built" in s


def test_fixture_has_no_owner():
    assert "owner" not in FIX.read_text().lower()


@pytest.mark.parametrize("atts,want", [
    ([{"code": "13-AFG", "sf": 484}, {"code": "31-WD", "sf": 140}], ("attached", 484)),
    ([{"code": "21-DFG", "sf": 720}], ("detached", 720)),
    ([{"code": "33-Concrete Patio", "sf": 100}], (None, None)),
    ([], (None, None)),
])
def test_garage_from_attachments(atts, want):
    assert A.garage_from_attachments(atts) == want


def test_stalls_and_queries():
    assert A.stalls_from_sf(484) == 2 and A.stalls_from_sf(720) == 3
    assert A.stalls_from_sf(200) == 1 and A.stalls_from_sf(None) is None
    assert A.norm_parcel("YRE2  00002A") == "YRE200002A"
    assert A.query_parcel("YRE2  00002A") == "YRE2 00002A"
    assert A.street_query("418 E 3rd Ave") == "418 E THIRD"
    assert A.street_query("437 Patricia St") == "437 PATRICIA"


def test_classify_page():
    assert A.classify_page(200, "Property Search ...") == "ok"
    assert A.classify_page(403, "Property Search") == "blocked"
    assert A.classify_page(200, "Please complete the CAPTCHA") == "blocked"
    assert A.classify_page(200, "Something else") == "unknown"


def test_sale_for():
    r = A.parse_record(FIX.read_text())
    assert A.sale_for(r, "2023-06-20")["document"] == "1079693"
    assert A.sale_for(r, "2020-01-01") is None


def test_cache_roundtrip(tmp_path):
    A._store(tmp_path, "Elkhorn", "YRE2  00002A", {"found": True, "gla_sf": 1})
    assert A.cached(tmp_path, "Elkhorn", "YRE2 00002A")["gla_sf"] == 1
    assert A.cached(tmp_path, "Delavan", "YRE2 00002A") is None


class _FakeClient:
    """Stands in for the browser: returns records from a dict, counts calls."""
    def __init__(self, recs):
        self.recs, self.calls, self.fetched = recs, [], 0

    def lookup(self, muni, parcel, address=""):
        self.calls.append((muni, parcel))
        return self.recs.get(parcel)


# ---------------------------------------------------------------- the merge

REC = {"found": True, "gla_sf": 1418.0, "bsmt_finished_sf": 0, "beds": 2, "baths_full": 2,
       "baths_half": 0, "year_built": 1996, "garage_stalls_est": 2, "garage_type": "attached",
       "acres": 0.144, "grade": "C", "kitchen_condition": "Average", "bath_condition": "Average",
       "attachments": [{"code": "13-AFG", "sf": 484}], "inspection_date": "2009-02-26",
       "sales": [{"date": "2026-08-25", "price": 307500, "validity": "valid",
                  "document": "1", "conveyance": "Warranty deed"},
                 {"date": "2026-03-02", "price": 200000, "validity": "invalid",
                  "document": "2", "conveyance": "Quit claim deed"}]}


def test_merge_facts_order():
    ch = Characteristics(gla_sf=None, beds=3, baths_full=1, year_built=None, lot_acres=0.2)
    m, src = merge_facts(ch, {}, {"details": "with a 3 car garage"}, REC)
    assert (m.gla_sf, m.beds, m.baths_full, m.year_built, m.garage_stalls) == (1418, 2, 2, 1996, 2)
    assert m.bsmt_finished_sf == 0 and src["bsmt_finished_sf"] == "assessor"
    assert set(src.values()) == {"assessor"}
    # no assessor record: PropStream, then listing text
    m2, src2 = merge_facts(Characteristics(beds=3, garage_stalls=3), {},
                           {"details": "with a 3 car garage"}, None)
    assert src2 == {"beds": "PropStream", "garage_stalls": "listing remarks"}
    # assessor card with attachments but no garage -> no garage
    m3, _ = merge_facts(Characteristics(), {}, {}, {**REC, "garage_type": None,
                                                   "garage_stalls_est": None,
                                                   "attachments": [{"code": "31-WD", "sf": 1}]})
    assert (m3.garage_stalls, m3.garage_type) == (0, "none")


def _detail(sale_ms):
    return {"id": 5, "propertyId": 5, "apn": "X 1", "lastSaleAmount": 307500,
            "lastSaleDate": sale_ms, "bedrooms": 3, "landUse": "Single Family Residential",
            "address": {"streetAddress": "1 A St", "cityName": "Elkhorn"}}


def test_comp_from_uses_assessor_facts_and_validity():
    import datetime as dt
    ms = int(dt.datetime(2026, 8, 25, 12).timestamp() * 1000)
    c = comp_from(None, _detail(ms), assessor=REC)
    assert c.characteristics.gla_sf == 1418 and c.characteristics.beds == 2
    assert c.sale_type == "arms_length"
    assert any(x.startswith("fact sources: gla_sf=assessor") for x in c.verification_log)
    assert any("assessor sale 2026-08-25 doc 1: valid" in x for x in c.verification_log)
    ms2 = int(dt.datetime(2026, 3, 2, 12).timestamp() * 1000)
    d2 = dict(_detail(ms2), lastSaleAmount=200000)
    c2 = comp_from(None, d2, assessor=REC)
    assert c2.sale_type == "other"
    assert any("assessor marks this sale Invalid" in x for x in c2.verification_log)


def test_build_deal_with_assessor(cap):
    cap = copy.deepcopy(cap)
    recs = {"1000": REC, "2001": {**REC, "sales": []}}
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                      effective_date=EFF, assessor=recs,
                      extra={"subject": {"characteristics": {"gla_sf": 1344,
                                                             "bsmt_finished_sf": 600}},
                             "condition": "C4"})
    ch = deal["subject"]["characteristics"]
    assert ch["gla_sf"] == 1344 and ch["bsmt_finished_sf"] == 600 and ch["year_built"] == 1996
    src = deal["subject_fact_sources"]
    assert src["gla_sf"] == "user (--extra)" and src["year_built"].startswith("assessor")
    diffs = {d["fact"]: d for d in deal["subject_record_differences"]}
    assert diffs["gla_sf"]["assessor"] == 1418 and diffs["bsmt_finished_sf"]["assessor"] == 0
    assert deal["subject_assessor"]["grade"] == "C"
    assert any(a["facts_from"] == "assessor" for a in deal["area_sales"])
    fr = fill_rates(deal)
    assert set(fr) == {"candidates", "area_sales"}


def test_targets_and_subject_id(cap):
    cap = copy.deepcopy(cap)
    for c in cap["comparables"]:
        c.setdefault("body", {})["subjectPropertyId"] = 1000
    assert subject_id_of(cap) == "1000"
    t = targets(cap, "1000")
    assert t[0]["pid"] == "1000"
    assert len({x["pid"] for x in t}) == len(t)


def test_gather_uses_client_and_keeps_misses(cap, tmp_path):
    from comping.assessor.gather import gather
    t = targets(cap, "1000")
    fake = _FakeClient({t[0]["parcel"]: REC})
    recs = gather(cap, "1000", tmp_path, "Elkhorn", log=lambda m: None, client=fake)
    assert recs["1000"]["found"] and len(fake.calls) == len(t)
    assert all(r == {"found": False} for pid, r in recs.items() if pid != "1000")


@pytest.mark.parametrize("name,gla,bsmt,gtype,stalls", [
    ("accurate_detached_garage", 1456, 0, "detached", 1),     # 1.5 story; garage is an outbuilding
    ("accurate_finished_basement", 1116, 1116, "attached", 2),  # total 2,232 includes the basement
    ("accurate_rec_room", 1556, 850, "attached", 3),           # rec room is outside the total
])
def test_parse_size_and_garage_variants(name, gla, bsmt, gtype, stalls):
    r = A.parse_record((FIX.parent / f"{name}.txt").read_text())
    assert (r["gla_sf"], r["bsmt_finished_sf"], r["garage_type"], r["garage_stalls_est"]) == \
        (gla, bsmt, gtype, stalls)


def test_cached_text_is_reparsed(tmp_path):
    text = FIX.read_text()
    A._store(tmp_path, "Elkhorn", "YRE2 00002A", {"found": True, "text": text, "gla_sf": 1})
    c = A.AccurateClient(tmp_path)          # no browser started: cache hit only
    assert c.lookup("Elkhorn", "YRE2 00002A")["gla_sf"] == 1418
    assert c.fetched == 0


def test_sale_for_prefers_price_match_over_zero_instruments():
    rec = {"sales": [
        {"date": "2026-07-23", "price": 0.0, "validity": "invalid",
         "conveyance": "Termination of decedent's interest"},
        {"date": "2026-07-30", "price": 355000.0, "validity": "valid", "conveyance": "Warranty deed"}]}
    assert A.sale_for(rec, "2026-07-21", price=355000)["validity"] == "valid"
    assert A.sale_for(rec, "2026-07-21")["price"] == 355000       # $0 instrument is not a sale
    assert A.sale_for({"sales": rec["sales"][:1]}, "2026-07-21")["price"] == 0.0


def test_build_deal_condition_fallbacks_and_multi_unit(cap):
    import datetime as dt
    cap = copy.deepcopy(cap)
    dets = cap["details"]
    pids = [p for p in dets if p != "1000"]
    deal0 = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                       effective_date=EFF, extra={"condition": "C4"})
    c0 = deal0["candidates"][0]
    pid = c0["source_ids"]["propstream_id"]
    close = dt.date.fromisoformat(c0["closing_date"])
    ms = int(dt.datetime(close.year, close.month, close.day).timestamp() * 1000) - 20 * 86400000
    dets[pid]["mlsListingDate"] = ms
    dets[pid]["details"] = "Completely remodeled with new kitchen and new bath."
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                      effective_date=EFF, extra={"condition": "C4"})
    fb = deal["condition_fallbacks"][c0["comp_id"]]
    assert fb["condition"] == "C2" and fb["source"] == "listing_text"
    dets[pid]["details"] = "Side-by-side duplex, both units rented."
    deal2 = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                       effective_date=EFF, extra={"condition": "C4"})
    assert any("multi-unit" in r["reason"] for r in deal2["candidates_rejected"])
    assert c0["comp_id"] not in {c["comp_id"] for c in deal2["candidates"]}
