"""The photo path before its first live run: key file, photo limits, downloads,
and which ratings photos may replace. No network, no Anthropic API."""
import json
import os
import types

import pytest

from _synth import FakeRater, rating_for


# --- key saved from the interface is picked up by the command line -----------

def test_cli_picks_up_the_saved_key_and_never_prints_it(tmp_path, monkeypatch, capsys):
    from comping import cli
    data = tmp_path / "d"
    data.mkdir()
    (data / "photo-rating.key").write_text("sk-ant-test-" + "x" * 30 + "\n")
    monkeypatch.setenv("COMPING_DATA_DIR", str(data))
    monkeypatch.chdir(tmp_path)
    cli.main(["list"])
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-test-" + "x" * 30
    out = capsys.readouterr()
    assert "sk-ant" not in out.out + out.err


def test_an_environment_key_wins_over_the_file(tmp_path, monkeypatch):
    from comping.keyfile import load_photo_key
    (tmp_path / "photo-rating.key").write_text("sk-ant-file-" + "y" * 30)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    assert load_photo_key(tmp_path) and os.environ["ANTHROPIC_API_KEY"] == "sk-ant-env"


def test_no_key_file_means_no_key(tmp_path):
    from comping.keyfile import load_photo_key
    assert load_photo_key(tmp_path) is False and "ANTHROPIC_API_KEY" not in os.environ


# --- what is sent to the model -------------------------------------------------

class _Client:
    def __init__(self, stop="end_turn"):
        self.kw = None
        self.stop = stop
        self.messages = self

    def create(self, **kw):
        self.kw = kw
        text = json.dumps(dict(rating_for("C3"), rationale=["ok"], data_checks=[]))
        return types.SimpleNamespace(stop_reason=self.stop,
                                     content=[types.SimpleNamespace(type="text", text=text)])


def _photos(tmp_path, n, size=(2400, 1800)):
    from PIL import Image
    paths = []
    for i in range(n):
        p = tmp_path / f"{i + 1}.jpg"
        Image.new("RGB", size, (i * 5 % 255, 90, 120)).save(p, "JPEG")
        paths.append(str(p))
    return paths


def test_photos_are_capped_downscaled_and_bad_files_skipped(tmp_path):
    import base64
    import io
    from PIL import Image
    from comping.vision.rater import MAX_EDGE, MAX_PHOTOS, MAX_TOKENS, rate_listing
    paths = _photos(tmp_path, 45)
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"<html>403</html>")
    paths[0] = str(bad)                        # the first one is always picked
    client = _Client()
    r = rate_listing(paths, "nice", client=client, model="claude-sonnet-5-5")
    imgs = [b for b in client.kw["messages"][0]["content"] if b["type"] == "image"]
    assert len(imgs) == MAX_PHOTOS - 1 and r["n_photos"] == MAX_PHOTOS - 1
    with Image.open(io.BytesIO(base64.b64decode(imgs[0]["source"]["data"]))) as im:
        assert max(im.size) <= MAX_EDGE
    assert client.kw["max_tokens"] == MAX_TOKENS and client.kw["model"] == "claude-sonnet-5-5"
    assert r["condition_rating"] == "C3"


def test_default_model_is_the_current_sonnet():
    from comping.vision.rater import DEFAULT_MODEL
    assert DEFAULT_MODEL == "claude-sonnet-5-5"


def test_no_readable_photo_means_no_call(tmp_path):
    from comping.vision.rater import rate_listing
    bad = tmp_path / "1.jpg"
    bad.write_bytes(b"nope")
    client = _Client()
    r = rate_listing([str(bad)], client=client)
    assert client.kw is None and r["condition_rating"] is None and r["n_photos"] == 0


def test_a_cut_off_answer_is_a_failure_not_a_guess(tmp_path):
    from comping.vision.rater import rate_listing
    with pytest.raises(ValueError, match="cut off"):
        rate_listing(_photos(tmp_path, 2, (400, 300)), client=_Client(stop="max_tokens"))


# --- downloads keep only real images -------------------------------------------

def test_download_saves_images_and_refuses_error_pages(tmp_path):
    from comping.propstream import runner
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 200
    bodies = {"u1": (200, jpeg), "u2": (200, b"<html>Access denied</html>" + b" " * 100)}

    class Req:
        def get(self, url, timeout=0):
            st, body = bodies[url]
            return types.SimpleNamespace(ok=st == 200, status=st, body=lambda: body)

    logs = []
    run = types.SimpleNamespace(log=logs.append)
    plan = [{"url": "u1", "dest": "c1/1.jpg"}, {"url": "u2", "dest": "c1/2.jpg"}]
    old = runner.PHOTO_PAUSE_S
    runner.PHOTO_PAUSE_S = (0, 0)
    try:
        got, failed = runner._download(Req(), plan, tmp_path, run)
    finally:
        runner.PHOTO_PAUSE_S = old
    assert (got, failed) == (1, 1)
    assert (tmp_path / "c1/1.jpg").is_file() and not (tmp_path / "c1/2.jpg").exists()
    assert any("not an image" in m for m in logs)
    assert runner.is_image(b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 60)


# --- photos replace guesses, never the owner's rating ---------------------------

@pytest.fixture
def store(tmp_path):
    from comping.store import Store
    s = Store(tmp_path / "data")
    yield s
    s.close()


def test_photo_rating_replaces_listing_and_assessor_guesses_but_not_the_owner(store):
    from _synth import arv_deal
    from comping.models import Comp
    from comping.pipeline.review import set_owner_rating
    from comping.pipeline.run import run_deal
    deal = arv_deal()
    a, b = deal["candidates"][0], deal["candidates"][1]
    deal["condition_fallbacks"] = {
        a["comp_id"]: {"condition": "C4", "source": "listing_text", "confidence": "low"},
        b["comp_id"]: {"condition": "C4", "source": "assessor_prior", "confidence": "low"}}
    owner = deal["candidates"][2]
    set_owner_rating(store, Comp.from_dict(owner), "C4", "owner knows it")
    rater = FakeRater()
    out = run_deal(deal, store, rater=rater)
    rows = {c["comp_id"]: c for c in out["candidates"]}
    used = {c["comp_id"]: c for b_ in ("arv", "market_as_is") for c in (out.get(b_) or {}).get("comps", [])}
    for cid in (a["comp_id"], b["comp_id"]):
        s = store.get_rating(cid, "default")
        assert s and s["rating_status"] == "auto" and s["rating"]["condition_rating"] == "C3"
        if cid in used:
            assert used[cid]["rating_status"] == "auto"
    s = store.get_rating(owner["comp_id"], "default")
    assert s["rating_status"].startswith("human") and s["rating"]["condition_rating"] == "C4"
    with_photos = [c for c in deal["candidates"] if c.get("photo_paths") and c.get("source_ids")]
    assert rater.calls == len(with_photos) - 1          # everyone but the owner-rated sale
    assert rows


# --- the interface says how long rating will take -------------------------------

def test_expect_rating_words():
    from comping.web.server import expect_rating
    assert expect_rating(0) == "A few seconds"
    assert expect_rating(9).startswith("About 3 to 9 minutes: rating the photos of 9 sales")
    assert "1 sale " in expect_rating(1)


def test_token_usage_is_kept_and_logged_with_a_cost(tmp_path, monkeypatch):
    from comping.vision.rater import rate_listing
    monkeypatch.setenv("COMPING_DATA_DIR", str(tmp_path / "d"))
    c = _Client()
    orig = c.create

    def create(**kw):
        r = orig(**kw)
        r.usage = types.SimpleNamespace(input_tokens=30000, output_tokens=1500)
        return r
    c.create = create
    r = rate_listing(_photos(tmp_path, 2, (400, 300)), client=c, model="claude-sonnet-5-5")
    assert r["usage"] == {"input_tokens": 30000, "output_tokens": 1500}
    rows = [json.loads(x) for x in (tmp_path / "d" / "photo-usage.jsonl").read_text().splitlines()]
    assert rows[0]["cost_usd"] == pytest.approx(0.075) and rows[0]["n_photos"] == 2


def test_rating_schema_meets_structured_output_rules():
    """The API refuses (400) any object without additionalProperties false; keep
    every property required and every sub-schema typed."""
    from comping.vision.rater import RATING_SCHEMA

    def walk(s, path="$"):
        if s.get("type") == "object":
            assert s.get("additionalProperties") is False, path
            assert set(s.get("required") or []) == set(s["properties"]), path
            for k, v in s["properties"].items():
                assert v, f"{path}.{k} has an empty schema"
                walk(v, f"{path}.{k}")
        if s.get("type") == "array":
            walk(s["items"], path + "[]")
    walk(RATING_SCHEMA)


def test_owner_rating_given_before_photos_survives_a_new_listing_key(store):
    """Paul rated a comp with no photos (key "default"); a later pull brings its
    listing photos (key = listing id). His rating still wins; no photo call."""
    from _synth import arv_deal
    from comping.models import Comp
    from comping.pipeline.review import set_owner_rating
    from comping.pipeline.run import listing_key, run_deal
    deal = arv_deal()
    owner = deal["candidates"][2]
    before = dict(owner, source_ids={k: v for k, v in (owner.get("source_ids") or {}).items()
                                     if k != "listing_id"})
    set_owner_rating(store, Comp.from_dict(before), "C5", "owner knows it")
    owner["source_ids"] = dict(owner.get("source_ids") or {}, listing_id="L-999")
    assert listing_key(Comp.from_dict(owner)) == "L-999"
    rater = FakeRater()
    run_deal(deal, store, rater=rater)
    assert store.get_rating(owner["comp_id"], "L-999") is None
    with_photos = [c for c in deal["candidates"] if c.get("photo_paths") and c.get("source_ids")]
    assert rater.calls == len(with_photos) - (1 if owner.get("photo_paths") else 0)


def test_long_photo_download_logs_progress(tmp_path, monkeypatch):
    from comping.propstream import runner
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 200

    class Req:
        def get(self, url, timeout=0):
            return types.SimpleNamespace(ok=True, status=200, body=lambda: jpeg)

    logs = []
    monkeypatch.setattr(runner, "PHOTO_PAUSE_S", (0, 0))
    plan = [{"url": f"u{i}", "dest": f"c/{i}.jpg"} for i in range(60)]
    runner._download(Req(), plan, tmp_path, types.SimpleNamespace(log=logs.append))
    assert [m for m in logs if "done" in m] == ["photos: 25 of 60 done", "photos: 50 of 60 done"]
    assert logs[-1] == "photos: 60 saved, 0 not saved"
