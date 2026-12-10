"""Photo condition rating via the Anthropic API.

The model proposes; `validate_rating` checks enums and applies the coverage
rules in code. No model output is used as a number anywhere downstream.
`anthropic` and `PIL` are imported lazily so the package imports without them.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
from pathlib import Path
from typing import Optional

from comping.models import CONDITIONS, CONDITION_CONFIDENCE, FINISH_TIERS

PROMPT_VERSION = "v2"     # round 5: explicit finish eras and dated_level
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_PHOTOS = 30          # per listing, spread across the set (kitchen and baths stay in)
MAX_EDGE = 1024          # long edge after downscaling: about 1,000 input tokens a photo
MAX_TOKENS = 16000       # room for the model's thinking plus the JSON answer
QUALITIES = ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"]
_PROMPT_PATH = Path(__file__).with_name(f"prompt_{PROMPT_VERSION}.md")

ERAS = ["before_1990", "1990_2009", "2010_on", "not_shown"]
DATED_LEVELS = ["current", "partly_dated", "fully_dated", "not_shown"]
BASEMENT_STATUSES = ["finished", "partly_finished", "unfinished", "none", "not_shown"]
# the lower level as the photos show it; finished_share is the rough share of the
# footprint that is finished living space (null unless finished or partly finished)
BASEMENT_SCHEMA = {
    "type": "object",
    "properties": {"status": {"enum": BASEMENT_STATUSES},
                   "finished_share": {"type": ["number", "null"]}},
    "required": ["status", "finished_share"],
    "additionalProperties": False,
}

RATING_SCHEMA = {
    "type": "object",
    "properties": {
        "condition_rating": {"enum": CONDITIONS + [None]},
        "finish_tier": {"enum": FINISH_TIERS + [None]},
        "quality_q": {"enum": QUALITIES + [None]},
        "coverage": {
            "type": "object",
            "properties": {
                "kitchen": {"type": "boolean"},
                "baths_shown": {"type": "integer"},
                "living": {"type": "boolean"},
                "basement": {"type": "boolean"},
                "exterior": {"type": "boolean"},
            },
            "required": ["kitchen", "baths_shown", "living", "basement", "exterior"],
            "additionalProperties": False,
        },
        "condition_confidence": {"enum": CONDITION_CONFIDENCE},
        "basement": BASEMENT_SCHEMA,
        "finish_eras": {
            "type": "object",
            "properties": {"kitchen_era": {"enum": ERAS}, "baths_era": {"enum": ERAS},
                           "flooring_era": {"enum": ERAS}},
            "required": ["kitchen_era", "baths_era", "flooring_era"],
            "additionalProperties": False,
        },
        "dated_level": {"enum": DATED_LEVELS},
        "rationale": {"type": "array", "items": {"type": "string"}},
        "data_checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"field": {"type": "string"},
                               "record": {"type": ["string", "number", "boolean", "null"]},
                               "photos_show": {"type": "string"}},
                "required": ["field", "record", "photos_show"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["condition_rating", "finish_tier", "quality_q", "coverage",
                 "condition_confidence", "basement", "finish_eras", "dated_level",
                 "rationale", "data_checks"],
    "additionalProperties": False,
}


def load_prompt() -> str:
    return _PROMPT_PATH.read_text(encoding="utf-8")


def _empty_rating(model: str, n_photos: int, confidence: str, note: str) -> dict:
    return {
        "condition_rating": None, "finish_tier": None, "quality_q": None,
        "coverage": {"kitchen": False, "baths_shown": 0, "living": False,
                     "basement": False, "exterior": False},
        "condition_confidence": confidence, "rationale": [note],
        "data_checks": [], "prompt_version": PROMPT_VERSION, "model": model,
        "n_photos": n_photos,
    }


def validate_rating(raw: dict) -> dict:
    """Check enums and apply coverage rules. Raises ValueError on a bad rating."""
    if not isinstance(raw, dict):
        raise ValueError("rating must be a JSON object")
    out = dict(raw)

    def enum(key: str, allowed: list, nullable: bool):
        v = out.get(key)
        if v is None and nullable:
            out[key] = None
        elif v not in allowed:
            raise ValueError(f"{key}={v!r} not in {allowed}")

    enum("condition_rating", CONDITIONS, True)
    enum("finish_tier", FINISH_TIERS, True)
    enum("quality_q", QUALITIES, True)
    enum("condition_confidence", CONDITION_CONFIDENCE, False)

    cov = out.get("coverage")
    if not isinstance(cov, dict):
        raise ValueError("coverage missing")
    try:
        baths = int(cov.get("baths_shown") or 0)
    except (TypeError, ValueError):
        raise ValueError("coverage.baths_shown must be an integer")
    if baths < 0:
        raise ValueError("coverage.baths_shown must be >= 0")
    for k in ("kitchen", "living", "basement", "exterior"):
        if not isinstance(cov.get(k, False), bool):
            raise ValueError(f"coverage.{k} must be a boolean")
    cov = {"kitchen": bool(cov.get("kitchen")), "baths_shown": baths,
           "living": bool(cov.get("living")), "basement": bool(cov.get("basement")),
           "exterior": bool(cov.get("exterior"))}
    out["coverage"] = cov

    # round 5 (prompt v2): finish datedness; absent in v1 ratings
    if out.get("dated_level") is not None and out["dated_level"] not in DATED_LEVELS:
        raise ValueError(f"dated_level={out['dated_level']!r} not in {DATED_LEVELS}")
    fe = out.get("finish_eras")
    if fe is not None:
        if not isinstance(fe, dict) or any(fe.get(k) not in ERAS for k in
                                           ("kitchen_era", "baths_era", "flooring_era")):
            raise ValueError(f"finish_eras={fe!r} is not a finish read")
    if out.get("basement") is not None:
        out["basement"] = validate_basement(out["basement"])
    else:
        out.pop("basement", None)

    rationale = out.get("rationale", [])
    if not isinstance(rationale, list) or not all(isinstance(x, str) for x in rationale):
        raise ValueError("rationale must be a list of strings")
    out["rationale"] = list(rationale)
    checks = out.get("data_checks", [])
    if not isinstance(checks, list) or not all(isinstance(x, dict) for x in checks):
        raise ValueError("data_checks must be a list of objects")
    out["data_checks"] = list(checks)

    # Coverage rules, applied in code (spec section 3).
    interior = cov["kitchen"] or cov["baths_shown"] > 0 or cov["living"] or cov["basement"]
    if not interior:
        # exterior only / nothing interior: no interior rating
        out["condition_rating"] = None
        out["finish_tier"] = None
        out["quality_q"] = None
        out["condition_confidence"] = "inferred_weak"
    elif not (cov["kitchen"] and cov["baths_shown"] >= 1 and cov["living"]):
        # kitchen or bath missing: lowers confidence only, rating unchanged
        if out["condition_confidence"] == "photos":
            out["condition_confidence"] = "inferred_strong"
    if out["condition_rating"] is None and out["condition_confidence"] in (
            "photos", "inferred_strong"):
        out["condition_confidence"] = "inferred_weak"
    return out


def validate_basement(raw) -> dict:
    """{"status", "finished_share"}; the share is kept only for a finished or
    partly finished lower level and only between 0 and 1."""
    if not isinstance(raw, dict) or raw.get("status") not in BASEMENT_STATUSES:
        raise ValueError(f"basement={raw!r} is not a basement read")
    share = raw.get("finished_share")
    if isinstance(share, bool) or not isinstance(share, (int, float)):
        share = None
    if raw["status"] not in ("finished", "partly_finished") or share is None \
            or not 0.0 < float(share) <= 1.0:
        share = None
    return {"status": raw["status"], "finished_share": None if share is None else float(share)}


def _spread(items: list, n: int) -> list:
    if len(items) <= n:
        return list(items)
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def _encode_photo(path: str, edge: int = MAX_EDGE) -> str:
    from PIL import Image  # lazy

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((edge, edge))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode("ascii")


def _extract_json(text: str) -> dict:
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    if m:
        t = m.group(1)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            return json.loads(t[i:j + 1])
        raise ValueError("model did not return JSON")


def rate_listing(photo_paths: list[str], remarks: Optional[str] = None, *,
                 model: Optional[str] = None, client=None,
                 record_facts: Optional[dict] = None) -> dict:
    """Rate one listing from all its photos in one API call.

    `client` is an Anthropic-like object (client.messages.create(...)); inject a
    fake in tests. `record_facts` (optional) are known record values the model
    should compare against the photos for `data_checks`.
    """
    model = model or os.environ.get("COMPING_VISION_MODEL") or DEFAULT_MODEL
    paths = _spread(list(photo_paths or []), MAX_PHOTOS)
    if not paths:
        return _empty_rating(model, 0, "none", "no photos")

    content: list = []
    n = 0
    for p in paths:
        try:
            data = _encode_photo(p)
        except Exception:          # an unreadable or truncated file: leave it out
            continue
        n += 1
        content.append({"type": "text", "text": f"Photo {n}:"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": data}})
    if not n:
        return _empty_rating(model, 0, "none", "no readable photos")
    parts = [f"{n} photos above, in listing order."]
    parts.append("Listing remarks: " + (remarks.strip() if remarks and remarks.strip()
                                        else "(none)"))
    if record_facts:
        parts.append("Known record facts: " + json.dumps(record_facts, default=str))
    parts.append("Return only the JSON object.")
    content.append({"type": "text", "text": "\n".join(parts)})

    if client is None:
        import anthropic  # lazy; reads ANTHROPIC_API_KEY
        client = anthropic.Anthropic()

    resp = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=load_prompt(),
        output_config={"format": {"type": "json_schema", "schema": RATING_SCHEMA}},
        messages=[{"role": "user", "content": content}],
    )
    if getattr(resp, "stop_reason", None) == "refusal":
        raise ValueError("model refused to rate this listing")
    if getattr(resp, "stop_reason", None) == "max_tokens":
        raise ValueError("the rating was cut off before it finished")
    text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
    rating = validate_rating(_extract_json(text))
    rating.update({"prompt_version": PROMPT_VERSION, "model": model, "n_photos": n})
    usage = _usage(resp)
    if usage:
        rating["usage"] = usage
        _log_usage(model, n, usage)
    return rating


BASEMENT_EDGE = 512          # small images: enough to tell a finished room from bare walls
BASEMENT_MAX_TOKENS = 4000
BASEMENT_PROMPT = """You are looking at all the listing photos of one house, in order, to say only what its basement or lower level is like. Ignore everything else.

status:
- finished: the lower level is mostly finished living space (drywall or paneling, flooring, ceiling, lighting; a rec room, family room, bedroom or bath down there).
- partly_finished: some finished rooms and a clearly large unfinished part.
- unfinished: bare concrete walls or floor, open joists, utility area only.
- none: the photos make clear there is no basement (slab or crawl space).
- not_shown: no photo shows a basement or lower level. Use this when unsure; do not guess.

finished_share: for finished or partly_finished, your rough share of the footprint that is finished living space, from 0.1 to 1.0 (a typical finished basement with a mechanical and storage area is about 0.6). Otherwise null.

Return only the JSON object."""
BASEMENT_ONLY_SCHEMA = {
    "type": "object",
    "properties": {"basement": BASEMENT_SCHEMA},
    "required": ["basement"],
    "additionalProperties": False,
}


def read_basement(photo_paths: list[str], *, model: Optional[str] = None,
                  client=None) -> dict:
    """One low-cost photo look at the lower level only (small images, no
    condition rating). Returns {"basement": {...}, "model", "n_photos", "usage"}."""
    model = model or os.environ.get("COMPING_VISION_MODEL") or DEFAULT_MODEL
    paths = _spread(list(photo_paths or []), MAX_PHOTOS)
    content: list = []
    n = 0
    for p in paths:
        try:
            data = _encode_photo(p, BASEMENT_EDGE)
        except Exception:
            continue
        n += 1
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": data}})
    if not n:
        return {"basement": {"status": "not_shown", "finished_share": None},
                "model": model, "n_photos": 0}
    content.append({"type": "text", "text": f"{n} photos above. Return only the JSON object."})
    if client is None:
        import anthropic  # lazy; reads ANTHROPIC_API_KEY
        client = anthropic.Anthropic()
    resp = client.messages.create(
        model=model, max_tokens=BASEMENT_MAX_TOKENS, system=BASEMENT_PROMPT,
        output_config={"format": {"type": "json_schema", "schema": BASEMENT_ONLY_SCHEMA}},
        messages=[{"role": "user", "content": content}])
    if getattr(resp, "stop_reason", None) in ("refusal", "max_tokens"):
        raise ValueError(f"basement read stopped ({resp.stop_reason})")
    text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
    out = {"basement": validate_basement(_extract_json(text).get("basement")),
           "model": model, "n_photos": n, "kind": "basement_only"}
    usage = _usage(resp)
    if usage:
        out["usage"] = usage
        _log_usage(model, n, usage, kind="basement")
    return out


# $ per million tokens (input, output); unknown models are logged without a cost
PRICES = {"claude-sonnet-5-5": (2.0, 10.0)}


def _usage(resp) -> Optional[dict]:
    u = getattr(resp, "usage", None)
    if u is None:
        return None
    inp, out = getattr(u, "input_tokens", None), getattr(u, "output_tokens", None)
    if not isinstance(inp, int) or not isinstance(out, int):
        return None
    return {"input_tokens": inp, "output_tokens": out}


def usage_cost(model: str, usage: dict) -> Optional[float]:
    price = PRICES.get(model)
    if not price:
        return None
    return round(usage["input_tokens"] / 1e6 * price[0]
                 + usage["output_tokens"] / 1e6 * price[1], 4)


def _log_usage(model: str, n_photos: int, usage: dict, kind: str = "rating") -> None:
    """Append one line per rating call to <data dir>/photo-usage.jsonl (token
    counts and estimated cost only; never the key or the photos)."""
    import time
    from pathlib import Path
    try:
        d = Path(os.environ.get("COMPING_DATA_DIR", "data"))
        d.mkdir(parents=True, exist_ok=True)
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "kind": kind,
               "n_photos": n_photos, **usage, "cost_usd": usage_cost(model, usage)}
        with open(d / "photo-usage.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
