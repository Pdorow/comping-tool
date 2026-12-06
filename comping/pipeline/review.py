"""Human review of photo condition ratings (build plan 4.11, SPEC 4).

export_review(run_id) writes data/reviews/<run_id>.html (used comps with photo
thumbnails, rating and rationale) and data/reviews/<run_id>.yaml, which the
reviewer edits. apply_review(yaml) stores each decision as a rating with
rating_status human_confirmed or human_changed and the reviewer's reason.
Human ratings then win over auto ratings in every later run.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Optional

import yaml

from comping.models import CONDITIONS, CONDITION_CONFIDENCE, FINISH_TIERS
from comping.pipeline.run import listing_key
from comping.store import Store


def _store(store: Optional[Store]) -> Store:
    return store if store is not None else Store()


def _reviews_dir(store: Store) -> Path:
    d = store.data_dir / "reviews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _current(store: Store, comp) -> tuple[str, dict]:
    key = listing_key(comp)
    stored = store.get_rating(comp.comp_id, key)
    if stored:
        return key, {"rating": stored["rating"], "rating_status": stored["rating_status"],
                     "reviewer_reason": stored.get("reviewer_reason")}
    return key, {"rating": {"condition_rating": comp.condition,
                            "condition_confidence": comp.condition_confidence,
                            "finish_tier": comp.finish_tier, "rationale": []},
                 "rating_status": comp.rating_status, "reviewer_reason": None}


def export_review(run_id: str, store: Optional[Store] = None) -> tuple[str, str]:
    """Write the review page and the editable YAML. Returns (html_path, yaml_path)."""
    store = _store(store)
    run = store.get_run(run_id)
    if run is None:
        raise ValueError(f"no run {run_id!r}")
    cands = [c for c in store.get_candidates(run_id) if c["status"] == "used"]
    entries, cards = [], []
    for cand in cands:
        comp = store.get_comp(cand["comp_id"])
        if comp is None:
            continue
        key, cur = _current(store, comp)
        r = cur["rating"]
        entries.append({
            "comp_id": comp.comp_id, "listing_key": key, "address": comp.address,
            "current": {"condition_rating": r.get("condition_rating"),
                        "condition_confidence": r.get("condition_confidence"),
                        "finish_tier": r.get("finish_tier"),
                        "rating_status": cur["rating_status"]},
            "decision": None, "condition_rating": None, "finish_tier": None,
            "condition_confidence": None, "reason": None,
        })
        thumbs = "".join(
            f'<img src="{html.escape(Path(p).resolve().as_uri())}" loading="lazy" '
            f'alt="photo {i}">' for i, p in enumerate(comp.photo_paths or [], 1))
        rationale = "".join(f"<li>{html.escape(str(x))}</li>" for x in r.get("rationale") or [])
        cards.append(
            f"<section><h2>{html.escape(comp.comp_id)}: {html.escape(comp.address or '')}</h2>"
            f"<p>Rating <b>{html.escape(str(r.get('condition_rating')))}</b>, evidence "
            f"{html.escape(str(r.get('condition_confidence')))}, finish "
            f"{html.escape(str(r.get('finish_tier')))}, status "
            f"{html.escape(str(cur['rating_status']))}</p>"
            f"<ul>{rationale}</ul><div class=\"thumbs\">{thumbs or 'no photos'}</div></section>")
    d = _reviews_dir(store)
    html_path = d / f"{run_id}.html"
    yaml_path = d / f"{run_id}.yaml"
    page = ("<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
            f"<title>Rating review {html.escape(run_id)}</title><style>"
            "body{font-family:sans-serif;margin:2em;max-width:70em}"
            ".thumbs img{height:140px;margin:2px}section{border-top:1px solid #ccc}"
            "</style></head><body>"
            f"<h1>Condition rating review: run {html.escape(run_id)}</h1>"
            f"<p>Subject: {html.escape(str(run.get('subject_address') or ''))}. "
            f"Edit {html.escape(yaml_path.name)}: for each comp set decision to confirm or "
            "change, give the new rating when changing, and a reason. Then run "
            "<code>comping apply-review</code>.</p>"
            + "".join(cards) + "</body></html>")
    html_path.write_text(page, encoding="utf-8")
    header = ("# Condition rating review. For each comp set decision: confirm | change.\n"
              "# change needs condition_rating (C1-C6) and a reason; confirm may give a "
              "reason.\n# Optional: finish_tier, condition_confidence. Leave decision null "
              "to skip.\n")
    yaml_path.write_text(header + yaml.safe_dump({"run_id": run_id, "reviews": entries},
                                                 sort_keys=False), encoding="utf-8")
    return str(html_path), str(yaml_path)


def apply_review(yaml_path: str, store: Optional[Store] = None) -> dict:
    """Store the reviewer's decisions. Returns {applied: [...], skipped: [...], errors: [...]}.
    Invalid entries are reported, never half-applied."""
    store = _store(store)
    data = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8")) or {}
    run_id = data.get("run_id")
    applied, skipped, errors = [], [], []
    for i, e in enumerate(data.get("reviews") or []):
        cid = e.get("comp_id")
        decision = e.get("decision")
        if decision in (None, ""):
            skipped.append(cid)
            continue
        comp = store.get_comp(cid) if cid else None
        if comp is None:
            errors.append(f"entry {i}: unknown comp {cid!r}")
            continue
        reason = (e.get("reason") or "").strip() or None
        key = e.get("listing_key") or listing_key(comp)
        _, cur = _current(store, comp)
        rating = dict(cur["rating"])
        if decision == "confirm":
            status = "human_confirmed"
            if rating.get("condition_rating") is None:
                errors.append(f"{cid}: cannot confirm an empty rating; use change")
                continue
        elif decision == "change":
            status = "human_changed"
            new = e.get("condition_rating")
            if new not in CONDITIONS:
                errors.append(f"{cid}: change needs condition_rating in C1-C6 (got {new!r})")
                continue
            if not reason:
                errors.append(f"{cid}: change needs a reason")
                continue
            rating["condition_rating"] = new
            if e.get("finish_tier") is not None:
                if e["finish_tier"] not in FINISH_TIERS:
                    errors.append(f"{cid}: finish_tier {e['finish_tier']!r} not in {FINISH_TIERS}")
                    continue
                rating["finish_tier"] = e["finish_tier"]
            conf = e.get("condition_confidence")
            if conf is not None:
                if conf not in CONDITION_CONFIDENCE:
                    errors.append(f"{cid}: condition_confidence {conf!r} not valid")
                    continue
                rating["condition_confidence"] = conf
        else:
            errors.append(f"{cid}: decision must be confirm or change (got {decision!r})")
            continue
        store.save_rating(cid, key, rating, rating_status=status, reviewer_reason=reason)
        comp.condition = rating["condition_rating"]
        comp.condition_confidence = rating.get("condition_confidence") or comp.condition_confidence
        if rating.get("finish_tier"):
            comp.finish_tier = rating["finish_tier"]
        comp.rating_status = status
        store.save_comp(comp)
        applied.append({"comp_id": cid, "status": status,
                        "condition_rating": rating["condition_rating"], "reason": reason})
    if run_id and applied:
        run = store.get_run(run_id)
        if run is not None:
            note = "; ".join(f"{a['comp_id']} {a['status']} {a['condition_rating']}"
                             + (f" ({a['reason']})" if a["reason"] else "") for a in applied)
            run["reviewer_notes"] = "; ".join(x for x in (run.get("reviewer_notes"), note) if x)
            store.save_run(run)
    return {"run_id": run_id, "applied": applied, "skipped": skipped, "errors": errors}


# ------------------------------------------------------------ owner knowledge
# The interface lets the owner rate a sale's condition from what they know
# (they have been inside, know the flipper, saw it listed). Stored as a human
# rating, so every later run uses it; recorded as "owner knowledge" with the
# date and an optional note.

OWNER_SOURCE = "owner knowledge"
OWNER_NOTE_MAX = 200
HUMAN = ("human_confirmed", "human_changed")


class RatingConflict(ValueError):
    """A photo or human rating exists with a different condition and the
    caller did not ask to replace it."""

    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__("a rating already exists")


def describe_rating(stored: Optional[dict]) -> Optional[dict]:
    """{condition, status, kind, note, rated_on} of a stored rating, kind being
    photos / owner / reviewer, else None."""
    if not stored:
        return None
    r = stored.get("rating") or {}
    st = stored.get("rating_status")
    kind = ("owner" if r.get("source") == OWNER_SOURCE else
            "reviewer" if st in HUMAN else "photos")
    return {"condition": r.get("condition_rating"), "status": st, "kind": kind,
            "note": r.get("note"), "rated_on": r.get("rated_on") or
            str(stored.get("created_at") or "")[:10] or None}


def set_owner_rating(store: Store, comp, condition: str, note: Optional[str] = None, *,
                     replace: bool = False, today: Optional[str] = None) -> dict:
    """Store the owner's condition rating for a comp's sale. Never overwrites a
    photo or reviewer rating with a different condition unless replace=True
    (RatingConflict otherwise); the owner may change their own rating freely.
    Returns describe_rating() of the new rating."""
    from datetime import date as _date
    if condition not in CONDITIONS:
        raise ValueError(f"condition must be one of {', '.join(CONDITIONS)}")
    note = " ".join(str(note or "").split())[:OWNER_NOTE_MAX] or None
    today = today or _date.today().isoformat()
    key = listing_key(comp)
    stored = store.get_rating(comp.comp_id, key)
    prev = describe_rating(stored)
    if (prev and prev["kind"] != "owner" and prev["condition"]
            and prev["condition"] != condition and not replace):
        raise RatingConflict(prev)
    base = dict((stored or {}).get("rating") or {})
    photo = (prev["condition"] if prev and prev["kind"] == "photos" else
             ((base.get("replaced") or {}).get("rating") or {}).get("condition_rating"))
    changed = bool(photo and photo != condition)       # differs from the photo rating
    rating = {"condition_rating": condition,
              # the owner's own knowledge of the sale is direct evidence, not a
              # weak guess, so it passes the ARV evidence rule (R23)
              "condition_confidence": "inferred_strong",
              "finish_tier": base.get("finish_tier") or getattr(comp, "finish_tier", None),
              "rationale": [f"{OWNER_SOURCE} {today}" + (f": {note}" if note else "")],
              "source": OWNER_SOURCE, "rated_on": today, "note": note}
    if prev and prev["kind"] == "photos":       # kept, so clearing restores it
        rating["replaced"] = {k: stored.get(k) for k in
                              ("rating", "rating_status", "prompt_version", "model")}
    elif base.get("replaced"):                  # owner re-rates: keep the photo rating
        rating["replaced"] = base["replaced"]
    reason = f"{OWNER_SOURCE} {today}" + (f": {note}" if note else "")
    store.save_rating(comp.comp_id, key, rating,
                      rating_status="human_changed" if changed else "human_confirmed",
                      reviewer_reason=reason)
    return describe_rating(store.get_rating(comp.comp_id, key))


def clear_owner_rating(store: Store, comp) -> bool:
    """Remove the owner's rating (only one the owner gave in the interface)."""
    key = listing_key(comp)
    d = describe_rating(store.get_rating(comp.comp_id, key))
    if not d or d["kind"] != "owner":
        return False
    old = (store.get_rating(comp.comp_id, key)["rating"] or {}).get("replaced")
    if old and old.get("rating"):
        store.save_rating(comp.comp_id, key, old["rating"], prompt_version=old.get("prompt_version"),
                          model=old.get("model"), rating_status=old.get("rating_status") or "auto")
    else:
        store.delete_rating(comp.comp_id, key)
    return True
