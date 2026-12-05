"""Pure helpers of the PropStream browser runner (no browser, no network)."""
from datetime import date

import pytest

from comping.propstream import runner as R


def test_slugify():
    assert R.slugify("866 Steven St, Sun Prairie, WI") == "866-steven-st-sun-prairie-wi"
    assert R.slugify("  ") == "deal"


def test_classify_response():
    base = "https://app.propstream.com/eqbackend/resource/auth/ps4/property"
    assert R.classify_response("GET", base + "/123?m=F") == {"kind": "detail", "id": "123", "m": "F"}
    assert R.classify_response("GET", base + "/456?m=G")["id"] == "456"
    assert R.classify_response("POST", base + "/comparables") == {"kind": "comparables"}
    assert R.classify_response("GET", base + "/comparables") is None
    assert R.classify_response("GET", base + "/123") is None
    assert R.classify_response("GET", "https://images.propstream.com/a/1") is None


def test_property_id_from_url():
    assert R.property_id_from_url("https://app.propstream.com/search/98765") == "98765"
    assert R.property_id_from_url("https://app.propstream.com/search/98765?x=1") == "98765"
    assert R.property_id_from_url("https://app.propstream.com/search") is None


@pytest.mark.parametrize("url,text,frames,want", [
    ("https://app.propstream.com/search", "Comparables", [], "app"),
    ("https://login.propstream.com/?prompt=login", "Sign in", [], "login"),
    ("https://app.propstream.com/search", "", ["https://www.google.com/recaptcha/api2/anchor"], "captcha"),
    ("https://app.propstream.com/search", "Please verify you are a human", [], "captcha"),
    ("https://example.com/", "", [], "unknown"),
])
def test_classify_page(url, text, frames, want):
    assert R.classify_page(url, text, frames) == want


def test_sqft_band_and_dates():
    assert R.sqft_band(1500, 0.20) == (1200, 1800)
    assert R.sqft_band(None, 0.2) == (None, None)
    assert R.months_back(date(2026, 12, 5), 12) == date(2025, 12, 5)
    assert R.months_back(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert R.ui_date(date(2026, 1, 2)) == "01/02/2026"


def _row(pid, sf, lat, lon, t="M", d=1_760_000_000_000):
    return {"id": pid, "type": t, "squareFeet": sf, "latitude": lat, "longitude": lon,
            "lastSaleDate": d}


def test_sold_sales_merges_m_and_p_and_drops_subject():
    rows = [_row(1, 1500, 43.0, -89.0, "M"), _row(1, 1500, 43.0, -89.0, "P"),
            _row(2, 1400, 43.0, -89.0), _row(99, 1500, 43.0, -89.0)]
    assert sorted(r["id"] for r in R.sold_sales(rows, "99")) == [1, 2]


def test_rank_rows_prefers_size_and_distance():
    subject = {"id": "99", "gla": 1500, "lat": 43.0, "lon": -89.0}
    rows = [_row(1, 1500, 43.0, -89.0),        # same size, same spot
            _row(2, 1500, 43.02, -89.0),       # same size, ~1.4 mi
            _row(3, 1900, 43.0, -89.0),        # much larger, same spot
            _row(4, 1550, 43.001, -89.0)]      # close in both
    got = [r["id"] for r in R.rank_rows(rows, subject, 3)]
    assert got == [1, 4, 3]
    assert len(R.rank_rows(rows, subject, 10)) == 4


def test_recorder_strips_pii_and_unwraps_rows():
    rec = R.Recorder()
    rec.add({"kind": "detail", "id": "5"}, {"id": 5, "ownerName": "X", "nested": {"sellerPhone": 1, "a": 2}})
    rec.add({"kind": "comparables"}, {"comparables": [{"id": 7, "agentName": "Y"}]},
            '{"subjectPropertyId": 5, "mailingZip": "1"}')
    cap = rec.capture()
    assert cap["details"]["5"] == {"id": 5, "nested": {"a": 2}}
    assert cap["comparables"][0] == {"body": {"subjectPropertyId": 5}, "rows": [{"id": 7}]}


def test_load_extra(tmp_path):
    p = tmp_path / "x.yaml"
    p.write_text("interior_seen: true\ncondition: C4\n")
    assert R.load_extra(str(p)) == {"interior_seen": True, "condition": "C4"}
    assert R.load_extra(None) == {}
    p.write_text("- a\n")
    with pytest.raises(ValueError):
        R.load_extra(str(p))


def test_match_suggestion():
    texts = ["866 Stevens Ave, Madison, WI", "866 Steven St, Sun Prairie, WI 53590"]
    assert R.match_suggestion("866 Steven St, Sun Prairie, WI", texts) == 1
    assert R.match_suggestion("868 Steven St, Sun Prairie, WI", texts) is None
    assert R.match_suggestion("Sun Prairie, WI", texts) is None


def test_filter_values_and_body_matches():
    want = R.filter_values(date(2025, 12, 5), date(2026, 12, 5), (985, 1479), 0.5)
    assert want == {"saleDateMin": "12/05/2025", "saleDateMax": "12/05/2026",
                    "distanceFromSubjectMax": "0.5", "squareFeetMin": "985",
                    "squareFeetMax": "1479"}
    # the app sends dates as epoch ms (time of day included) and distance as text
    body = {"saleDateMin": 1764945742537, "saleDateMax": 1796481742537,
            "distanceFromSubjectMax": "0.5", "squareFeetMin": 985, "squareFeetMax": 1479}
    assert R.body_matches(body, want)
    assert not R.body_matches({**body, "distanceFromSubjectMax": "2"}, want)
    assert not R.body_matches({**body, "saleDateMin": 1749130942000}, want)
    assert "squareFeetMin" not in R.filter_values(date(2026, 1, 1), date(2026, 2, 1), (None, None), 2)


def test_area_windows_and_split():
    w = R.area_windows(date(2026, 12, 5), 18)
    assert w == [(date(2026, 6, 5), date(2026, 12, 5)), (date(2025, 12, 5), date(2026, 6, 4)),
                 (date(2025, 6, 5), date(2025, 12, 4))]
    assert R.area_windows(date(2026, 12, 5), 12)[-1][0] == date(2025, 12, 5)
    newer, older = R.split_window(date(2026, 6, 5), date(2026, 12, 5))
    assert newer[1] == date(2026, 12, 5) and older[0] == date(2026, 6, 5)
    assert older[1] + (newer[0] - older[1]) == newer[0] and (newer[0] - older[1]).days == 1


def test_rank_rows_uses_app_distance_field():
    subject = {"id": "99", "gla": 1500, "lat": None, "lon": None}
    rows = [{**_row(1, 1500, None, None), "distanceFromSubject": 1.8},
            {**_row(2, 1500, None, None), "distanceFromSubject": 0.1}]
    assert [r["id"] for r in R.rank_rows(rows, subject, 2)] == [2, 1]


def test_rank_rows_skips_non_single_family():
    subject = {"id": "99", "gla": 1500, "lat": 43.0, "lon": -89.0}
    rows = [{**_row(1, 1500, 43.0, -89.0), "landUse": "Condominium (Residential)"},
            {**_row(2, 1500, 43.01, -89.0), "landUse": "Single Family Residential"},
            {**_row(3, 1500, 43.0, -89.0), "landUse": "Commercial (General)"}]
    assert [r["id"] for r in R.rank_rows(rows, subject, 5)] == [2]
