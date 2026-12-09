"""House style: read only from plain evidence, preferred in comp choice,
adjusted only across styles (measured or typical, with less weight), and
bi-levels / splits compared on total finished size."""
import math
from datetime import date

import numpy as np
import pytest

from _synth import FakeRater, arv_deal
from comping import sizes
from comping import style as S
from comping.compute import rates as R
from comping.models import Characteristics, Comp, Subject
from comping.pipeline.rank import neighborhood_parts
from comping.pipeline.run import run_deal
from comping.propstream import mapper
from comping.store import Store
from comping.web.server import BadRequest, facts_to_extra

EFF = date(2026, 12, 1)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


@pytest.mark.parametrize("text,want", [
    ("4 Bdrm Ranch w/ Partial Exposure!", S.RANCH),
    ("Spacious bi-level with a big yard", S.BI),
    ("Raised ranch on a quiet street", S.BI),
    ("Classic tri-level near the park", S.SPLIT),
    ("2 story colonial", S.TWO),
    ("1 story w/attic alum/vinyl cape cod", S.ONE_HALF),
    ("Ranch with a two-story great room", S.RANCH),     # a 2 story room is not a 2 story house
    ("Split bedroom plan", None),
    ("Ranch or 2 story, your choice", None),            # two styles named: unknown
    ("", None),
])
def test_style_from_words(text, want):
    assert S.from_text(text) == want


def test_style_sources_in_order():
    assert S.style_of(rec={"style": "1 story brick ranch"}, detail={"stories": 2}) == \
        (S.RANCH, "assessor style")
    assert S.style_of(detail={"constructionStyle": "Ranch\\Rambler"}) == (S.RANCH, "PropStream style")
    assert S.style_of(rec={"stories": 1.0}, detail={"details": "Updated bi-level"}) == \
        (S.BI, "listing text")
    assert S.style_of(rec={"stories": 1.5}) == (S.ONE_HALF, "assessor story height")
    assert S.style_of(row={"stories": 2}) == (S.TWO, "PropStream stories")
    assert S.style_of(row={"stories": 1}) == (None, None)       # 1 also means 1.5 or unknown
    assert S.style_of(rec={"found": False, "style": "ranch"}) == (None, None)


def test_owner_style_in_the_facts_sheet():
    ex = facts_to_extra({"style": "bi_level"})
    assert ex["subject"]["characteristics"]["style"] == "bi_level"
    with pytest.raises(BadRequest):
        facts_to_extra({"style": "castle"})


def _subj(style):
    return Subject(address="1 A St", characteristics=Characteristics(
        gla_sf=1500, style=style, attachment="detached"))


def _comp(style):
    return Comp(comp_id="c", characteristics=Characteristics(gla_sf=1500, style=style,
                                                             attachment="detached"))


def test_same_style_preferred_unknown_neutral():
    assert neighborhood_parts(_comp(S.RANCH), _subj(S.RANCH), "as_is")["same_style"] == 1.0
    assert neighborhood_parts(_comp(S.TWO), _subj(S.RANCH), "as_is")["different_style"] == -1.0
    p = neighborhood_parts(_comp(None), _subj(S.RANCH), "as_is")
    assert "same_style" not in p and "different_style" not in p


def test_bi_level_compared_on_totals():
    subj = Characteristics(gla_sf=1100, bsmt_finished_sf=800, gla_basis="above_grade",
                           style=S.BI)
    comp = Characteristics(gla_sf=1150, bsmt_finished_sf=700, gla_basis="above_grade",
                           style=S.RANCH)
    assert sizes.pair(subj, comp) == (1900, 1850, "total")
    subj.style = S.RANCH
    assert sizes.pair(subj, comp)[2] == "above_grade"


def _sales(n=400, effect=-0.10, seed=2):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        st = [S.RANCH, S.TWO][i % 2]
        g = float(rng.uniform(1200, 2600))
        p = 400000 * (g / 1800) ** 0.7 * math.exp((effect if st == S.TWO else 0)
                                                  + rng.normal(0, 0.04))
        out.append({"date": "2026-10-01", "price": round(p, -2), "gla_sf": g, "style": st,
                    "lot_acres": float(rng.uniform(0.2, 0.5)),
                    "year_built": int(rng.integers(1970, 2015))})
    return out


def test_style_effect_measured_and_pulled_toward_typical():
    se = R.style_effects(_sales(), effective_date=EFF)
    v = se["styles"][S.TWO]
    assert -0.12 < v["raw"] < -0.08
    assert v["raw"] <= v["value"] <= R.STYLE_TYPICAL[S.TWO]
    few = R.style_effects(_sales(n=20), effective_date=EFF)
    assert few["styles"] == {} and "ranch" in few["reason"]


def test_cross_style_comp_adjusted_with_typical_and_less_weight(store):
    deal = arv_deal()
    for k in ("characteristics", "post_rehab"):
        deal["subject"][k]["style"] = S.RANCH
    for c in deal["candidates"]:
        c["characteristics"]["style"] = S.TWO
    deal["best_effort"] = True
    out = run_deal(deal, store, rater=FakeRater(), rate=False)
    b = out["arv"] or out["market_as_is"]
    row = b["comps"][0]
    ln = next(l for l in row["lines"] if l["line"] == "style")
    assert ln["amount"] > 0 and "2 story compared with a ranch" in ln["note"]
    assert "typical difference applied" in ln["note"]
    assert "typical difference applied" in row["weight_reason"]


def test_mapper_reads_style_and_area_sales_carry_it():
    ch = mapper.characteristics_from({"stories": 2}, {})
    assert (ch.style, ch.style_source) == (S.TWO, "PropStream stories")
    m, src = mapper.merge_facts(ch, {"stories": 2}, {}, {"found": True, "style": "1 story ranch"})
    assert m.style == S.RANCH and src["style"] == mapper.ASSESSOR_SOURCE
