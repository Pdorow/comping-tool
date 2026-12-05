"""Milwaukee open data and Madison parcel-layer sources, and source choice (no network)."""
import copy
import json
from datetime import date
from pathlib import Path

import pytest

from comping.assessor import madison as MAD
from comping.assessor import milwaukee as MKE
from comping.assessor.accurate import AssessorBlocked
from comping.assessor.common import parse_street, street_key
from comping.assessor.gather import coverage, gather, source_for, targets
from comping.models import Characteristics
from comping.propstream.mapper import build_deal, merge_facts

PS_FIX = Path(__file__).parent / "fixtures" / "propstream" / "capture.json"
EFF = "2026-12-05"


@pytest.fixture
def cap():
    return json.loads(PS_FIX.read_text())


# ------------------------------------------------------------------ streets

@pytest.mark.parametrize("addr,want", [
    ("2414 N 50th St, Milwaukee, WI", ("2414", "N", "50TH", "ST")),
    ("9306-9308 W ALLYN ST", ("9306", "W", "ALLYN", "ST")),
    ("9324--A W ALLYN ST", ("9324", "W", "ALLYN", "ST")),
    ("10303 W Leon Trce", ("10303", "W", "LEON", "TR")),
    ("1913 Manley Street", ("1913", "", "MANLEY", "ST")),
    ("437 Patricia St Apt 2", ("437", "", "PATRICIA", "ST")),
    ("5230-A N Milwaukee River Pkwy", ("5230", "N", "MILWAUKEE RIVER", "PK")),
])
def test_parse_street(addr, want):
    s = parse_street(addr)
    assert (s["num"], s["dir"], s["name"], s["type"]) == want


def test_parse_street_needs_a_number():
    assert parse_street("Lot 4 Main St") is None and parse_street("") is None
    assert street_key("0042", "n", " 50th ") == ("42", "N", "50TH")


# ---------------------------------------------------------------- Milwaukee

MPROP_COLS = ["TAXKEY", "HOUSE_NR_LO", "HOUSE_NR_HI", "HOUSE_NR_SFX", "SDIR", "STREET", "STTYPE",
              "YR_ASSMT", "C_A_CLASS", "C_A_TOTAL", "CONVEY_DATE", "CONVEY_TYPE", "CONVEY_FEE",
              "OWNER_NAME_1", "OWNER_MAIL_ADDR", "NEIGHBORHOOD", "BLDG_TYPE", "NR_STORIES",
              "BASEMENT", "ATTIC", "NR_UNITS", "BLDG_AREA", "YR_BUILT", "FIREPLACE",
              "AIR_CONDITIONING", "BEDROOMS", "BATHS", "POWDER_ROOMS", "PARKING_SPACES",
              "PARKING_TYPE", "LOT_AREA", "ZONING", "LAND_USE", "GEO_ZIP_CODE"]


def _mprop_row(**kw):
    base = {c: "" for c in MPROP_COLS}
    base.update({"YR_ASSMT": "2026", "C_A_CLASS": "1", "BASEMENT": "Y", "NR_UNITS": "1",
                 "LAND_USE": "8810", "OWNER_NAME_1": "JANE Q PUBLIC",
                 "OWNER_MAIL_ADDR": "1 SECRET LN"})
    base.update(kw)
    return base


def _csv(rows, cols, eol="\r"):
    q = lambda v: '"' + str(v) + '"'      # noqa: E731
    return (eol.join([",".join(q(c) for c in cols)] +
                     [",".join(q(r.get(c, "")) for c in cols) for r in rows]) + eol).encode()


MPROP = _csv([
    _mprop_row(TAXKEY="0040013000", HOUSE_NR_LO="9215", HOUSE_NR_HI="9215", SDIR="W",
               STREET="COUNTY LINE", STTYPE="RD", BLDG_TYPE="01", NR_STORIES="1",
               BLDG_AREA="1893.00000", YR_BUILT="1992", BEDROOMS="3", BATHS="2",
               POWDER_ROOMS="0", PARKING_TYPE="A", LOT_AREA="14995", C_A_TOTAL="358100",
               CONVEY_DATE="2026-05-14 00:00:00", CONVEY_TYPE="WD", CONVEY_FEE="1530.00"),
    _mprop_row(TAXKEY="1920709000", HOUSE_NR_LO="5331", HOUSE_NR_HI="5331", SDIR="N",
               STREET="37TH", STTYPE="ST", BLDG_TYPE="18", NR_STORIES="1", BLDG_AREA="1306",
               YR_BUILT="1929", BEDROOMS="3", BATHS="1", POWDER_ROOMS="0", LOT_AREA="4800",
               CONVEY_DATE="2019-03-01 00:00:00", CONVEY_TYPE="WD", CONVEY_FEE="300.00"),
    _mprop_row(TAXKEY="1379904000", HOUSE_NR_LO="6556", HOUSE_NR_HI="6558", SDIR="N",
               STREET="43RD", STTYPE="ST", BLDG_TYPE="22", NR_STORIES="1.5", BLDG_AREA="1858",
               YR_BUILT="1935", BEDROOMS="3", BATHS="2", NR_UNITS="2", LAND_USE="8820"),
    _mprop_row(TAXKEY="1379904100", HOUSE_NR_LO="6556", HOUSE_NR_HI="6556", SDIR="N",
               STREET="43RD", STTYPE="ST", BLDG_AREA="0", LAND_USE="8880"),   # garage lot
], MPROP_COLS)

SALES_COLS = ["PropertyID", "PropType", "taxkey", "Address", "Style", "Stories", "Year_Built",
              "FinishedSqft", "Units", "Bdrms", "Fbath", "Hbath", "Lotsize", "Sale_date",
              "Sale_price"]
SALES_2026 = _csv([{"taxkey": "0040013000", "Address": "9215 W COUNTY LINE RD",
                    "FinishedSqft": "1893", "Sale_date": "5/14/2026", "Sale_price": "510000"},
                   {"taxkey": "1920709000", "Address": "5331 N 37TH ST",
                    "FinishedSqft": "1306", "Sale_date": "5/26/2026", "Sale_price": "133000"}],
                  SALES_COLS, eol="\n")
SALES_OLD = _csv([], SALES_COLS, eol="\n")


class FakeOpenData:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, url):
        self.calls.append(url)
        if self.fail_on and self.fail_on in url:
            raise OSError("HTTP Error 403: Forbidden")
        if url.endswith("id=mprop"):
            return json.dumps({"result": {"resources": [
                {"format": "CSV", "name": "CSV", "url": "https://x/mprop.csv"},
                {"format": "PDF", "name": "doc", "url": "https://x/doc.pdf"}]}}).encode()
        if url.endswith("id=property-sales-data"):
            return json.dumps({"result": {"resources": [
                {"format": "CSV", "name": str(y), "url": f"https://x/sales_{y}.csv"}
                for y in (2026, 2025, 2024, 2023, 2022)]}}).encode()
        if url.endswith("mprop.csv"):
            return MPROP
        if url.endswith("sales_2026.csv"):
            return SALES_2026
        return SALES_OLD


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(MKE, "PAUSE_S", 0.0)


def _mke(tmp_path, fake=None, today=date(2026, 12, 5)):
    return MKE.MilwaukeeSource(tmp_path, log=lambda m: None, fetch=fake or FakeOpenData(),
                               today=today)


def test_milwaukee_download_drops_owner_columns(tmp_path):
    fake = FakeOpenData()
    src = _mke(tmp_path, fake)
    assert src.lookup("0040013000") is not None
    slim = (tmp_path / "assessor" / "milwaukee" / "mprop_slim.csv").read_text()
    assert "OWNER" not in slim and "JANE Q PUBLIC" not in slim and "SECRET" not in slim
    assert sorted(p.name for p in (tmp_path / "assessor" / "milwaukee").glob("sales_*")) == \
        ["sales_2023.csv", "sales_2024.csv", "sales_2025.csv", "sales_2026.csv"]
    meta = json.loads((tmp_path / "assessor" / "milwaukee" / "meta.json").read_text())
    assert "CC-BY" in meta["attribution"] and meta["mprop_fetched"] == "2026-12-05"


def test_milwaukee_record_fields(tmp_path):
    r = _mke(tmp_path).lookup("004-0013-000", "")
    assert r["found"] and r["matched_by"] == "taxkey" and r["source"] == MKE.SOURCE
    assert (r["gla_sf"], r["beds"], r["baths_full"], r["baths_half"], r["year_built"]) == \
        (1893, 3, 2, 0, 1992)
    assert r["bsmt_finished_sf"] is None and r["basement"] == "yes"
    assert r["garage_type"] == "attached" and r["garage_stalls_est"] is None
    assert r["style"] == "Ranch" and r["units"] == 1 and r["single_family"]
    assert r["acres"] == pytest.approx(14995 / 43560, abs=1e-4)
    assert [s["date"] for s in r["sales"]] == ["2026-05-14"]          # MPROP conveyance folded in
    assert r["sales"][0]["validity"] == "valid" and r["sales"][0]["price"] == 510000
    assert not any("OWNER" in k.upper() for k in r)


def test_milwaukee_address_lookup_and_conveyance(tmp_path):
    src = _mke(tmp_path)
    r = src.lookup(None, "5331 N 37th Street, Milwaukee, WI 53209")
    assert r["parcel"] == "1920709000" and r["matched_by"] == "address"
    assert r["garage_type"] is None                                  # blank: unknown, not none
    old = [s for s in r["sales"] if s["date"] == "2019-03-01"][0]
    assert old["price"] == 100000 and old["validity"] is None and old["conveyance"] == "WD"
    # the garage lot at the same number is passed over; the range 6556-6558 matches
    d = src.lookup(None, "6556 N 43rd St")
    assert d["parcel"] == "1379904000" and d["units"] == 2 and not d["single_family"]
    assert src.lookup(None, "1 Nowhere Ave") is None


def test_milwaukee_files_cached_and_refreshed(tmp_path):
    fake = FakeOpenData()
    _mke(tmp_path, fake).lookup("0040013000")
    n = len(fake.calls)
    _mke(tmp_path, fake, today=date(2026, 12, 20)).lookup("0040013000")
    assert len(fake.calls) == n                                      # fresh: nothing fetched
    _mke(tmp_path, fake, today=date(2027, 1, 20)).lookup("0040013000")
    got = fake.calls[n:]
    assert any(u.endswith("mprop.csv") for u in got)                 # stale MPROP re-fetched
    assert not any(u.endswith("sales_2024.csv") for u in got)        # past years kept


def test_milwaukee_download_error_stops(tmp_path):
    with pytest.raises(AssessorBlocked):
        _mke(tmp_path, FakeOpenData(fail_on="mprop.csv")).lookup("0040013000")


# ------------------------------------------------------------------ Madison

MANLEY = {"Parcel": "081030312318", "Address": "1913 Manley St", "HouseNbr": 1913,
          "StreetDir": "", "StreetName": "Manley", "StreetType": "St", "Unit": "",
          "PropertyClass": "Residential", "PropertyUse": "Single family", "HomeStyle": "Ranch",
          "DwellingUnits": 1.0, "Stories": 1.0, "YearBuilt": 1954.0, "Bedrooms": 2.0,
          "FullBaths": 1.0, "HalfBaths": 0.0, "TotalLivingArea": 906.0, "FirstFloor": 906.0,
          "Basement": 906.0, "FinishedBasement": 386.0, "LotSize": 7749.32,
          "CurrentTotal": 315000.0, "OwnerName": "JANE Q PUBLIC", "ReportName1": "PUBLIC, JANE"}


class FakeLayer:
    def __init__(self, features=None, error=None):
        self.calls, self.features, self.error = [], features or {}, error

    def __call__(self, url, params):
        self.calls.append(params["where"])
        assert "Owner" not in params["outFields"] and "ReportName" not in params["outFields"]
        if self.error:
            return {"error": {"code": 400, "message": self.error}}
        for k, feats in self.features.items():
            if k in params["where"]:
                return {"features": [{"attributes": dict(a)} for a in feats]}
        return {"features": []}


def _mad(tmp_path, fake):
    return MAD.MadisonSource(tmp_path, log=lambda m: None, fetch=fake, pause=(0, 0))


def test_madison_parcel_lookup_record_and_cache(tmp_path):
    fake = FakeLayer({"081030312318": [MANLEY]})
    r = _mad(tmp_path, fake).lookup("0810-303-1231-8", "1913 Manley St")
    assert r["matched_by"] == "parcel" and r["source"] == MAD.SOURCE
    assert (r["gla_sf"], r["bsmt_finished_sf"], r["beds"], r["baths_full"], r["baths_half"],
            r["year_built"]) == (906, 386, 2, 1, 0, 1954)
    assert r["garage_type"] is None and r["sales"] == [] and r["single_family"]
    assert r["acres"] == pytest.approx(0.1779, abs=1e-4)
    cached = (tmp_path / "assessor" / "madison" / "081030312318.json").read_text()
    assert "JANE" not in cached and "Owner" not in cached
    again = _mad(tmp_path, fake).lookup("081030312318", "")
    assert again["gla_sf"] == 906 and len(fake.calls) == 1           # served from cache


def test_madison_address_fallback_and_miss(tmp_path):
    fake = FakeLayer({"HouseNbr = 1913 AND UPPER(StreetName) = 'MANLEY'": [MANLEY]})
    src = _mad(tmp_path, fake)
    r = src.lookup(None, "1913 Manley St, Madison, WI 53704")
    assert r["matched_by"] == "address" and r["parcel"] == "081030312318"
    assert src.lookup(None, "12 O'Neill Ave") is None
    assert any("O''NEILL" in w for w in fake.calls)                   # quote escaped
    assert src.lookup(None, "12 O'Neill Ave") is None and len(fake.calls) == 2   # miss cached


def test_madison_error_stops(tmp_path):
    with pytest.raises(AssessorBlocked):
        _mad(tmp_path, FakeLayer(error="Invalid query")).lookup("081030312318")


# ---------------------------------------------------------- choice and merge

def test_source_for():
    assert source_for("Elkhorn") == ("accurate", "Elkhorn")
    assert source_for(" Milwaukee ") == ("milwaukee", None)
    assert source_for("MADISON") == ("madison", None)
    assert source_for("Waukesha") is None and source_for("Sheboygan") is None
    assert source_for("Waukesha", "Elkhorn") == ("accurate", "Elkhorn")


class FakeSource:
    def __init__(self, recs):
        self.recs, self.calls = recs, []

    def lookup(self, parcel, address=""):
        self.calls.append((parcel, address))
        return self.recs.get(parcel)


def _set_city(cap, city):
    for d in cap["details"].values():
        if isinstance(d.get("address"), dict):
            d["address"]["cityName"] = city
    for c in cap.get("comparables") or []:
        for r in ((c.get("response") or {}).get("properties") or []):
            r["cityName"] = city
    return cap


def test_gather_picks_source_by_city(cap, tmp_path):
    cap = _set_city(copy.deepcopy(cap), "Milwaukee")
    t = targets(cap, "1000")
    rec = MKE.record_from(_csv_row(), [])
    rec.update(found=True, source=MKE.SOURCE)
    fake = FakeSource({t[0]["parcel"]: rec})
    recs = gather(cap, "1000", tmp_path, log=lambda m: None, clients={"milwaukee": fake})
    assert recs["1000"]["found"] and recs["1000"]["source_name"] == "milwaukee"
    cov = coverage(cap, "1000", recs)
    assert cov["subject_source"] == "milwaukee" and "City of Milwaukee" in cov["note"]


def _csv_row():
    import csv, io
    return next(csv.DictReader(io.StringIO(MKE.slim_mprop(MPROP))))


def test_gather_without_source_says_propstream_alone(cap, tmp_path):
    cap = _set_city(copy.deepcopy(cap), "Waukesha")
    msgs = []
    recs = gather(cap, "1000", tmp_path, log=msgs.append, clients={})
    assert recs == {} and any("no public assessor source" in m for m in msgs)
    cov = coverage(cap, "1000", recs)
    assert cov["subject_source"] is None and "PropStream alone" in cov["note"]


def test_merge_keeps_propstream_where_city_data_is_silent():
    rec = {**MKE.record_from(_csv_row(), []), "found": True}
    ch = Characteristics(gla_sf=1800, beds=4, baths_full=1, baths_half=1, bsmt_finished_sf=None,
                         garage_stalls=2, garage_type="detached", lot_acres=0.3, year_built=1990)
    out, src = merge_facts(ch, None, None, rec)
    assert out.gla_sf == 1893 and out.beds == 3 and src["gla_sf"] == "assessor"
    assert out.garage_type == "attached" and out.garage_stalls == 2   # stalls: PropStream
    assert src["garage_stalls"] == "PropStream" and out.bsmt_finished_sf is None


def test_assessor_unit_count_rejects_multi_unit(cap):
    cap = copy.deepcopy(cap)
    deal0 = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                       effective_date=EFF, extra={"condition": "C4"})
    c0 = deal0["candidates"][0]
    pid = c0["source_ids"]["propstream_id"]
    duplex = {**MKE.record_from(_csv_row(), []), "found": True, "units": 2,
              "land_use": "8820 two family", "sales": []}
    deal = build_deal(cap, subject_property_id="1000", purpose="offer", premise="arv",
                      effective_date=EFF, extra={"condition": "C4"}, assessor={pid: duplex})
    assert c0["comp_id"] not in {c["comp_id"] for c in deal["candidates"]}
    assert any("2 dwelling units" in r["reason"] for r in deal["candidates_rejected"])


def test_memo_names_the_fact_source():
    from comping.pipeline.memo import build_memo
    md = build_memo({"subject_address": "x", "fact_sources": {
        "note": "No public assessor source is wired for Waukesha: property facts are from "
                "PropStream alone (public record and MLS)."}})
    assert "Property facts: No public assessor source is wired for Waukesha" in md
