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

PROMPT_VERSION = "v1"
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_PHOTOS = 30          # per listing, spread across the set (kitchen and baths stay in)
MAX_EDGE = 1024          # long edge after downscaling: about 1,000 input tokens a photo
MAX_TOKENS = 16000       # room for the model's thinking plus the JSON answer
QUALITIES = ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"]
_PROMPT_PATH = Path(__file__).with_name(f"prompt_{PROMPT_VERSION}.md")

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
                 "condition_confidence", "rationale", "data_checks"],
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


def _spread(items: list, n: int) -> list:
    if len(items) <= n:
        return list(items)
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def _encode_photo(path: str) -> str:
    from PIL import Image  # lazy

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((MAX_EDGE, MAX_EDGE))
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


def _log_usage(model: str, n_photos: int, usage: dict) -> None:
    """Append one line per rating call to <data dir>/photo-usage.jsonl (token
    counts and estimated cost only; never the key or the photos)."""
    import time
    from pathlib import Path
    try:
        d = Path(os.environ.get("COMPING_DATA_DIR", "data"))
        d.mkdir(parents=True, exist_ok=True)
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model,
               "n_photos": n_photos, **usage, "cost_usd": usage_cost(model, usage)}
        with open(d / "photo-usage.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
