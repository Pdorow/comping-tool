"""Back-test tuning tools: one-fact override, dial what-ifs, listed-sale check."""
import json
from pathlib import Path

import pytest

from _synth import BT_EFF, holdout_deal
from comping.backtest import dials, pilot as bp
from comping.backtest.scorecard import listed_sale
from comping.models import Rate, RateTable
from comping.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


def _house(tmp_path, n=3):
    deal = holdout_deal(n)
    price = deal.pop("actual_price")
    deal.pop("actual_contract_date")
    f = tmp_path / "h"
    f.mkdir()
    (f / "deal.json").write_text(json.dumps(deal))
    sold = (BT_EFF.replace(day=1) if BT_EFF.day > 28 else BT_EFF).isoformat()
    (f / "answer.json").write_text(json.dumps({"price": price, "sold": sold,
                                               "property_id": "x"}))
    return f


def test_override_changes_one_fact_and_never_writes(tmp_path, store):
    f = _house(tmp_path)
    base = bp.run_house(f, store, rate=False)
    saved = (f / "result.json").read_text()
    r = bp.run_house(f, store, rate=False, override={"condition": "C2"})
    assert r["subject_condition"]["condition"] == "C2"
    assert (f / "result.json").read_text() == saved      # the saved result is untouched
    r2 = bp.run_house(f, store, rate=False, override={"gla_sf": 9000})
    assert r2["subject_facts"]["gla_sf"] == 9000
    assert base["subject_facts"]["gla_sf"] != 9000


def test_bath_guard_uses_check_value_caps_share_and_halves_the_half_bath():
    from comping.pipeline.rates_gate import _guard_baths
    rates = [Rate(line="bath_full", value=93742.0, source="derived", basis="fit"),
             Rate(line="bath_half", value=83634.0, source="derived", basis="fit"),
             Rate(line="gla", value=150.0, unit="usd_per_sf", source="derived")]
    fl = {"bath_full": {"weak_support": True, "check": {"value_usd": 39209.0}},
          "bath_half": {"weak_support": False, "check": {"value_usd": 1.0}}}
    info = {"lines": {}}
    _guard_baths(rates, fl, {"price_level": 380000.0}, info)
    v = {r.line: r.value for r in rates}
    assert v["bath_full"] == 30400.0                  # check value 39,209, then 8% of 380k
    assert v["bath_half"] == 15200.0                  # half a full bath
    assert v["gla"] == 150.0
    assert "grouped-data check" in info["lines"]["bath_full"]["guard"] or \
        "capped" in info["lines"]["bath_full"]["guard"]
    ok = [Rate(line="bath_full", value=12000.0, source="derived", basis="fit"),
          Rate(line="bath_half", value=5000.0, source="derived", basis="fit")]
    _guard_baths(ok, {"bath_full": {"weak_support": False}}, {"price_level": 300000.0},
                 {"lines": {}})
    assert [r.value for r in ok] == [12000.0, 5000.0]   # plausible rates untouched


def test_cap_shares_moves_the_excess_to_the_others():
    from comping.compute.reconcile import cap_shares
    w = cap_shares({"a": 0.8, "b": 0.1, "c": 0.1}, 0.5)
    assert w["a"] == pytest.approx(0.5) and w["b"] == pytest.approx(0.25)
    assert sum(w.values()) == pytest.approx(1.0)
    assert cap_shares({"a": 0.9, "b": 0.1}, 0.4) == {"a": 0.9, "b": 0.1}   # cannot cap 2 comps at 40%


def test_listing_status_tells_listed_from_deed_only():
    from datetime import date
    from comping.propstream.mapper import listing_status
    d = date(2026, 7, 30)
    assert listing_status({"type": "M+U"}, None, d)[0] is True
    assert listing_status({"type": "U", "daysOnMarket": 30,
                           "mlsListingDate": 1780000000000}, None, d)[0] is True
    listed, note = listing_status({"type": "U"}, {"mlsLastSaleDate": 1590753600000,
                                                 "mlsLastSaleAmount": 285000}, d, 234300)
    assert listed is False and "below its earlier listed sale" in note
    listed, note = listing_status({"type": "U"}, {}, d, 300000)
    assert listed is False and "below" not in note
    assert listing_status({}, None, d) == (None, None)


def test_deed_only_comp_is_down_weighted():
    import importlib
    rec = importlib.import_module("comping.compute.reconcile")
    from comping.models import Comp, GridRow
    comps = [Comp(comp_id=k, concessions_usd=0, contract_date_estimated=False,
                  listed=(False if k == "d" else True)) for k in ("a", "b", "d")]
    rows = [GridRow(comp_id=k, gross_pct=0.05) for k in ("a", "b", "d")]
    w, why = rec.weights(rows, comps)
    assert w["d"] < w["a"] and "deed-only" in why["d"]


def test_local_first_keeps_town_and_plat_when_three_exist():
    from comping.models import Comp, Subject
    from comping.pipeline import rank
    s = Subject(address="1 Main St, Elkhorn, WI 53121")
    near = [Comp(comp_id=f"n{i}", address=f"{i} A St, Elkhorn, WI", distance_mi=0.5) for i in range(3)]
    far = [Comp(comp_id="f", address="9 B St, Elkhorn, WI", distance_mi=1.6),
           Comp(comp_id="t", address="2 C St, Delavan, WI", distance_mi=0.4)]
    kept, rest, note = rank.local_first(near + far, s)
    assert len(kept) == 5 and not rest            # off since round 4
    with dials.whatif("local_first"):
        kept, rest, note = rank.local_first(near + far, s)
    assert {c.comp_id for c in kept} == {"n0", "n1", "n2"} and len(rest) == 2 and note
    kept, rest, note = rank.local_first(near[:2] + far, s)
    assert len(kept) == 4 and not rest            # too few local: widen, never no value


def test_dial_off_hides_lines_only_inside_the_block():
    t = RateTable(rates=[Rate(line="lot", value=0.05, unit="ratio"),
                         Rate(line="cond:C4->C3", value=8.0, unit="pct"),
                         Rate(line="time", value=0.1, unit="pct_per_month")])
    with dials.dial_off("condition"):
        assert t.get("cond:C4->C3") is None and t.get("lot") is not None
    with dials.dial_off("lot"):
        assert t.get("lot") is None and t.get("time") is not None
    assert t.get("cond:C4->C3") is not None


def test_listed_sale_tells_deed_only_transfers_apart(tmp_path):
    f = tmp_path / "s"
    f.mkdir()
    (f / "answer.json").write_text(json.dumps({"price": 1, "sold": "2026-07-30",
                                               "property_id": "9"}))

    def cap(mls_ms):
        (f / "capture.json").write_text(json.dumps({"details": {"9": {"mlsLastSaleDate": mls_ms}}}))
    cap(1785412800000)                  # 2026-07-30: the listed sale itself
    assert listed_sale(f) is True
    cap(1590753600000)                  # 2020 listing: the 2026 sale is deed only
    assert listed_sale(f) is False


def test_pick_rule_listed_only_and_fixer_pick():
    from datetime import date
    def row(pid, street, price, sqft, typ, ms):
        return {"id": pid, "propertyId": pid, "streetAddress": street, "cityName": "Elkhorn",
                "saleAmount": price, "lastSaleAmount": price, "saleDate": ms, "lastSaleDate": ms,
                "status": "SOLD", "type": typ, "livingSquareFeet": sqft, "squareFeet": sqft,
                "landUse": "Single Family Residential", "residentialUnits": 1}
    ms = 1785412800000                                # 2026-07-30
    rows = [row("1", "1 A St", 300000, 1500, "M", ms), row("2", "2 B St", 250000, 1600, "M", ms - 864e5),
            row("3", "3 C St", 210000, 1500, "U", ms - 2 * 864e5)]
    area = {"towns": ["elkhorn"], "price": [200000, 500000], "exclude": [], "listed_only": True}
    lo, hi = date(2026, 4, 1), date(2026, 10, 1)
    assert bp.why_not(rows[2], area, lo, hi).startswith("not a listed sale")
    chosen, ok = bp.pick(rows, area, 7, lo, hi)
    assert len(ok) == 2 and chosen["property_id"] == "2"           # last of 2 (7th or the last)
    chosen, _ = bp.pick(rows, dict(area, pick="fixer"), 7, lo, hi)
    assert chosen["property_id"] == "2"                             # lowest $/sf: 156 vs 200
    chosen, ok = bp.pick(rows, dict(area, listed_only=False), 7, lo, hi)
    assert len(ok) == 3


def test_pick_rule_rejects_unit_numbers():
    from datetime import date
    r = {"streetAddress": "129 S Curtis St #1121", "cityName": "Lake Geneva"}
    assert bp.why_not(r, {"towns": ["lake geneva"]}, date(2026, 1, 1),
                      date(2026, 12, 1)).startswith("unit number")


def test_strict_words_keeps_soft_phrases_from_overriding_praise():
    import comping.condition_fallback as cf
    praise = "Move in NOW! Gorgeous floors. Bring your ideas. Sold As-Is."
    strong = "Diamond in the rough, needs TLC. Newer roof."
    new, note = cf.listing_check("C4", "photos", praise)
    assert new == "C4" and note.startswith("flag only")             # round 4: on
    assert cf.listing_check("C4", "photos", strong)[0] == "C5"
    # round 5: soft words with no praise still need the photos to agree
    assert cf.listing_check("C4", "photos", "Sold as-is. Bring your ideas.")[0] == "C4"
    assert cf.listing_check("C4", "photos", "Sold as-is. Bring your ideas.",
                            dated="fully_dated")[0] == "C4"     # DATED_STEP off
    with dials.dial_off("strict_words"):
        assert cf.listing_check("C4", "photos", praise)[0] == "C5"  # the round-3 rule
    assert cf.STRICT_WORDS is True
    assert cf.strong_distress(praise) == []
    assert "needs TLC" in " ".join(cf.strong_distress(strong)) or cf.strong_distress(strong)


def test_market_answer_rejects_comp_only_listings_and_duplexes(tmp_path):
    from comping.backtest.scorecard import market_answer
    f = tmp_path / "m"
    f.mkdir()
    (f / "answer.json").write_text(json.dumps({"price": 1, "sold": "2026-09-17",
                                               "property_id": "9"}))

    def cap(text):
        (f / "capture.json").write_text(json.dumps({"details": {"9": {
            "mlsLastSaleDate": 1789700000000, "details": text}}}))
    cap("1- Party Listing - For comp purposes only.")
    assert market_answer(f)[0] is False
    cap("This duplex is a rare find with two spacious units.")
    assert "duplex" in market_answer(f)[1]
    cap("Charming ranch with a big yard.")
    assert market_answer(f) == (True, None)


# ---------------------------------------------------------------- round 4

def _ch(**k):
    from comping.models import Characteristics
    return Characteristics(**k)


def test_size_conflict_keeps_above_grade_and_counts_rest_as_basement():
    from comping.propstream import mapper
    ch = _ch(gla_sf=1700, gla_basis="above_grade", bsmt_total_sf=760)
    det = {"details": "The recently finished lower level adds valuable square footage."}
    rec = {"found": True, "gla_sf": 2272}
    m, src = mapper.merge_facts(ch, None, det, rec)
    assert m.gla_sf == 1700 and m.bsmt_finished_sf == 572
    assert "counts the finished lower level" in src["gla_sf"]
    assert "size conflict" in src["bsmt_finished_sf"]
    m, src = mapper.merge_facts(ch, None, {"details": "Cute ranch."}, rec)
    assert m.gla_sf == 2272                    # no sign of a finished lower level


def test_missing_basement_from_mls_total_when_assessor_fails():
    from comping.propstream import mapper
    ch = _ch(gla_sf=1140, gla_basis="above_grade", total_finished_sf=2280)
    m, src = mapper.merge_facts(ch, None, {}, {"found": False, "failed": "madison"})
    assert m.bsmt_finished_sf == 1140 and "MLS total" in src["bsmt_finished_sf"]
    m, src = mapper.merge_facts(ch, None, {}, {"found": True, "gla_sf": 1140,
                                               "bsmt_finished_sf": 0})
    assert m.bsmt_finished_sf == 0             # the assessor's figure stands


def test_not_market_sale_words():
    from comping.propstream import mapper
    assert "comps only" in mapper.not_market_sale({"details": "1- Party Listing - For comp purposes only."})
    assert "duplex" in mapper.not_market_sale({"details": "This duplex is a rare find."})
    assert "duplex" in mapper.not_market_sale({"details": "Great 2-unit with upper and lower flats"})
    assert mapper.not_market_sale({"details": "Charming ranch; walk up/down to the park."}) is None
    assert mapper.not_market_sale({}) is None


def test_honesty_caps():
    from comping.compute.honesty import honesty_caps
    from comping.models import Comp
    comps = [Comp(comp_id=k, characteristics=_ch(lot_acres=lot, gla_sf=1800))
             for k, lot in (("a", 0.3), ("b", 0.4), ("c", 0.45))]
    w = {"a": 0.34, "b": 0.33, "c": 0.33}
    cap, why, flags, wide = honesty_caps(_ch(lot_acres=1.4, gla_sf=1990), comps, w)
    assert cap == "D" and wide and "3 times" in flags[0]
    cap, why, flags, wide = honesty_caps(_ch(lot_acres=0.3, gla_sf=1800), comps, w)
    assert cap is None and not why and not wide
    w1 = {"a": 0.64, "b": 0.2, "c": 0.16}
    cap, why, _, _ = honesty_caps(_ch(lot_acres=0.3, gla_sf=1800), comps, w1,
                                  adjusted={"a": 400000, "b": 330000, "c": 340000})
    assert cap == "D" and "one carrying 64%" in why[0]
    cap, _, _, _ = honesty_caps(_ch(lot_acres=0.3, gla_sf=1800), comps, w1,
                                adjusted={"a": 335000, "b": 330000, "c": 340000})
    assert cap is None                         # the others agree with it
    cap, why, _, _ = honesty_caps(_ch(lot_acres=0.3, gla_sf=1800), comps, w,
                                  condition_conflict="photos said C4 ...")
    assert cap == "D"
    cap, why, _, _ = honesty_caps(_ch(lot_acres=0.3, gla_sf=1800), comps, w, fact_sources={
        "gla_sf": "PropStream above-grade size (the assessor's 2,272 counts the finished lower level)"})
    assert cap == "C"


def test_assessor_errors_retry_twice_then_mark_failed_and_carry_on():
    from comping.assessor import gather as g
    from comping.assessor.accurate import AssessorBlocked

    class Flaky:
        calls = 0

        def lookup(self, parcel, address):
            Flaky.calls += 1
            raise AssessorBlocked("Madison parcel layer error: {'code': 400}")

        def __exit__(self, *a):
            pass
    cap = {"x": 1}
    tg = [{"pid": str(i), "city": "Madison", "parcel": None, "address": f"{i} A St",
           "kind": "area"} for i in range(4)]
    slept, logs = [], []
    orig = (g.targets, g.source_for, g.adds_nothing, g._is_cached, g.municipality_names
            if hasattr(g, "municipality_names") else None)
    g.targets = lambda c, s: tg
    g.source_for = lambda city, m, n: ("madison", None)
    g.adds_nothing = lambda name, t: False
    g._is_cached = lambda *a: False
    try:
        recs = g.gather(cap, "0", Path("."), log=logs.append, clients={"madison": Flaky()},
                        sleep=slept.append)
    finally:
        g.targets, g.source_for, g.adds_nothing, g._is_cached = orig[:4]
    assert Flaky.calls == 3 and slept == [15.0, 45.0]
    assert all(r.get("failed") == "madison" for r in recs.values()) and len(recs) == 4
    assert any("marked failed" in m for m in logs)

    class Blocked(Flaky):
        def lookup(self, parcel, address):
            raise AssessorBlocked("portal returned a CAPTCHA page at https://x")
    g.targets = lambda c, s: tg
    g.source_for = lambda city, m, n: ("madison", None)
    g.adds_nothing = lambda name, t: False
    g._is_cached = lambda *a: False
    try:
        with pytest.raises(AssessorBlocked):
            g.gather(cap, "0", Path("."), log=logs.append, clients={"madison": Blocked()},
                     sleep=slept.append)
    finally:
        g.targets, g.source_for, g.adds_nothing, g._is_cached = orig[:4]


def test_pick_by_text_fixer_and_screen():
    rows = [{"rank": i + 1, "property_id": str(i), "address": f"{i} A St, X",
             "sold": "2026-09-01", "price": 300000.0} for i in range(12)]
    texts = {"0": "Lovely ranch, move-in ready.", "1": "This duplex is a rare find.",
             "2": "Diamond in the rough! Needs TLC.", "6": "1- Party Listing - for comp purposes only.",
             "7": "Bright colonial."}
    read = lambda r: {"details": texts.get(r["property_id"], "Nice house."),
                      "mlsListingDate": 1785603600000}
    got, log = bp.pick_by_text(rows, 7, "fixer_words", read)
    assert got["property_id"] == "2" and "fixer by listing words" in got["how"]
    got, log = bp.pick_by_text(rows, 7, None, read)
    assert got["property_id"] == "7" and log[0]["bad"].startswith("listing entered")
    no_fix = lambda r: {"details": "Nice house.", "mlsListingDate": 1785603600000}
    got, log = bp.pick_by_text(rows, 7, "fixer_words", no_fix)
    assert got["property_id"] == "6" and got["how"].startswith("no strong distress")
    assert len(log) <= bp.MAX_OPEN
    got, _ = bp.pick_by_text(rows, 7, None, lambda r: None)       # nothing can be opened
    assert got is None


def test_match_suggestion_grid_letter_house_numbers():
    from comping.propstream.runner import match_suggestion
    assert match_suggestion("W4748 Overlook Dr, Elkhorn, WI", ["W4748 Overlook Dr, Elkhorn, WI 53121"]) == 0
    assert match_suggestion("4748 Overlook Dr, Elkhorn, WI", ["W4748 Overlook Dr, Elkhorn, WI 53121"]) is None
    assert match_suggestion("415 Sunny Hill Dr, Elkhorn", ["415 Sunny Hill Dr, Elkhorn, WI"]) == 0


# ------------------------------------------------------------------ round 5

def test_basement_conflict_uses_mls_total_when_listing_mentions_a_basement():
    from comping.propstream import mapper
    ch = _ch(gla_sf=866, gla_basis="above_grade", total_finished_sf=1732)
    rec = {"found": True, "gla_sf": 866, "bsmt_finished_sf": 0}
    m, src = mapper.merge_facts(ch, None, {"details": "Finished lower level with rec room."}, rec)
    assert m.bsmt_finished_sf == 0 and mapper.BSMT_CONFLICT in src["bsmt_finished_sf"]
    assert "866 sq ft over" in src["bsmt_finished_sf"]          # flagged, figure kept
    m, src = mapper.merge_facts(ch, None, {"details": "Full basement for storage."}, rec)
    assert mapper.BSMT_CONFLICT not in str(src.get("bsmt_finished_sf"))   # not finished wording
    tight = _ch(gla_sf=866, gla_basis="above_grade", total_finished_sf=880)
    m, src = mapper.merge_facts(tight, None, {"details": "Finished lower level."}, rec)
    assert mapper.BSMT_CONFLICT not in str(src.get("bsmt_finished_sf"))   # within 3%


def test_basement_conflict_caps_grade():
    from comping.compute.honesty import honesty_caps
    from comping.models import Comp
    from comping.propstream import mapper
    comps = [Comp(comp_id=k, characteristics=_ch(lot_acres=0.2, gla_sf=1500)) for k in "abc"]
    cap, why, flags, _ = honesty_caps(_ch(lot_acres=0.2, gla_sf=1500), comps,
                                      {"a": .34, "b": .33, "c": .33},
                                      fact_sources={"bsmt_finished_sf": "MLS total ... ("
                                                    + mapper.BSMT_CONFLICT + ")"})
    assert cap == "C" and "finished basement" in why[0]


def test_dated_wording_needs_fully_dated_photos_and_mechanicals_are_not_praise():
    from comping.condition_fallback import dated_words, listing_check
    t = ("Unlock the potential in this Cape Cod! Hardwood floors waiting beneath the carpet. "
         "Many newer windows and a newer furnace. Add your own style and updates over time.")
    assert dated_words(t)
    new, note = listing_check("C4", "photos", t, dated="fully_dated")
    assert new == "C4" and "flag only: dated" in note           # DATED_STEP off: a flag
    import comping.condition_fallback as cf
    cf.DATED_STEP = True
    try:
        new, note = listing_check("C4", "photos", t, dated="fully_dated")
        assert new == "C5" and note.startswith("dated:")
        assert cf.listing_check("C4", "photos", "Sold as-is. Bring your ideas.",
                                dated="fully_dated")[0] == "C5"
        assert listing_check("C4", "photos", "Bring your vision! Newer furnace and roof.",
                             dated="fully_dated")[0] == "C5"     # mechanicals are no praise
    finally:
        cf.DATED_STEP = False
    new, note = listing_check("C4", "photos", t, dated="partly_dated")
    assert new == "C4" and note is None         # photos do not agree: no change
    praised = t + " Updated kitchen with quartz counters."
    assert listing_check("C4", "photos", praised, dated="fully_dated")[0] == "C4"
    assert not dated_words(praised)
    # soft words alone move nothing without the photos; with fully dated photos they do,
    # and mechanicals (newer furnace, roof) are no praise that would block it
    soft = "Bring your vision! Newer furnace and roof."
    new, note = listing_check("C4", "photos", soft)
    assert new == "C4" and note.startswith("flag only")



def test_rater_v2_reads_finish_datedness():
    from comping.vision.rater import PROMPT_VERSION, load_prompt, validate_rating
    assert PROMPT_VERSION == "v2" and "dated_level" in load_prompt()
    base = {"condition_rating": "C4", "finish_tier": "original", "quality_q": "Q4",
            "coverage": {"kitchen": True, "baths_shown": 1, "living": True, "basement": False,
                         "exterior": True},
            "condition_confidence": "photos", "rationale": [], "data_checks": []}
    r = validate_rating(dict(base, dated_level="fully_dated",
                             finish_eras={"kitchen_era": "before_1990", "baths_era": "before_1990",
                                          "flooring_era": "1990_2009"}))
    assert r["dated_level"] == "fully_dated"
    assert "dated_level" not in validate_rating(dict(base))      # a v1 rating still validates
    with pytest.raises(ValueError):
        validate_rating(dict(base, dated_level="ancient"))


def test_needs_dated_read_only_for_dated_listings_with_v1_ratings():
    from comping.models import Comp
    from comping.pipeline.run import needs_dated_read
    from datetime import date
    c = Comp(comp_id="x", remarks="Unlock the potential! Bring your vision.",
             remarks_date=date(2026, 5, 1), closing_date=date(2026, 6, 1))
    v1 = {"rating": {"condition_rating": "C4"}, "rating_status": "auto"}
    assert needs_dated_read(c, v1)
    assert not needs_dated_read(c, {"rating": {"condition_rating": "C4", "dated_level": "current"},
                                    "rating_status": "auto"})
    assert not needs_dated_read(c, dict(v1, rating_status="human_reviewed"))
    c.remarks = "Move-in ready ranch, updated kitchen."
    assert not needs_dated_read(c, v1)


def test_municipality_from_parcel_record_and_nearest_neighbours():
    from comping.propstream import mapper
    det = {"jurisdiction": "WEST ALLIS", "address": {"cityName": "Milwaukee"},
           "latitude": 43.0, "longitude": -88.0}
    assert mapper.municipality(det) == "West Allis"
    assert mapper.municipality({"jurisdiction": "CITY OF MADISON"}) == "Madison"
    assert mapper.municipality({"jurisdiction": "TOWN OF DELAVAN"}) == "Town of Delavan"
    assert mapper.municipality({"address": {"cityName": "Elkhorn"}}) == "Elkhorn"
    details = {str(i): dict(det, latitude=43.0 + i * 0.001) for i in range(3)}
    # settled: comps and area sales group by the postal city
    assert mapper.COMP_TOWN_FROM_PARCEL is False
    assert mapper.comp_town(det) == "Milwaukee"
    find = mapper.town_finder(details)
    assert find(None, {"cityName": "Milwaukee", "latitude": 43.0005, "longitude": -88.0}) == "Milwaukee"
    assert find(det, None) == "Milwaukee"
    old = mapper.COMP_TOWN_FROM_PARCEL
    try:
        mapper.COMP_TOWN_FROM_PARCEL = True
        find = mapper.town_finder(details)
        assert find(None, {"cityName": "Milwaukee", "latitude": 43.0005, "longitude": -88.0}) == "West Allis"
        assert find(None, {"cityName": "Milwaukee", "latitude": 43.2, "longitude": -88.0}) == "Milwaukee"
    finally:
        mapper.COMP_TOWN_FROM_PARCEL = old


def test_shrunk_trend_for_old_comps():
    from comping.pipeline import rates_gate
    from comping.pipeline.run import old_comp_rates
    _, _, info = rates_gate.decide_time({}, [{"x": 1}], BT_EFF, 6.0, trend={
        "n": 40, "rate_pct_per_month": 0.6, "t_stat": 1.5, "std_err": 0.4, "usable": True})
    assert 0.3 < info["shrunk_rate_pct_per_month"] < 0.6
    rt = RateTable(rates=[Rate(line="time", value=0.0, unit="pct_per_month", source="derived")])
    new = old_comp_rates(rt, {"time": info, "time_series": None})
    assert new.get("time").value == info["shrunk_rate_pct_per_month"]
    assert old_comp_rates(RateTable(rates=[Rate(line="time", value=0.4, unit="pct_per_month",
                                                source="derived")]), {"time": info,
                                                                     "time_series": None}) is None


def test_confidence_label_counts_doubt_not_range_width():
    from comping.compute.confidence import evidence, label_of, range_floor
    from comping.models import Comp, GridRow
    used = [Comp(comp_id=k, characteristics=_ch(style="ranch"), distance_mi=0.4,
                 rating_status="auto", condition_confidence="photos") for k in "abcde"]
    rows = [GridRow(comp_id=k, sale_price=300000, adjusted=300000 + i * 3000, gross=15000,
                    months=4) for i, k in enumerate("abcde")]
    w = {k: 0.2 for k in "abcde"}
    ev = evidence(used, rows, w, subject_style="ranch", subject_confidence="photos",
                  point=306000)
    assert ev["label"] == "High" and ev["doubt"] <= 4
    ev2 = evidence(used[:3], rows[:3], {"a": .5, "b": .3, "c": .2}, subject_style="ranch",
                   subject_confidence="inferred_weak", condition_conflict="photos said C4",
                   default_lines=3, point=303000,
                   sanity=[{"failed": True}])
    assert ev2["label"] == "Low"
    assert label_of(4) == "High" and label_of(5) == "Fair" and label_of(7) == "Low"
    assert range_floor(0) < range_floor(6)


def test_pick_by_text_fixer_dated_reads_the_whole_window():
    rows = [{"rank": i + 1, "property_id": str(i), "address": f"{i} A St, X",
             "sold": "2026-09-01", "price": 300000.0} for i in range(50)]
    texts = {"20": "Unlock the potential! Original kitchen.", "35": "Handyman special, needs work."}
    read = lambda r: {"details": texts.get(r["property_id"], "Nice house."),
                      "mlsListingDate": 1785603600000}
    got, log = bp.pick_by_text(rows, 7, "fixer_dated", read)
    assert got["property_id"] == "35" and "fixer" in got["how"]
    texts.pop("35")
    got, log = bp.pick_by_text(rows, 7, "fixer_dated", read)
    assert got["property_id"] == "20" and got["how"].startswith("dated")
    got, log = bp.pick_by_text(rows, 7, "fixer_dated",
                               lambda r: {"details": "Nice.", "mlsListingDate": 1785603600000})
    assert got["property_id"] == "6" and "40 listings" in got["how"]
