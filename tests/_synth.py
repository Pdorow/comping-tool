"""Synthetic deal generator for pipeline / back-test / CLI tests.

A known "true" pricing function (additive features + condition + a linear
market trend) plus noise. All numbers here are synthetic test fixtures, not
market rates; they live only under tests/.
"""
from __future__ import annotations

import copy
import random
from datetime import date, timedelta
from pathlib import Path

EFF = date(2026, 6, 1)
DPM = 30.44
TRUE = {"base": 60000.0, "gla": 90.0, "bath_full": 9000.0, "bath_half": 4000.0,
        "bsmt": 25.0, "garage": 8000.0}
COND_VALUE = {"C1": 60000.0, "C2": 30000.0, "C3": 0.0, "C4": -25000.0, "C5": -55000.0,
              "C6": -90000.0}
TREND = 0.5  # % per month, linear

# The "true" rates expressed as starter-sheet rows (deal["rates"]).
TRUE_RATE_ROWS = [
    {"line": "gla", "value": TRUE["gla"], "unit": "usd_per_sf", "basis": "test fixture"},
    {"line": "bath_full", "value": TRUE["bath_full"], "unit": "usd", "basis": "test fixture"},
    {"line": "bath_half", "value": TRUE["bath_half"], "unit": "usd", "basis": "test fixture"},
    {"line": "bsmt_finish", "value": TRUE["bsmt"], "unit": "usd_per_sf", "basis": "test fixture"},
    {"line": "garage_stall", "value": TRUE["garage"], "unit": "usd", "basis": "test fixture"},
    {"line": "cond:C6->C5", "value": 35000.0, "unit": "usd", "basis": "test fixture"},
    {"line": "cond:C5->C4", "value": 30000.0, "unit": "usd", "basis": "test fixture"},
    {"line": "cond:C4->C3", "value": 25000.0, "unit": "usd", "basis": "test fixture"},
    {"line": "cond:C3->C2", "value": 30000.0, "unit": "usd", "basis": "test fixture"},
    {"line": "cond:C2->C1", "value": 30000.0, "unit": "usd", "basis": "test fixture"},
]


def ch(gla, bf, bh=0, bsmt=0, gar=1, beds=3):
    return {"gla_sf": float(gla), "beds": beds, "baths_full": bf, "baths_half": bh,
            "bsmt_total_sf": 800.0, "bsmt_finished_sf": float(bsmt), "garage_stalls": gar}


def true_value(c: dict, cond: str) -> float:
    return (TRUE["base"] + TRUE["gla"] * c["gla_sf"] + TRUE["bath_full"] * c["baths_full"]
            + TRUE["bath_half"] * c["baths_half"] + TRUE["bsmt"] * c["bsmt_finished_sf"]
            + TRUE["garage"] * c["garage_stalls"] + COND_VALUE[cond])


def price_on(value_at_eff: float, d: date, eff: date) -> float:
    """Price on date d such that a linear TREND adjustment brings it to eff."""
    months = (eff - d).days / DPM
    return value_at_eff / (1.0 + TREND / 100.0 * months)


def rating_for(cond: str) -> dict:
    return {"condition_rating": cond,
            "finish_tier": "retail_flip" if cond in ("C2", "C3") else "original",
            "quality_q": "Q4",
            "coverage": {"kitchen": True, "baths_shown": 1, "living": True,
                         "basement": False, "exterior": True},
            "condition_confidence": "photos", "rationale": [f"synthetic {cond}"],
            "data_checks": [], "prompt_version": "v1", "model": "fake"}


class FakeRater:
    """rater(photo_paths, remarks) -> rating; the condition is encoded in the
    first photo's file name: photos/<comp>_<C>_1.jpg."""

    def __init__(self):
        self.calls = 0

    def __call__(self, paths, remarks=None):
        self.calls += 1
        cond = Path(paths[0]).stem.split("_")[1]
        return rating_for(cond)


def comp(rng, i, cond, c, months_before, *, eff=EFF, noise=0.02, dist=0.5,
         same_sub=False, rated=False, conc=None, **extra):
    contract = eff - timedelta(days=int(round(months_before * DPM)))
    value = true_value(c, cond)
    price = price_on(value, contract, eff) * (1.0 + rng.gauss(0.0, noise))
    concessions = conc if conc is not None else rng.choice([0.0, 0.0, 3000.0])
    price = round(price + concessions, -2)
    d = {"comp_id": f"c{i:02d}", "source_ids": {"retr_doc": f"D-{i:04d}"},
         "address": f"{100 + i} Test St", "sale_price": price,
         "closing_date": (contract + timedelta(days=30)).isoformat(),
         "contract_date": contract.isoformat(), "sale_type": "arms_length",
         "concessions_usd": concessions, "characteristics": c,
         "condition": cond if rated else None,
         "condition_confidence": "photos" if rated else "none",
         "finish_tier": rating_for(cond)["finish_tier"] if rated else None,
         "photo_paths": [f"photos/c{i:02d}_{cond}_1.jpg"],
         "distance_mi": dist, "same_subdivision": same_sub,
         "remarks": "Seller: Jane Privateowner, motivated", "seller_name": "Jane Privateowner"}
    if rated:
        d["rating_status"] = "human_confirmed"
    d.update(extra)
    return d


def area_sales(rng, n=400, eff=EFF, noise=0.03):
    out = []
    for _ in range(n):
        d = eff - timedelta(days=rng.randint(1, 540))
        c = ch(rng.uniform(1100, 2100), rng.choice([1, 2, 2, 3]), 0,
               rng.choice([0, 0, 400, 800]), rng.choice([1, 2, 2]))
        cond = rng.choice(["C3", "C4", "C5"])
        p = price_on(true_value(c, cond), d, eff) * (1.0 + rng.gauss(0.0, noise))
        out.append({"date": d.isoformat(), "price": round(p, -2), "gla_sf": c["gla_sf"],
                    "baths_full": c["baths_full"], "bsmt_finished_sf": c["bsmt_finished_sf"],
                    "garage_stalls": c["garage_stalls"], "condition": cond})
    return out


SUBJECT_ASIS = ch(1500, 1, 0, 0, 1)
SUBJECT_POST = ch(1500, 2, 0, 0, 1)
TRUE_ARV = true_value(SUBJECT_POST, "C3")
TRUE_ASIS = true_value(SUBJECT_ASIS, "C5")


def arv_deal(seed=0, *, rated=False, noise=0.02):
    """ARV deal: 6 renovated C3 comps, 6 as-is comps, 4 seeded rejects."""
    rng = random.Random(seed)
    cands = []
    spec3 = [(1450, 2, 0, 0, 1, 2, 0.3, True), (1600, 2, 0, 0, 2, 4, 0.6, True),
             (1380, 1, 1, 0, 1, 3, 0.4, False), (1720, 2, 1, 0, 2, 6, 0.9, False),
             (1520, 2, 0, 400, 1, 8, 1.2, False), (1300, 2, 0, 0, 1, 5, 0.8, True)]
    for i, (g, bf, bh, bs, gar, m, dist, ss) in enumerate(spec3, 1):
        cands.append(comp(rng, i, "C3", ch(g, bf, bh, bs, gar), m, dist=dist, same_sub=ss,
                          rated=rated, noise=noise))
    spec_asis = [(1480, 1, 0, 0, 1, "C5", 3), (1550, 1, 0, 0, 2, "C5", 5),
                 (1420, 1, 1, 0, 1, "C5", 2), (1600, 2, 0, 0, 1, "C4", 4),
                 (1500, 1, 0, 0, 1, "C6", 6), (1350, 1, 0, 0, 1, "C5", 7)]
    for j, (g, bf, bh, bs, gar, cond, m) in enumerate(spec_asis, 7):
        cands.append(comp(rng, j, cond, ch(g, bf, bh, bs, gar), m, dist=0.7, rated=rated,
                          noise=noise, sale_type="estate" if j == 9 else "arms_length"))
    cands.append(comp(rng, 13, "C3", ch(1500, 2), 2, rated=rated, deed_type="Quit Claim Deed"))
    cands.append(comp(rng, 14, "C3", ch(1500, 2), 2, rated=rated, sale_type="related_party"))
    cands.append(comp(rng, 15, "C3", ch(1500, 2), 2, rated=rated, multi_parcel=True))
    cands.append(comp(rng, 16, "C3", ch(1500, 2), 2, rated=rated, source_ids={}))
    subject = {"address": "1 Subject Ln", "parcel_id": "P-SUBJ",
               "characteristics": SUBJECT_ASIS, "condition": "C5",
               "condition_confidence": "photos", "post_rehab": SUBJECT_POST,
               "target_condition": "C3", "finish_tier": "retail_flip",
               "rehab_scope": {"items": ["kitchen", "two baths", "flooring", "paint"],
                               "budget_usd": 48000}}
    return copy.deepcopy({
        "subject": subject, "purpose": "offer", "premise": "arv",
        "effective_date": EFF.isoformat(), "candidates": cands,
        "area_sales": area_sales(rng),
        "actives": [{"address": "A1", "list_price": 245000, "dom": 40, "status": "active"},
                    {"address": "A2", "list_price": 229000, "dom": 8, "status": "active"},
                    {"address": "A3", "list_price": 219000, "dom": 20, "status": "pending"}],
        "mao": {"rehab_usd": 48000, "selling_cost_pct": 0.07, "contingency_pct_of_rehab": 0.10,
                "holding_months": 5, "holding_per_month": 2200, "buy_closing_usd": 2800,
                "target_profit_pct_of_arv": 0.15, "assignment_fee_usd": 10000},
        "interior_seen": True,
        "rates": TRUE_RATE_ROWS,
    })


def asis_deal(seed=0, **kw):
    d = arv_deal(seed, rated=True, **kw)
    d["premise"] = "as_is"
    d["purpose"] = "as_is"
    d.pop("mao")
    return d


BT_EFF = date(2026, 3, 1)


def holdout_deal(seed):
    """A sold subject with hidden price, honest comps before the contract date,
    leaked sales after it (absurd prices), and the subject's own sale."""
    rng = random.Random(1000 + seed)
    cond = rng.choice(["C3", "C4"])
    sc = ch(rng.choice([1400, 1500, 1600]), rng.choice([1, 2]), 0, rng.choice([0, 400]),
            rng.choice([1, 2]))
    actual = round(true_value(sc, cond) * (1.0 + rng.gauss(0.0, 0.02)), -2)
    cands = []
    near = {"C3": ["C2", "C3", "C3", "C4"], "C4": ["C3", "C4", "C4", "C5"]}[cond]
    for i in range(1, 9):
        cc = ch(sc["gla_sf"] + rng.choice([-150, -80, 0, 90, 160]),
                max(1, sc["baths_full"] + rng.choice([-1, 0, 0, 1])),
                rng.choice([0, 0, 1]), rng.choice([0, 0, 400]), rng.choice([1, 2]))
        cands.append(comp(rng, i, rng.choice(near), cc, rng.uniform(0.5, 9.0), eff=BT_EFF,
                          rated=True, dist=rng.uniform(0.1, 1.5)))
    for i in (40, 41):  # leaked: contract after the subject's contract date, absurd price
        c = comp(rng, i, cond, dict(sc), -0.5, eff=BT_EFF, rated=True)
        c["sale_price"] = actual * 3
        cands.append(c)
    own = comp(rng, 42, cond, dict(sc), 1.5, eff=BT_EFF, rated=True,
               source_ids={"parcel": f"P-BT-{seed}"})
    own["sale_price"] = actual
    own["address"] = f"{seed} Holdout Ave"
    cands.append(own)
    sales = area_sales(rng, eff=BT_EFF)
    for k in range(5):
        sales.append({"date": (BT_EFF + timedelta(days=5 + k)).isoformat(),
                      "price": actual * 5, "gla_sf": 1000.0})
    return {
        "subject": {"address": f"{seed} Holdout Ave", "parcel_id": f"P-BT-{seed}",
                    "characteristics": sc, "condition": cond,
                    "condition_confidence": "photos"},
        "candidates": cands, "area_sales": sales, "rates": copy.deepcopy(TRUE_RATE_ROWS),
        "actual_price": actual, "actual_contract_date": BT_EFF.isoformat(),
        "true_value": true_value(sc, cond),
    }
