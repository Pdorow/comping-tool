"""Lot size line, neighborhood preference and weak conditions in ranking
(3457 Whytecliff fixes 3a, 3b and 4)."""
import copy
import math
from datetime import date

import numpy as np
import pytest

from _synth import FakeRater, arv_deal
from comping.compute import rates as R
from comping.models import Characteristics, Comp, Subject
from comping.pipeline.rank import neighborhood_parts, plat_root, score_comp, street_of
from comping.pipeline.run import run_deal
from comping.store import Store

EFF = date(2026, 12, 1)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


# ------------------------------------------------------------ lot size

def _sales(n=300, e_lot=0.10, seed=1, lot_known=True):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        g = float(rng.uniform(1200, 2600))
        lot = float(np.exp(rng.uniform(np.log(0.15), np.log(1.5))))
        p = 400000 * (g / 1800) ** 0.7 * (lot / 0.4) ** e_lot * math.exp(rng.normal(0, 0.05))
        out.append({"date": "2026-10-01", "price": round(p, -2), "gla_sf": g,
                    "baths_full": int(rng.integers(1, 4)), "baths_half": int(rng.integers(0, 2)),
                    "garage_stalls": int(rng.integers(1, 4)),
                    "bsmt_finished_sf": float(rng.choice([0, 400, 800])),
                    "condition": "C3", "year_built": int(rng.integers(1960, 2020)),
                    "lot_acres": lot if lot_known else None})
    return out


def test_lot_elasticity_is_measured_and_shrunk():
    fr = R.feature_rates(_sales(), effective_date=EFF)
    lot = fr["lot"]
    assert lot["usable"]
    assert 0.06 < lot["raw"] < 0.14
    assert lot["elasticity"] <= min(lot["raw"], R.LOT_MAX_ELASTICITY)   # shrunk and capped
    small = R.feature_rates(_sales(e_lot=0.03), effective_date=EFF)["lot"]
    assert small["usable"] and small["elasticity"] < small["raw"]       # shrunk toward zero


def test_lot_not_measurable_without_lot_data():
    fr = R.feature_rates(_sales(lot_known=False), effective_date=EFF)
    assert not fr["lot"]["usable"] and "not known" in fr["lot"]["reason"]


def test_lot_factor_caps_and_dead_band():
    assert R.lot_factor(0.30, 0.28) is None                     # within 15%
    assert R.lot_factor(5.0, 0.25) == pytest.approx(math.log(3.0))   # 2 ac and 3x
    assert R.lot_factor(0.57, 0.25) == pytest.approx(math.log(0.57 / 0.25))
    assert R.lot_factor(None, 0.3) is None


def _lot_deal(subject_lot, comp_lot, attachment="detached"):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["lot_acres"] = subject_lot
        deal["subject"][k]["attachment"] = attachment
    for c in deal["candidates"]:
        c["characteristics"]["lot_acres"] = comp_lot
        c["characteristics"]["attachment"] = attachment
    deal["best_effort"] = True
    return deal


def test_lot_line_in_the_grid_and_not_for_twin_homes(store):
    out = run_deal(_lot_deal(0.6, 0.25), store, rater=FakeRater(), rate=False)
    b = out["arv"] or out["market_as_is"]
    ln = [l for l in b["comps"][0]["lines"] if l["line"] == "lot"]
    assert ln and ln[0]["amount"] > 0 and "0.60 vs 0.25 acres" in ln[0]["note"]
    out = run_deal(_lot_deal(0.6, 0.25, "zero_lot_line"), store, rater=FakeRater(), rate=False)
    b = out["arv"] or out["market_as_is"]
    assert all(l["line"] != "lot" for c in b["comps"] for l in c["lines"])


# ------------------------------------------------------------ neighborhood

def test_plat_roots_and_streets():
    assert plat_root("FIRST ADDITION TO FOXMOOR HILLS") == plat_root("FOXMOOR HILLS")
    assert plat_root("WESTWYNDE II") == "WESTWYNDE"
    assert plat_root("CERTIFIED SURV MAP 9084") == ""
    assert street_of("3519 Swansee Rdg, Sun Prairie, WI") == "swansee rdg"


def _subj():
    return Subject(address="3457 Whytecliff Way, Sun Prairie, WI",
                   subdivision="FIRST ADDITION TO FOXMOOR HILLS", condition="C3",
                   characteristics=Characteristics(gla_sf=1900, year_built=1993,
                                                   lot_acres=0.57, attachment="detached"))


def _c(cid, **kw):
    ch = kw.pop("ch", {})
    return Comp(comp_id=cid, sale_price=600000, closing_date=date(2026, 9, 1),
                characteristics=Characteristics(gla_sf=1900, attachment="detached", **ch), **kw)


def test_same_neighborhood_outranks_a_newer_tract_of_small_lots():
    s = _subj()
    near = _c("fox", address="3519 Swansee Rdg, Sun Prairie", subdivision="FOXMOOR HILLS",
              distance_mi=0.23, ch={"year_built": 1988, "lot_acres": 0.6})
    tract = _c("bella", address="404 Bella Way, Sun Prairie", subdivision="IRONWOOD ESTATES",
               distance_mi=0.33, ch={"year_built": 2018, "lot_acres": 0.2})
    p = neighborhood_parts(near, s, "as_is")
    assert p == {"related_plat": 1.5, "very_near": 1.0, "same_era": 1.0, "similar_lot": 0.5}
    q = neighborhood_parts(tract, s, "as_is")
    assert q == {"different_era": -1.5, "different_lot": -1.0}
    assert score_comp(near, s, "as_is", EFF)[0] > score_comp(tract, s, "as_is", EFF)[0] + 5


def test_assessor_only_condition_counts_a_quarter():
    s = _subj()
    a = _c("a", condition="C3", rating_status="assessor_prior", distance_mi=1.5)
    b = _c("b", condition="C3", rating_status="auto", distance_mi=1.5)
    pa, pb = score_comp(a, s, "as_is", EFF)[1], score_comp(b, s, "as_is", EFF)[1]
    assert pa["condition_match"] == 0.75 and pb["condition_match"] == 3.0
    # a near same-era comp whose condition is from the card outranks a far,
    # different-era one with a matching assessor condition
    close = _c("c", condition="C4", rating_status="assessor_prior", distance_mi=0.2,
               ch={"year_built": 1990, "lot_acres": 0.55})
    far = _c("d", condition="C3", rating_status="assessor_prior", distance_mi=1.8,
             ch={"year_built": 2019, "lot_acres": 0.2})
    assert score_comp(close, s, "as_is", EFF)[0] > score_comp(far, s, "as_is", EFF)[0]
