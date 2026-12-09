import copy
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from comping.models import Comp, Subject
from comping.propstream import (area_sales_from, attach_photos, build_deal, comp_from,
                                dedupe_rows, download_plan, pick_image_set,
                                subject_from_detail)

FIX = Path(__file__).parent / "fixtures" / "propstream" / "capture.json"
PII = re.compile(r"owner|mail|buyer|seller|grantee|lender|agent|office|phone|email|contact", re.I)
EFF = "2026-12-05"


@pytest.fixture
def cap():
    return json.loads(FIX.read_text())


@pytest.fixture
def subject(cap):
    return subject_from_detail(cap["details"]["1000"])


def _row(cap, pid, typ):
    return next(r for c in cap["comparables"] for r in c["rows"]
                if r["propertyId"] == str(pid) and r["type"] == typ)


def _keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _keys(v)
    elif isinstance(o, list):
        for x in o:
            yield from _keys(x)


def test_subject(cap):
    s = subject_from_detail(cap["details"]["1000"])
    assert s.address == "100 Test St, Testville, WI 53000"
    assert s.parcel_id == "0709-1000" and s.subdivision == "Maple Grove"
    ch = s.characteristics
    assert (ch.gla_sf, ch.baths_full, ch.baths_half, ch.garage_stalls) == (1500, 2, 1, 2)
    assert ch.bsmt_total_sf == 700 and ch.bsmt_finished_sf is None
    assert ch.style == "ranch" and ch.garage_type == "attached"


def test_sold_comp_with_matching_deed(cap, subject):
    c = comp_from(_row(cap, 2001, "M"), cap["details"]["2001"], subject)
    assert c.comp_id == "ps2001-2026-09-12"
    assert c.sale_price == 300000 and c.closing_date == date(2026, 9, 12)
    assert c.source_ids == {"propstream_id": "2001", "listing_id": "MLS201",
                            "parcel": "0709-2001", "retr_doc": "D-2001"}
    assert c.unresolved_issue is None and c.sale_type == "arms_length"
    assert c.contract_date is None and c.contract_date_estimated is True
    assert c.concessions_usd is None
    assert c.same_subdivision is True and 0.1 < c.distance_mi < 0.5
    assert "608" not in c.remarks and "@" not in c.remarks


def test_mls_only_flagged(cap, subject):
    c = comp_from(_row(cap, 2002, "M"), cap["details"]["2002"], subject)
    assert c.sale_price == 290868 and c.closing_date == date(2026, 11, 5)
    assert c.unresolved_issue == "price from MLS field only, no recorded deed yet"
    assert c.source_ids["retr_doc"] is None and c.source_ids["listing_id"] == "MLS202"


def test_estimated_transaction_ignored(cap, subject):
    c = comp_from(_row(cap, 2003, "M"), cap["details"]["2003"], subject)
    assert c.sale_price == 250000 and c.closing_date == date(2026, 10, 1)
    assert c.unresolved_issue and c.source_ids["retr_doc"] is None
    # and with no MLS figure at all there is no price
    d = copy.deepcopy(cap["details"]["2003"])
    d.pop("mlsListingAmount")
    assert comp_from(None, d, subject) is None


def test_quit_claim_rejected_by_pipeline(cap, subject):
    c = comp_from(_row(cap, 2004, "P"), cap["details"]["2004"], subject)
    assert c.deed_type == "Quit Claim Deed" and c.sale_type == "other"
    from comping.pipeline.screen import screen
    [(_, status, reason)] = screen([c], subject, "as_is", date.fromisoformat(EFF))
    assert status == "rejected" and "quit claim" in reason


def test_sale_type_variants(cap, subject):
    d = copy.deepcopy(cap["details"]["2005"])
    d["transactions"][0]["documentType"] = "Personal Representative Deed"
    assert comp_from(None, d, subject).sale_type == "estate"
    d = copy.deepcopy(cap["details"]["2005"])
    d["foreclosed"] = True
    assert comp_from(None, d, subject).sale_type == "reo"
    d = copy.deepcopy(cap["details"]["2005"])
    d["multiParcel"] = True
    assert comp_from(None, d, subject).multi_parcel is True
    flip = comp_from(None, cap["details"]["2005"], subject)
    assert flip.sale_type == "arms_length"
    assert any("flipper" in x for x in flip.verification_log)


def test_image_set_window(cap):
    d = cap["details"]["2001"]
    s = pick_image_set(d, date(2026, 9, 12))
    assert s["date"] == date(2026, 6, 1) and len(s["urls"]) == 2   # 2022 too old, Dec 2026 after sale
    # only a set dated after the sale
    after = {"imageSets": [d["imageSets"][2]]}
    assert pick_image_set(after, date(2026, 9, 12)) is None
    # only a set older than 12 months
    assert pick_image_set(cap["details"]["2002"], date(2026, 11, 5)) is None
    c = comp_from(None, cap["details"]["2002"])
    assert any("no image set qualifies" in x and "older" in x for x in c.verification_log)


def test_dedupe_mp(cap):
    rows = [_row(cap, 2001, "M"), _row(cap, 2001, "P"), _row(cap, 2002, "M")]
    out = dedupe_rows(rows)
    assert len(out) == 2
    m = next(r for r in out if r["propertyId"] == "2001")
    assert m["type"] == "M+P" and m["lastSaleAmount"] == 300000 and m["mlsListingAmount"] == 301000
    far = dict(_row(cap, 2001, "P"), lastSaleDate=_row(cap, 2001, "P")["lastSaleDate"] - 200 * 86400000)
    assert len(dedupe_rows([_row(cap, 2001, "P"), far])) == 2


def test_area_sales(cap):
    rows = [r for c in cap["comparables"] for r in c["rows"]]
    a = area_sales_from(rows, cap["details"])
    keys = {"date", "price", "gla_sf", "baths_full", "baths_half", "garage_stalls",
            "bsmt_finished_sf", "condition", "beds", "year_built", "lot_acres", "units",
            "facts_from", "attachment", "attachment_source", "address", "town",
            "gla_basis", "total_finished_sf", "style"}
    assert all(set(x) == keys for x in a)
    assert sum(1 for x in a if x["price"] == 300000) == 1           # deduped across pulls
    assert any(x["gla_sf"] == 1400 for x in a)                       # wide-pull rows included
    assert not any(x["price"] == 120000 for x in a)                  # quit claim excluded


def test_build_deal_and_pii(cap, tmp_path):
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF, extra={"interior_seen": True, "condition": "C4",
                                                 "mao": {"rehab_usd": 20000}})
    assert not [k for k in _keys(deal) if PII.search(k)]
    assert deal["subject"]["condition"] == "C4" and deal["interior_seen"] is True
    assert deal["mao"] == {"rehab_usd": 20000}
    ids = {c["comp_id"] for c in deal["candidates"]}
    assert ids == {"ps2001-2026-09-12", "ps2002-2026-11-05", "ps2003-2026-10-01",
                   "ps2004-2026-07-07", "ps2005-2026-08-22"}
    Subject.from_dict(deal["subject"])
    comps = [Comp.from_dict(c) for c in deal["candidates"]]
    assert all(c.closing_date for c in comps)
    json.dumps(deal)


def test_photos(cap, tmp_path):
    plan = download_plan(cap)
    by = {}
    for p in plan:
        by.setdefault(p["comp_id"], []).append(p)
    assert set(by) == {"ps2001-2026-09-12", "ps2003-2026-10-01"}   # qualifying sets only
    assert by["ps2001-2026-09-12"][0]["dest"] == "ps2001-2026-09-12/1.jpg"
    assert by["ps2001-2026-09-12"][0]["url"].startswith("https://images.propstream.com/")
    for cid in ("ps2001-2026-09-12", "ps2002-2026-11-05"):
        (tmp_path / cid).mkdir()
        for n in (1, 2, 10):
            (tmp_path / cid / f"{n}.jpg").write_bytes(b"x")
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF, photo_dir=str(tmp_path))
    got = {c["comp_id"]: c["photo_paths"] for c in deal["candidates"]}
    assert [Path(p).name for p in got["ps2001-2026-09-12"]] == ["1.jpg", "2.jpg", "10.jpg"]
    assert got["ps2002-2026-11-05"] == []     # files on disk but the image set did not qualify
    assert attach_photos(deal, str(tmp_path)) is deal


def test_screen_accepts_deal(cap):
    screen = pytest.importorskip("comping.pipeline.screen").screen
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF)
    subj = Subject.from_dict(deal["subject"])
    comps = [Comp.from_dict(c) for c in deal["candidates"]]
    res = screen(comps, subj, "as_is", date.fromisoformat(EFF))
    assert len(res) == len(comps)
    assert all(s in ("used", "support_only", "rejected") for _, s, _ in res)
    status = {c.comp_id: s for c, s, _ in res}
    assert status["ps2004-2026-07-07"] == "rejected"


# ---- photo-viewer detail (m=G): lastSale / priorSale instead of transactions[]

def _viewer_detail(**last):
    sale = {"saleAmount": 485000, "saleDate": 1782907200000, "recordingDate": 1783944000000,
            "documentNumber": "2026.6112263", "documentType": "Warranty Deed",
            "transactionType": "Arm's-length Residential transactions (Purchase/Resales)",
            "amountEstimated": False, "saleAmountEstimated": False, "interFamily": False,
            "foreclosure": False, "reoSale": False}
    sale.update(last)
    return {"propertyId": "77", "mlsListingStatus": "SOLD", "mlsSaleDate": 1782907200000,
            "mlsListingAmount": 480000, "squareFeet": 1300, "lastSale": sale,
            "priorSale": {"saleAmount": 319900, "saleDate": 1500000000000}}


def test_viewer_detail_last_sale_is_the_recorded_price():
    from comping.propstream import comp_from
    c = comp_from(None, _viewer_detail())
    assert c.sale_price == 485000 and c.unresolved_issue is None
    assert c.source_ids["retr_doc"] == "2026.6112263"
    assert c.sale_type == "arms_length"


def test_viewer_detail_non_arms_length_and_inter_family():
    from comping.propstream import comp_from
    assert comp_from(None, _viewer_detail(transactionType="Non-Arm's length")).sale_type == "other"
    assert comp_from(None, _viewer_detail(interFamily=True)).sale_type == "related_party"
    assert comp_from(None, _viewer_detail(reoSale=True)).sale_type == "reo"


def test_viewer_detail_estimated_sale_amount_is_not_a_price():
    from comping.propstream import comp_from
    c = comp_from(None, _viewer_detail(saleAmountEstimated=True))
    assert c.unresolved_issue is not None and c.sale_price == 480000   # MLS figure, flagged


def test_extra_subject_characteristics_are_merged():
    import json
    from pathlib import Path
    from comping.propstream import build_deal
    cap = json.loads((Path(__file__).parent / "fixtures/propstream/capture.json").read_text())
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date="2026-12-05",
                      extra={"subject": {"characteristics": {"bsmt_finished_sf": 0}}})
    ch = deal["subject"]["characteristics"]
    assert ch["bsmt_finished_sf"] == 0 and ch["gla_sf"]


def test_area_sales_rejects_are_logged(cap):
    from comping.propstream.mapper import area_sales_split, reject_summary
    rows = [r for c in cap["comparables"] for r in c["rows"]]
    base = {"type": "U", "squareFeet": 1500, "bedrooms": 3, "bathrooms": 2.0,
            "lastSaleAmount": 251234, "lastSaleDate": 1773162000000, "yearBuilt": 1990,
            "lotSquareFeet": 9000, "residentialUnits": 1}
    two_unit = {**base, "propertyId": "9001", "id": "9001", "residentialUnits": 2}
    win = (date(2026, 1, 1), date(2026, 12, 5))
    old = {**base, "propertyId": "9002", "id": "9002", "lastSaleDate": 1473336000000,  # 2016
           "mlsSaleDate": None, "_pull_window": win}
    inside = {**base, "propertyId": "9003", "id": "9003", "_pull_window": win}
    a, rej = area_sales_split(rows + [two_unit, old, inside], cap["details"])
    reasons = {r["property_id"]: r["reason"] for r in rej}
    assert reasons["9001"] == "more than one residential unit (2)"
    assert reasons["9002"] == "sale date outside the pull window"
    assert any("not arm's length" in r for r in reasons.values())       # quit claim, now logged
    s = reject_summary(rej)
    assert s["more than one residential unit"] == 1 and s["sale date outside the pull window"] == 1
    assert all(x["units"] in (None, 1) for x in a)
    kept = [x for x in a if x["price"] == 251234]
    assert len(kept) == 1 and kept[0]["year_built"] == 1990 and kept[0]["lot_acres"] and kept[0]["beds"] == 3


def test_build_deal_carries_area_rejects_and_controls(cap):
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF)
    assert isinstance(deal["area_sales_rejected"], list) and deal["area_sales_rejected"]
    assert any(x["year_built"] for x in deal["area_sales"])


def test_extra_post_rehab_fills_from_current_facts():
    import json
    from pathlib import Path
    cap = json.loads((Path(__file__).parent / "fixtures/propstream/capture.json").read_text())
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                      effective_date="2026-12-05",
                      extra={"subject": {"post_rehab": {"bsmt_finished_sf": 600},
                                         "target_condition": "C2"}})
    pr, ch = deal["subject"]["post_rehab"], deal["subject"]["characteristics"]
    assert pr["bsmt_finished_sf"] == 600 and pr["gla_sf"] == ch["gla_sf"]
    assert deal["subject"]["target_condition"] == "C2"


def test_is_single_family_and_area_reject():
    from comping.propstream.mapper import area_sales_split, is_single_family
    assert is_single_family({"landUse": "Single Family Residential"})
    assert is_single_family({"landUse": "Residential (General) (Single)"})
    assert is_single_family({"landUse": "Condominium (Residential)"}) is False
    assert is_single_family({"landUse": "Residential-Vacant Land"}) is False
    assert is_single_family({}, {"propertyTypeCode": "SFR"})
    assert is_single_family({}) is None
    row = {"propertyId": "9100", "type": "U", "squareFeet": 1100, "lastSaleAmount": 210000,
           "lastSaleDate": 1773162000000, "landUse": "Condominium (Residential)"}
    a, rej = area_sales_split([row])
    assert not a and rej[0]["reason"] == "not single-family (Condominium (Residential))"


def test_garage_from_listing_remarks_when_public_record_is_blank():
    from comping.propstream.mapper import characteristics_from, garage_from_remarks
    det = {"mlsListing": {"garageType": "Attached",
                          "details": "Turn key home with a 2 car attached garage. Call 608-555-1212"}}
    assert garage_from_remarks(det) == (2, "attached", "MLS listing remarks")
    assert garage_from_remarks({"details": "Two-car detached garage out back."})[:2] == (2, "detached")
    assert garage_from_remarks({"details": "Great yard, no garage mentioned."}) is None
    ch = characteristics_from(None, det)
    assert ch.garage_stalls == 2 and ch.garage_type == "attached"
    # public record wins when present
    assert characteristics_from(None, {**det, "parkingSpaces": 1}).garage_stalls == 1


def test_comp_logs_garage_source_and_unknown_gla():
    from comping.propstream import comp_from
    det = _viewer_detail()
    det.pop("squareFeet")
    det["details"] = "Updated ranch with 3 car garage."
    c = comp_from(None, det)
    assert c.characteristics.garage_stalls == 3
    assert any("garage stalls 3 from listing remarks" in x for x in c.verification_log)
    assert any(x.startswith("GLA unknown") for x in c.verification_log)


def test_subject_fact_sources(cap):
    cap = copy.deepcopy(cap)
    det = cap["details"]["1000"]
    for k in ("parkingSpaces", "garageSquareFeet", "garageType"):
        det.pop(k, None)
    det["mlsListing"] = {"details": "Cozy home, 2 car attached garage."}
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF, extra={"subject": {"characteristics": {"beds": 2}},
                                                 "condition": "C4"})
    src = deal["subject_fact_sources"]
    assert src["garage_stalls"] == "MLS listing remarks"
    assert src["beds"] == "user (--extra)" and src["condition"] == "user (--extra)"
    assert deal["subject"]["characteristics"]["garage_stalls"] == 2


def test_subject_fact_notes_label_the_source(cap):
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="as_is",
                      effective_date=EFF,
                      extra={"subject": {"characteristics": {"year_built": 1996},
                                         "fact_notes": {"year_built": "owner-stated (believes)"}},
                             "condition": "C4"})
    assert deal["subject_fact_sources"]["year_built"] == "user (--extra): owner-stated (believes)"
    assert deal["subject"]["characteristics"]["year_built"] == 1996
    assert "fact_notes" not in deal["subject"]


def test_image_set_dated_just_after_the_sale_counts():
    from datetime import timedelta
    sale = date(2026, 8, 31)
    sets = lambda days: {"imageSets": [{"date": (sale + timedelta(days=days)).isoformat(),
                                        "images": [{"url": "https://images.example/1"}]}]}
    s = pick_image_set(sets(14), sale)           # posted two weeks after closing
    assert s and s["date"] == sale + timedelta(days=14)
    assert pick_image_set(sets(60), sale) is None   # later: could be after work
    # a set before the sale still wins over one just after it
    both = {"imageSets": sets(-30)["imageSets"] + sets(5)["imageSets"]}
    assert pick_image_set(both, sale)["date"] == sale - timedelta(days=30)


def test_searched_property_listing_photos_count_for_their_own_sale():
    ms = lambda d: int(datetime(d.year, d.month, d.day, 12).timestamp() * 1000)
    det = {"imageUrls": "https://images.example/1,https://images.example/2",
           "mlsLastSaleDate": ms(date(2025, 7, 30)),
           "mlsListing": {"lastSaleListingDate": ms(date(2025, 6, 4)),
                          "imageUrls": "https://images.listing.propstream.com/photo_coming_soon.jpg"}}
    s = pick_image_set(det, date(2025, 7, 21))
    assert s and s["date"] == date(2025, 6, 4) and len(s["urls"]) == 2
    # the listing belongs to another sale: not used
    assert pick_image_set(det, date(2023, 1, 5)) is None
    # only the placeholder: nothing
    assert pick_image_set({**det, "imageUrls": "https://images.listing.propstream.com/photo_coming_soon.jpg"},
                          date(2025, 7, 21)) is None
