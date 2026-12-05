import json
from types import SimpleNamespace

import pytest
from PIL import Image

from comping.vision import PROMPT_VERSION, rate_listing, validate_rating
from comping.vision import rater


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        text = self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=text)])


def good(**over):
    d = {"condition_rating": "C3", "finish_tier": "retail_flip", "quality_q": "Q4",
         "coverage": {"kitchen": True, "baths_shown": 2, "living": True,
                      "basement": False, "exterior": True},
         "condition_confidence": "photos",
         "rationale": ["kitchen updated"],
         "data_checks": [{"field": "bsmt_finished_sf", "record": 0,
                          "photos_show": "finished rec room"}]}
    d.update(over)
    return d


@pytest.fixture
def photos(tmp_path):
    out = []
    for i in range(3):
        p = tmp_path / f"{i}.png"
        Image.new("RGB", (2000, 1000), (i * 40, 90, 10)).save(p)
        out.append(str(p))
    return out


def test_valid_response_passes(photos):
    c = FakeClient(good())
    r = rate_listing(photos, "remarks here", client=c, model="m-test",
                     record_facts={"bsmt_finished_sf": 0})
    assert r["condition_rating"] == "C3"
    assert r["condition_confidence"] == "photos"
    assert r["prompt_version"] == PROMPT_VERSION and r["model"] == "m-test"
    assert r["n_photos"] == 3
    assert r["data_checks"][0]["field"] == "bsmt_finished_sf"
    assert len(c.calls) == 1
    call = c.calls[0]
    imgs = [b for b in call["messages"][0]["content"] if b["type"] == "image"]
    assert len(imgs) == 3 and imgs[0]["source"]["media_type"] == "image/jpeg"
    assert "C6" in call["system"] and "absolute" in call["system"].lower()
    assert "remarks here" in call["messages"][0]["content"][-1]["text"]


def test_fenced_json_tolerated(photos):
    r = rate_listing(photos, client=FakeClient("```json\n" + json.dumps(good()) + "\n```"))
    assert r["condition_rating"] == "C3"


def test_images_downscaled(photos):
    import base64, io
    c = FakeClient(good())
    rate_listing(photos[:1], client=c)
    b = [x for x in c.calls[0]["messages"][0]["content"] if x["type"] == "image"][0]
    im = Image.open(io.BytesIO(base64.b64decode(b["source"]["data"])))
    assert max(im.size) == 1024


@pytest.mark.parametrize("field,val", [
    ("condition_rating", "C7"), ("finish_tier", "fancy"), ("quality_q", "Q9"),
    ("condition_confidence", "sure")])
def test_bad_enum_rejected(field, val, photos):
    with pytest.raises(ValueError):
        rate_listing(photos, client=FakeClient(good(**{field: val})))
    with pytest.raises(ValueError):
        validate_rating(good(**{field: val}))


def test_non_json_rejected(photos):
    with pytest.raises(ValueError):
        rate_listing(photos, client=FakeClient("I think it is C3"))


def test_missing_kitchen_lowers_confidence_only():
    cov = {"kitchen": False, "baths_shown": 1, "living": True,
           "basement": False, "exterior": True}
    r = validate_rating(good(coverage=cov))
    assert r["condition_rating"] == "C3"          # rating unchanged
    assert r["condition_confidence"] == "inferred_strong"
    cov["kitchen"], cov["baths_shown"] = True, 0
    r = validate_rating(good(coverage=cov))
    assert r["condition_rating"] == "C3"
    assert r["condition_confidence"] == "inferred_strong"


def test_weaker_model_confidence_not_raised():
    cov = {"kitchen": False, "baths_shown": 0, "living": True,
           "basement": False, "exterior": True}
    r = validate_rating(good(coverage=cov, condition_confidence="inferred_weak"))
    assert r["condition_confidence"] == "inferred_weak"


def test_exterior_only():
    cov = {"kitchen": False, "baths_shown": 0, "living": False,
           "basement": False, "exterior": True}
    r = validate_rating(good(coverage=cov))
    assert r["condition_rating"] is None
    assert r["condition_confidence"] == "inferred_weak"


def test_no_photos_no_api_call():
    c = FakeClient(good())
    r = rate_listing([], "x", client=c)
    assert c.calls == []
    assert r["condition_rating"] is None and r["condition_confidence"] == "none"
    assert r["n_photos"] == 0 and r["prompt_version"] == PROMPT_VERSION


def test_cap_40_spread_evenly():
    items = list(range(100))
    s = rater._spread(items, 40)
    assert len(s) == 40 and s[0] == 0 and s[-1] == 99
    assert s == sorted(set(s))


def test_default_model_env(photos, monkeypatch):
    monkeypatch.delenv("COMPING_VISION_MODEL", raising=False)
    c = FakeClient(good())
    assert rate_listing(photos, client=c)["model"] == "claude-sonnet-5-5"
    monkeypatch.setenv("COMPING_VISION_MODEL", "env-model")
    assert rate_listing(photos, client=c)["model"] == "env-model"
