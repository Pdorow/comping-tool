"""Local-only web interface: `comping ui`.

A small standard-library HTTP server bound to 127.0.0.1. It serves one page and
a JSON API over the same commands the CLI has:

  capture deal  (opens the PropStream window; the person signs in by hand)
  capture rebuild  (adds public assessor facts and the person's own facts)
  run  (the valuation)

Nothing here types, reads or stores a password, and nothing is reachable from
another machine: the socket listens on the loopback address only, requests with
a foreign Host header are refused, and every change needs a per-launch token
that only the served page knows.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

from comping.propstream.address import parse as parse_address
from comping.web.needs import build_needs
from comping.web.plain import context as plain_context, plain, plain_run

STATIC = Path(__file__).parent / "static"
LOOPBACK = "127.0.0.1"
HAND_PREFIX = "Your turn:"        # as in comping.propstream.runner
DEFAULT_PORT = 8765
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")

# facts the form manages; everything else already in extra.yaml is kept as it is
CHAR_FIELDS = {
    "gla_sf": float, "beds": int, "baths_full": int, "baths_half": int,
    "bsmt_finished_sf": float, "garage_stalls": int, "year_built": int,
    "garage_type": str, "attachment": str, "style": str,
}
GARAGE_TYPES = {"attached", "detached", "built_in", "none"}
ATTACHMENTS = {"detached", "zero_lot_line", "condo"}
STYLES = {"ranch", "1.5_story", "2_story", "bi_level", "split_level"}
CONDITIONS = {"C1", "C2", "C3", "C4", "C5", "C6"}
PREMISES = {"as_is", "arv"}
MAO_FIELDS = ("rehab_usd", "selling_cost_pct", "contingency_pct_of_rehab", "holding_months",
              "holding_per_month", "buy_closing_usd", "target_profit_pct_of_arv",
              "assignment_fee_usd")
MAO_PCT = {"selling_cost_pct", "contingency_pct_of_rehab", "target_profit_pct_of_arv"}


class BadRequest(ValueError):
    pass


class Conflict(Exception):
    """A photo or human rating exists with a different condition."""

    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__("conflict")


def slugify(address: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (address or "").lower()).strip("-")
    return s[:120] or "deal"


# ------------------------------------------------------------------ facts

def _num(v: Any, kind: type, name: str) -> Any:
    if v is None or v == "":
        return None
    try:
        f = float(str(v).replace(",", "").replace("$", "").strip())
    except ValueError:
        raise BadRequest(f"{name}: '{v}' is not a number")
    if f < 0:
        raise BadRequest(f"{name}: cannot be negative")
    return int(round(f)) if kind is int else f


def facts_to_extra(facts: dict, existing: Optional[dict] = None) -> dict:
    """Form facts -> extra.yaml mapping. A blank field removes the user's value,
    so the tool goes back to what the records say. Unknown keys already in the
    file are kept."""
    extra = dict(existing or {})
    subj = dict(extra.get("subject") or {})
    ch = dict(subj.get("characteristics") or {})
    for k, kind in CHAR_FIELDS.items():
        v = facts.get(k)
        if kind is str:
            v = (v or "").strip() or None
            allowed = {"garage_type": GARAGE_TYPES, "style": STYLES}.get(k, ATTACHMENTS)
            if v is not None and v not in allowed:
                raise BadRequest(f"{k}: '{v}' is not one of {sorted(allowed)}")
        else:
            v = _num(v, kind, k)
        if v is None:
            ch.pop(k, None)
        else:
            ch[k] = v
    if ch:
        subj["characteristics"] = ch
    else:
        subj.pop("characteristics", None)
    if subj:
        extra["subject"] = subj
    else:
        extra.pop("subject", None)

    # The deal accepts these keys at the top level or under subject (older files);
    # keep one copy, at the top level, so the form and the run agree.
    for k in ("condition", "target_condition", "condition_confidence"):
        if k in subj:
            extra.setdefault(k, subj.pop(k))
    # post_rehab (after-repair facts) copies the characteristics in many files:
    # a value the form changes moves with it where the two were the same.
    pr = subj.get("post_rehab")
    if isinstance(pr, dict):
        old = (((existing or {}).get("subject") or {}).get("characteristics") or {})
        for k in CHAR_FIELDS:
            if k in pr and pr.get(k) == old.get(k) and ch.get(k) != old.get(k):
                if ch.get(k) is None:
                    pr.pop(k, None)
                else:
                    pr[k] = ch[k]
    if subj:
        extra["subject"] = subj
    seen = bool(facts.get("interior_seen"))
    extra["interior_seen"] = seen
    for k in ("condition", "target_condition"):
        v = (facts.get(k) or "").strip() or None
        if v is not None and v not in CONDITIONS:
            raise BadRequest(f"{k}: '{v}' is not C1 to C6")
        if v is None:
            extra.pop(k, None)
        else:
            extra[k] = v
    if extra.get("condition"):
        extra.setdefault("condition_confidence", "photos" if seen else "inferred_weak")
    else:
        extra.pop("condition_confidence", None)

    if "scope_notes" in facts:          # the after-repair plan, in the owner's words
        notes = " ".join(str(facts.get("scope_notes") or "").split())[:600]
        scope = dict(extra.get("rehab_scope") or {})
        if notes:
            scope["notes"] = notes
        else:
            scope.pop("notes", None)
        if scope:
            extra["rehab_scope"] = scope
        else:
            extra.pop("rehab_scope", None)

    mao_in = facts.get("mao") or {}
    mao: dict = {}
    for k in MAO_FIELDS:
        v = _num(mao_in.get(k), float, k)
        if v is not None:
            mao[k] = v / 100.0 if k in MAO_PCT else v
    if mao:
        extra["mao"] = mao
        scope = dict(extra.get("rehab_scope") or {})
        if "rehab_usd" in mao:
            scope["budget_usd"] = mao["rehab_usd"]
            extra["rehab_scope"] = scope
    else:
        extra.pop("mao", None)
    return extra


def extra_to_facts(extra: dict) -> dict:
    ch = ((extra.get("subject") or {}).get("characteristics") or {})
    facts: dict = {k: ch.get(k) for k in CHAR_FIELDS}
    facts["interior_seen"] = bool(extra.get("interior_seen"))
    subj = extra.get("subject") or {}
    facts["condition"] = extra.get("condition") or subj.get("condition")
    facts["target_condition"] = extra.get("target_condition") or subj.get("target_condition")
    scope = extra.get("rehab_scope") or subj.get("rehab_scope") or {}
    facts["scope_notes"] = scope.get("notes") or ", ".join(
        str(x) for x in (scope.get("items") or [])) or None
    mao = extra.get("mao") or {}
    facts["mao"] = {k: (round(mao[k] * 100, 4) if k in MAO_PCT else mao[k])
                    for k in MAO_FIELDS if mao.get(k) is not None}
    return facts


# ------------------------------------------------------------------ jobs

def expect_rating(n: int) -> str:
    """Time for the valuation step when n sales still need their photos rated."""
    if n <= 0:
        return "A few seconds"
    lo, hi = max(1, round(n * 0.3)), max(2, round(n * 1.0))
    return (f"About {lo} to {hi} minutes: rating the photos of {n} sale"
            f"{'' if n == 1 else 's'} (only the first time)")


def expect_lookups(est: dict) -> str:
    """'About 18 to 30 minutes for 176 properties not looked up before' or
    'A few seconds, already saved'."""
    n = est.get("new") or 0
    if n == 0:
        return "A few seconds, already saved"
    lo, hi = est["low_s"] / 60, est["high_s"] / 60
    if hi < 1.5:
        span = "under a minute"
    else:
        lo_m, hi_m = max(1, round(lo)), max(2, round(hi))
        span = f"about {lo_m} to {hi_m} minutes" if hi_m > lo_m else f"about {hi_m} minutes"
    return (f"{span[0].upper() + span[1:]} for {n} propert{'y' if n == 1 else 'ies'} "
            "not looked up before")


class Job:
    """One deal's background work: a list of CLI steps run one after another."""

    def __init__(self, slug: str, steps: list[dict]):
        self.slug = slug
        self.steps = steps                  # {key, label, argv}
        self.index = 0
        self.state = "running"              # running / done / failed / cancelled
        self.error: Optional[str] = None
        self.log: list[str] = []
        self.run_id: Optional[str] = None
        self.started = time.time()
        self.finished: Optional[float] = None
        self.proc: Optional[subprocess.Popen] = None
        self.first_point: Optional[float] = None     # the first value, shown at once
        self.moved: Optional[str] = None             # note when refining moved it > 2%
        self.refine_stopped = False
        self._lock = threading.Lock()

    def refining(self) -> bool:
        return (self.state == "running" and self.index < len(self.steps)
                and bool(self.steps[self.index].get("refine")))

    def your_turn(self) -> Optional[str]:
        """What the person has to do in the PropStream window right now: the
        pull asks for it on its latest log line."""
        last = self.log[-1] if self.log else ""
        if self.state == "running" and last.startswith(HAND_PREFIX):
            return last[len(HAND_PREFIX):].strip()
        return None

    def progress(self) -> Optional[dict]:
        """While area sales are checked: {done, total, minutes_left} from the
        step's own 'assessor: i/n looked up' lines and its pace so far."""
        if not self.refining() or self.steps[self.index]["key"] != "refine_lookup":
            return None
        step = self.steps[self.index]
        done, total = 0, None
        for ln in reversed(self.log):
            m = re.match(r"assessor: (\d+)/(\d+) looked up", ln)
            if m:
                done, total = int(m.group(1)), int(m.group(2))
                break
            m = re.match(r"assessor: (\d+) to look up", ln)
            if m:
                total = int(m.group(1))
                break
            if ln.startswith("== "):
                break
        if total is None:
            return None
        left = None
        if done and step.get("began"):
            per = (time.time() - step["began"]) / done
            left = max(1, round(per * (total - done) / 60))
        return {"done": done, "total": total, "minutes_left": left}

    def say(self, line: str) -> None:
        with self._lock:
            self.log.append(line.rstrip("\n")[:2000])
            del self.log[:-400]

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "slug": self.slug, "state": self.state, "error": self.error,
                "step": self.steps[min(self.index, len(self.steps) - 1)]["key"],
                "steps": [{"key": s["key"], "label": s["label"],
                           "state": ("skipped" if s.get("skipped")
                                     else "done" if i < self.index or self.state == "done"
                                     else self.state if i == self.index else "waiting"),
                           "expect": s.get("expect"),
                           "elapsed": (round((s.get("ended") or time.time()) - s["began"])
                                       if s.get("began") else None)}
                          for i, s in enumerate(self.steps)],
                "your_turn": self.your_turn(), "log": self.log[-120:], "run_id": self.run_id,
                "first_value": self.first_point is not None,
                "refining": self.refining(), "progress": self.progress(),
                "moved": self.moved, "refine_stopped": self.refine_stopped,
                "seconds": round((self.finished or time.time()) - self.started),
            }


def address_note(match: Any) -> Optional[str]:
    """One line when the house that was valued is listed differently from what
    was typed, so a wrong match is seen at once. None for the same address."""
    if not isinstance(match, dict) or not match.get("matched"):
        return None
    if match.get("by_hand"):
        return f"Valued from the house you opened in PropStream: {match['matched']}."
    notes = match.get("notes") or []
    if not notes:
        return None
    return (f"PropStream lists this house as {match['matched']} ({'; '.join(notes)}). "
            "If that is a different house, enter the address again.")


def run_point(out: dict) -> Optional[float]:
    """The value of a run's own premise (after repairs, else as is)."""
    for k in (out.get("premise"), "arv", "market_as_is", "as_is"):
        b = out.get(k) if isinstance(k, str) else None
        if isinstance(b, dict) and isinstance(b.get("point"), (int, float)):
            return float(b["point"])
    return None


def moved_note(first: Optional[float], final: Optional[float]) -> Optional[str]:
    """One line when checking the area sales moved the value more than 2%."""
    if not first or final is None or abs(final - first) / first <= 0.02:
        return None
    return (f"The value moved from ${first:,.0f} to ${final:,.0f} after checking the "
            "area sales.")


Spawn = Callable[..., subprocess.Popen]


class App:
    def __init__(self, deals_dir: Path, data_dir: Path, *, cwd: Optional[Path] = None,
                 spawn: Spawn = subprocess.Popen):
        self.deals_dir = Path(deals_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.cwd = Path(cwd).resolve() if cwd else Path.cwd()
        self.spawn = spawn
        self.token = secrets.token_urlsafe(24)
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._pos_busy: set = set()
        self._load_key()

    # ---- photo rating key (kept in a private file on this computer only)

    @property
    def _key_file(self) -> Path:
        from comping.keyfile import key_path
        return key_path(self.data_dir)

    def _load_key(self) -> None:
        """Runs started from here inherit the key through the environment."""
        from comping.keyfile import load_photo_key
        load_photo_key(self.data_dir)

    def set_key(self, body: dict) -> dict:
        """Save the Anthropic key the owner typed. It is written to a file only
        they can read, never logged, and never sent back to the page."""
        key = str(body.get("key") or "").strip()
        if not re.fullmatch(r"sk-ant-[A-Za-z0-9_\-]{20,300}", key):
            raise BadRequest("That does not look like an Anthropic key. It starts with sk-ant-.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key + "\n")
        os.chmod(self._key_file, 0o600)
        os.environ["ANTHROPIC_API_KEY"] = key
        return {"photo_rating": True}

    # ---- storage

    def _store(self):
        from comping.store import Store
        return Store(self.data_dir)

    def deal_dir(self, slug: str) -> Path:
        if not SLUG_RE.match(slug or ""):
            raise BadRequest("unknown deal")
        return self.deals_dir / slug

    @staticmethod
    def _read_json(p: Path) -> Optional[dict]:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _read_extra(self, d: Path) -> dict:
        import yaml
        p = d / "extra.yaml"
        if not p.exists():
            return {}
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return data if isinstance(data, dict) else {}

    def _write_extra(self, d: Path, extra: dict) -> None:
        import yaml
        (d / "extra.yaml").write_text(yaml.safe_dump(extra, sort_keys=False), encoding="utf-8")

    def _meta(self, d: Path) -> dict:
        meta = self._read_json(d / "ui.json") or {}
        if not meta.get("address") or not meta.get("premise"):
            deal = self._read_json(d / "deal.json") or {}
            meta.setdefault("address", (deal.get("subject") or {}).get("address") or d.name)
            meta.setdefault("premise", deal.get("premise") or "as_is")
            meta.setdefault("purpose", deal.get("purpose") or "offer")
        meta.setdefault("purpose", "offer")
        return meta

    def _save_meta(self, d: Path, meta: dict) -> None:
        (d / "ui.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    # ---- reading

    @staticmethod
    def _run_summary(run: Optional[dict]) -> Optional[dict]:
        if not run:
            return None
        out = run.get("output") or {}
        block = out.get("arv") if (out.get("premise") or run.get("premise")) == "arv" \
            else out.get("market_as_is")
        block = block or out.get("arv") or out.get("market_as_is") or {}
        return {"run_id": run.get("run_id"), "status": run.get("status"),
                "created_at": run.get("created_at"),
                "premise": out.get("premise") or run.get("premise"),
                "grade": block.get("grade") or run.get("confidence"),
                "label": block.get("label") or out.get("label"),
                "point": block.get("point"), "low": block.get("low"), "high": block.get("high"),
                "provisional": bool(out.get("provisional"))}

    def _last_run(self, d: Path, meta: dict, store) -> Optional[dict]:
        rid = meta.get("last_run_id")
        run = store.get_run(rid) if rid else None
        if run is None:
            addr = (meta.get("address") or "").strip().lower()
            for r in store.list_runs():           # newest first
                if addr and (r.get("subject_address") or "").strip().lower() == addr:
                    run = store.get_run(r["run_id"])
                    break
        return run

    def list_deals(self) -> list[dict]:
        rows = []
        if not self.deals_dir.exists():
            return rows
        store = self._store()
        try:
            for d in sorted(self.deals_dir.iterdir()):
                if not d.is_dir() or not SLUG_RE.match(d.name):
                    continue
                if not any((d / f).exists() for f in ("ui.json", "deal.json", "capture.json")):
                    continue
                meta = self._meta(d)
                job = self.jobs.get(d.name)
                rows.append({
                    "slug": d.name, "address": meta["address"], "premise": meta["premise"],
                    "has_capture": (d / "capture.json").exists(),
                    "run": self._run_summary(self._last_run(d, meta, store)),
                    "job": job.to_dict()["state"] if job else None,
                    "updated": max((p.stat().st_mtime for p in d.iterdir() if p.is_file()),
                                   default=0),
                })
        finally:
            store.close()
        rows.sort(key=lambda r: -r["updated"])
        return rows

    def get_deal(self, slug: str, *, background: bool = True) -> dict:
        d = self.deal_dir(slug)
        if not d.is_dir():
            raise BadRequest("unknown deal")
        meta = self._meta(d)
        deal = self._read_json(d / "deal.json") or {}
        store = self._store()
        try:
            run = self._last_run(d, meta, store)
            ratings = self._ratings(deal, store)
        finally:
            store.close()
        job = self.jobs.get(slug)
        subj = deal.get("subject") or {}
        out = (run or {}).get("output") if run else None
        has_capture = (d / "capture.json").exists()
        rid = (run or {}).get("run_id")
        pos = self._position(d, rid)
        pending = False
        if (background and pos is None and out and run_point(out)
                and not (job and job.state == "running")):
            pending = True
            threading.Thread(target=self._make_position, args=(d, rid), daemon=True).start()
        needs = build_needs(out, deal, ratings, has_capture=has_capture,
                            premise=meta["premise"])
        ctx = plain_context(out) if out else {}
        for n in needs:
            if n.get("raw"):
                n["text"] = plain(n["raw"], ctx)
        return {
            "slug": slug, "address": meta["address"], "premise": meta["premise"],
            "address_note": address_note(self._read_json(d / "address_match.json")),
            "has_capture": has_capture, "needs": needs,
            "facts": extra_to_facts(self._read_extra(d)),
            "subject": {"characteristics": subj.get("characteristics") or {},
                        "condition": subj.get("condition"),
                        "target_condition": subj.get("target_condition")},
            "fact_sources": deal.get("subject_fact_sources") or {},
            "record_differences": deal.get("subject_record_differences") or [],
            "coverage": deal.get("fact_sources"),
            "counts": {"candidates": len(deal.get("candidates") or []),
                       "area_sales": len(deal.get("area_sales") or []),
                       "area_sales_rejected": len(deal.get("area_sales_rejected") or [])},
            "run": (run or {}).get("output") if run else None,
            "plain": plain_run((run or {}).get("output") or {}) if run else None,
            "ratings": ratings,
            "position": pos, "position_pending": pending,
            "run_meta": self._run_summary(run),
            "job": job.to_dict() if job else None,
        }

    def report(self, slug: str) -> str:
        """The printable comp report for the deal's latest run."""
        from comping.web.report import render_report
        payload = self.get_deal(slug, background=False)
        d = self.deal_dir(slug)
        rid = (payload.get("run") or {}).get("run_id")
        if payload.get("position") is None and rid:
            self._make_position(d, rid)
            payload["position"] = self._position(d, rid)
        deal = self._read_json(d / "deal.json") or {}
        return render_report(payload, deal)

    @staticmethod
    def _comps(deal: dict) -> dict:
        from comping.models import Comp
        out = {}
        for c in deal.get("candidates") or []:
            if isinstance(c, dict) and c.get("comp_id"):
                try:
                    out[c["comp_id"]] = Comp.from_dict(c)
                except Exception:          # an unreadable record is not offered
                    continue
        return out

    def _ratings(self, deal: dict, store) -> dict:
        """Per candidate: the stored photo / human rating, and the no-photo
        evidence (listing text, assessor card) the owner can judge by."""
        from comping.pipeline.review import describe_rating
        from comping.pipeline.run import listing_key
        fb = deal.get("condition_fallbacks") or {}
        out = {}
        for cid, comp in self._comps(deal).items():
            f = fb.get(cid) if isinstance(fb.get(cid), dict) else {}
            out[cid] = {
                "rating": describe_rating(store.get_rating(cid, listing_key(comp))),
                "guess": f.get("condition"),
                "guess_source": {"listing_text": "listing text",
                                 "assessor_prior": "assessor card"}.get(f.get("source")),
                "evidence": [str(x) for x in (f.get("evidence") or [])][:6],
                "remarks": (comp.remarks or "")[:600] or None,
                "basement_mine": (store.get_comp_fact(cid, "bsmt_finished_sf") or {}).get("value")}
        return out

    def rate(self, slug: str, body: dict) -> dict:
        """Store the owner's condition rating for one sale, then value the house
        again from saved data (no PropStream, no assessor lookups)."""
        from comping.models import CONDITIONS
        from comping.pipeline.review import (RatingConflict, clear_owner_rating,
                                             set_owner_rating)
        d = self.deal_dir(slug)
        deal = self._read_json(d / "deal.json") if d.is_dir() else None
        if not deal:
            raise BadRequest("unknown deal")
        comp = self._comps(deal).get(str(body.get("comp_id") or ""))
        if comp is None:
            raise BadRequest("That sale is not one of this house's comps.")
        cond = body.get("condition")
        if cond not in (None, "") and cond not in CONDITIONS:
            raise BadRequest("Pick one of the six conditions.")
        job = self.jobs.get(slug)
        if job and job.state == "running":
            raise BadRequest("This house is already running. Wait for it to finish.")
        store = self._store()
        try:
            if cond in (None, ""):
                if not clear_owner_rating(store, comp):
                    raise BadRequest("There is no rating of yours on that sale to remove.")
                rating = None
            else:
                try:
                    rating = set_owner_rating(store, comp, cond, body.get("note"),
                                              replace=bool(body.get("replace")))
                except RatingConflict as e:
                    raise Conflict(e.existing)
        finally:
            store.close()
        self.start(slug, capture=False, run_only=True)
        return {"slug": slug, "comp_id": comp.comp_id, "rating": rating}

    def basement(self, slug: str, body: dict) -> dict:
        """Store (or, with a blank, remove) the owner's finished basement figure
        for one sale, then value the house again from saved data."""
        d = self.deal_dir(slug)
        deal = self._read_json(d / "deal.json") if d.is_dir() else None
        if not deal:
            raise BadRequest("unknown deal")
        comp = self._comps(deal).get(str(body.get("comp_id") or ""))
        if comp is None:
            raise BadRequest("That sale is not one of this house's comps.")
        job = self.jobs.get(slug)
        if job and job.state == "running":
            raise BadRequest("This house is already running. Wait for it to finish.")
        sf = _num(body.get("sqft"), float, "finished basement")
        if sf is not None and not 0 <= sf <= 6000:
            raise BadRequest("Finished basement should be between 0 and 6,000 sq ft.")
        store = self._store()
        try:
            if sf is None:
                if not store.clear_comp_fact(comp.comp_id, "bsmt_finished_sf"):
                    raise BadRequest("There is no basement figure of yours on that sale to remove.")
            else:
                store.set_comp_fact(comp.comp_id, "bsmt_finished_sf", sf)
        finally:
            store.close()
        self.start(slug, capture=False, run_only=True)
        return {"slug": slug, "comp_id": comp.comp_id, "sqft": sf}

    def resolve(self, slug: str, body: dict) -> dict:
        """Answer what the tool asked for in one go: facts about this house, a
        different condition to value at, and condition ratings for sales. Then one
        run: a full rebuild when a fact changed, the valuation alone otherwise."""
        from comping.models import CONDITIONS as CONDS
        from comping.pipeline.review import RatingConflict, set_owner_rating
        d = self.deal_dir(slug)
        deal = self._read_json(d / "deal.json") if d.is_dir() else None
        if not deal:
            raise BadRequest("unknown deal")
        job = self.jobs.get(slug)
        if job and job.state == "running":
            raise BadRequest("This house is already running. Wait for it to finish.")
        changes = body.get("facts") or {}
        if not isinstance(changes, dict):
            raise BadRequest("facts must be an object")
        ratings = body.get("ratings") or []
        comps = self._comps(deal)
        todo = []
        for r in ratings if isinstance(ratings, list) else []:
            comp = comps.get(str((r or {}).get("comp_id") or ""))
            cond = (r or {}).get("condition")
            if comp is None:
                raise BadRequest("That sale is not one of this house's comps.")
            if cond not in CONDS:
                raise BadRequest("Pick one of the six conditions.")
            todo.append((comp, cond, (r or {}).get("note")))
        allowed = set(CHAR_FIELDS) | {"condition", "target_condition", "interior_seen",
                                      "scope_notes"}
        changes = {k: v for k, v in changes.items() if k in allowed}
        if not changes and not todo:
            raise BadRequest("Answer at least one of the questions first.")
        if changes:
            meta = self._meta(d)
            current = extra_to_facts(self._read_extra(d))
            self.save(slug, {"premise": meta["premise"], "facts": {**current, **changes}})
        if todo:
            store = self._store()
            try:
                for comp, cond, note in todo:
                    try:
                        set_owner_rating(store, comp, cond, note, replace=False)
                    except RatingConflict as e:
                        raise Conflict(e.existing)
            finally:
                store.close()
        self.start(slug, capture=False, run_only=not changes)
        return {"slug": slug}

    # ---- writing

    def _argv(self, *args: str) -> list[str]:
        return [sys.executable, "-m", "comping.cli", *args]

    def save(self, slug: str, body: dict, *, address: Optional[str] = None) -> Path:
        d = self.deal_dir(slug)
        premise = body.get("premise") or "as_is"
        if premise not in PREMISES:
            raise BadRequest("premise must be as_is or arv")
        extra = facts_to_extra(body.get("facts") or {}, self._read_extra(d) if d.exists() else {})
        if premise == "arv" and not extra.get("target_condition"):
            raise BadRequest("An after-repair value needs the condition the house will be in "
                             "when the work is done.")
        d.mkdir(parents=True, exist_ok=True)
        meta = self._meta(d) if any(d.iterdir()) else {"purpose": "offer"}
        if address:
            meta["address"] = address
        meta["premise"] = premise
        self._write_extra(d, extra)
        self._save_meta(d, meta)
        return d

    def start(self, slug: str, *, capture: bool, run_only: bool = False) -> Job:
        d = self.deal_dir(slug)
        meta = self._meta(d)
        with self._lock:
            old = self.jobs.get(slug)
            if old and old.state == "running":
                raise BadRequest("This house is already running.")
            if capture and any(j.state == "running" and j.steps[j.index]["key"] == "capture"
                               for j in self.jobs.values()):
                raise BadRequest("Another PropStream capture is running. One at a time, so "
                                 "the site sees a single slow visitor.")
            common = ["--out", str(d), "--premise", meta["premise"],
                      "--purpose", meta.get("purpose") or "offer",
                      "--extra", str(d / "extra.yaml")]
            steps = []
            if run_only:
                pass
            elif capture:
                steps.append({"key": "capture", "label": "Pull sales from PropStream",
                              "argv": self._argv("capture", "deal", "--address",
                                                 meta["address"], *common)})
            run_argv = self._argv("run", str(d / "deal.json"), "--json", "--best-effort")
            if run_only:
                steps.append({"key": "run", "label": "Value the house", "argv": run_argv})
            else:
                # a first value fast: records for the subject and comps only, value,
                # then check the area sales and refine the value in place
                steps += [
                    {"key": "rebuild", "label": "Look up records for the comps",
                     "argv": self._argv("capture", "rebuild", *common, "--scope", "comps")},
                    {"key": "run", "label": "Value the house", "argv": run_argv,
                     "first": True},
                    {"key": "refine_lookup", "label": "Check area sales", "refine": True,
                     "argv": self._argv("capture", "rebuild", *common)},
                    {"key": "refine_run", "label": "Refine the value", "refine": True,
                     "argv": run_argv}]
            job = Job(slug, steps)
            self.jobs[slug] = job
        threading.Thread(target=self._work, args=(job, d), daemon=True).start()
        return job

    def _work(self, job: Job, d: Path) -> None:
        env = dict(os.environ, COMPING_DATA_DIR=str(self.data_dir), PYTHONUNBUFFERED="1")
        finished_ok = False
        for i, step in enumerate(job.steps):
            job.index = i
            if step["key"] == "refine_lookup" and not self._refine_needed(d):
                for s_ in job.steps[i:]:
                    s_["skipped"] = True
                job.say("Area sales already checked: the first value is the value.")
                finished_ok = True
                break
            step["expect"] = self._expect(step, d)
            step["began"] = time.time()
            job.say(f"== {step['label']}")
            quiet = step["key"] in ("run", "refine_run")   # stdout is one JSON document
            try:
                proc = self.spawn(step["argv"], cwd=str(self.cwd), env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT if not quiet
                                  else subprocess.PIPE, text=True, bufsize=1)
            except OSError as e:
                job.state, job.error = "failed", f"could not start: {e}"
                break
            job.proc = proc
            captured: list[str] = []
            for line in proc.stdout:            # type: ignore[union-attr]
                (captured.append if quiet else job.say)(line)
            err = proc.stderr.read() if quiet and proc.stderr else ""
            code = proc.wait()
            step["ended"] = time.time()
            job.proc = None
            if job.state == "cancelled":
                break
            if job.refine_stopped:
                job.say("Refining stopped. The first value stands.")
                finished_ok = True
                break
            if quiet and code == 0:
                try:
                    out = json.loads("".join(captured))
                    job.run_id = out.get("run_id")
                    job.say(f"status: {out.get('status')}")
                    point = run_point(out)
                    if step.get("first"):
                        job.first_point = point
                        self._remember_run(d, job.run_id)   # shown now; kept if refining stops
                    elif step["key"] == "refine_run":
                        job.moved = moved_note(job.first_point, point)
                        if job.moved:
                            job.say(job.moved)
                    for r in out.get("escalation_reasons") or []:
                        job.say(f"needs a person: {r}")
                except ValueError:
                    code, err = 1, "the run did not return a result"
            if code != 0:
                tail = (err or "").strip().splitlines()[-1:] or \
                    [ln for ln in job.log[-3:] if not ln.startswith("==")][-1:]
                job.state = "failed"
                job.error = (tail[0] if tail else f"step stopped with code {code}")[:600]
                if err:
                    for ln in err.strip().splitlines()[-15:]:
                        job.say(ln)
                break
        else:
            finished_ok = True
        if job.run_id:
            self._remember_run(d, job.run_id)
        job.finished = time.time()
        if finished_ok:
            if job.run_id:            # under a second; ready when the page shows "done"
                self._make_position(d, job.run_id)
            job.state = "done"

    # ---- where in the range (comping.compute.position), cached per run

    def _position(self, d: Path, run_id: Optional[str]) -> Optional[dict]:
        p = self._read_json(d / "position.json") if run_id else None
        return p if isinstance(p, dict) and p.get("run_id") == run_id else None

    def _make_position(self, d: Path, run_id: str) -> None:
        """One-fact re-runs from the saved deal (well under a second each);
        run after the value is up, never before it. Nothing is written to
        the store; the result is cached next to the deal."""
        with self._lock:
            if str(d) in self._pos_busy:
                return
            self._pos_busy.add(str(d))
        try:
            from comping.compute.position import position
            store = self._store()
            try:
                run = store.get_run(run_id)
                out = (run or {}).get("output")
                deal = self._read_json(d / "deal.json") or {}
                if out:
                    p = position(deal, out, store)
                    p["run_id"] = run_id
                    tmp = d / "position.json.tmp"
                    tmp.write_text(json.dumps(p, indent=1, default=str), encoding="utf-8")
                    tmp.replace(d / "position.json")      # readers never see half a file
            finally:
                store.close()
        except Exception:          # the section is extra; the value stands without it
            pass
        finally:
            with self._lock:
                self._pos_busy.discard(str(d))

    def _remember_run(self, d: Path, run_id: str) -> None:
        meta = self._meta(d)
        meta["last_run_id"] = run_id
        self._save_meta(d, meta)

    def _refine_needed(self, d: Path) -> bool:
        """True when the area-sale check would fetch something new."""
        try:
            from comping.assessor.gather import lookup_estimate
            cap = self._read_json(d / "capture.json") or {}
            return lookup_estimate(cap, self.data_dir).get("new", 0) > 0
        except Exception:          # no readable capture: nothing more to check
            return False

    def _expect(self, step: dict, d: Path) -> str:
        """An honest time expectation for one step, in plain words."""
        if step["key"] == "capture":
            return "Usually 3 to 6 minutes after you sign in"
        if step["key"] == "run":
            return expect_rating(self._photos_to_rate(d))
        if step["key"] == "refine_run":
            return "Under a minute"
        if step["key"] in ("rebuild", "refine_lookup"):
            try:
                from comping.assessor.gather import lookup_estimate
                cap = self._read_json(d / "capture.json") or {}
                est = lookup_estimate(cap, self.data_dir,
                                      scope="comps" if step["key"] == "rebuild" else "all")
            except Exception:
                return "Depends on how many properties are new"
            return expect_lookups(est)
        return ""

    def _photos_to_rate(self, d: Path) -> int:
        """Sales with photos and no saved rating yet: the run rates each one
        (about half a minute apiece). 0 when photo rating is off."""
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return 0
        deal = self._read_json(d / "deal.json") or {}
        todo = [c for c in deal.get("candidates") or []
                if isinstance(c, dict) and c.get("photo_paths") and c.get("comp_id")]
        if not todo:
            return 0
        store = self._store()
        try:
            n = 0
            for c in todo:
                lk = str((c.get("source_ids") or {}).get("listing_id") or "") or "default"
                if not store.get_rating(c["comp_id"], lk):
                    n += 1
            return n
        except Exception:
            return 0
        finally:
            store.close()

    def cancel(self, slug: str) -> None:
        """Stop a running job. While the value is being refined the first
        value stays: the job ends as done, with refining stopped."""
        job = self.jobs.get(slug)
        if job and job.state == "running":
            if job.refining() and job.first_point is not None:
                job.refine_stopped = True
            else:
                job.state, job.error = "cancelled", "Stopped."
            if job.proc:
                job.proc.terminate()

    # ---- API

    def state(self) -> dict:
        return {"deals": self.list_deals(),
                "photo_rating": bool(os.environ.get("ANTHROPIC_API_KEY")),
                "data_dir": str(self.data_dir), "deals_dir": str(self.deals_dir)}

    def create(self, body: dict) -> dict:
        address = " ".join(str(body.get("address") or "").split())
        parsed = parse_address(address)
        if parsed is None or not (parsed.city or parsed.zip):
            raise BadRequest('Enter the full address, like "437 Patricia St, Elkhorn, WI".')
        slug = slugify(address)
        d = self.save(slug, body, address=address)
        self.start(slug, capture=not (d / "capture.json").exists())
        return {"slug": slug}

    def rerun(self, slug: str, body: dict) -> dict:
        d = self.deal_dir(slug)
        if not d.is_dir():
            raise BadRequest("unknown deal")
        self.save(slug, body)
        fresh = bool(body.get("fresh_capture"))
        self.start(slug, capture=fresh or not (d / "capture.json").exists())
        return {"slug": slug}


# ------------------------------------------------------------------ HTTP

def make_handler(app: App, port_ref: list):
    class Handler(BaseHTTPRequestHandler):
        server_version = "comping-ui"

        def log_message(self, *a):          # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode(), "application/json")

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            return host in {f"{LOOPBACK}:{port_ref[0]}", f"localhost:{port_ref[0]}"}

        def do_GET(self):
            if not self._host_ok():
                return self._json({"error": "local only"}, 403)
            path = self.path.split("?", 1)[0]
            try:
                if path == "/":
                    html = (STATIC / "index.html").read_text(encoding="utf-8")
                    return self._send(200, html.replace("__TOKEN__", app.token).encode(),
                                      "text/html; charset=utf-8")
                if path.startswith("/static/"):
                    f = (STATIC / path[len("/static/"):]).resolve()
                    if STATIC.resolve() not in f.parents or not f.is_file():
                        return self._json({"error": "not found"}, 404)
                    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                    return self._send(200, f.read_bytes(), ctype)
                if path == "/api/state":
                    return self._json(app.state())
                m = re.match(r"^/api/deals/([^/]+)$", path)
                if m:
                    return self._json(app.get_deal(m.group(1)))
                m = re.match(r"^/report/([^/]+)$", path)
                if m:
                    return self._send(200, app.report(m.group(1)).encode(),
                                      "text/html; charset=utf-8")
                return self._json({"error": "not found"}, 404)
            except BadRequest as e:
                return self._json({"error": str(e)}, 400)

        def do_POST(self):
            if not self._host_ok():
                return self._json({"error": "local only"}, 403)
            if not secrets.compare_digest(self.headers.get("X-Comping-Token") or "", app.token):
                return self._json({"error": "Reload the page and try again."}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 200_000:
                    raise BadRequest("too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise BadRequest("expected an object")
                path = self.path.split("?", 1)[0]
                if path == "/api/deals":
                    return self._json(app.create(body))
                if path == "/api/photo-key":
                    return self._json(app.set_key(body))
                m = re.match(r"^/api/deals/([^/]+)/(run|cancel|rate|resolve|basement)$", path)
                if m and m.group(2) == "basement":
                    return self._json(app.basement(m.group(1), body))
                if m and m.group(2) == "resolve":
                    return self._json(app.resolve(m.group(1), body))
                if m and m.group(2) == "rate":
                    return self._json(app.rate(m.group(1), body))
                if m and m.group(2) == "run":
                    return self._json(app.rerun(m.group(1), body))
                if m:
                    app.cancel(m.group(1))
                    return self._json({"ok": True})
                return self._json({"error": "not found"}, 404)
            except Conflict as e:
                return self._json({"error": "conflict", "existing": e.existing}, 409)
            except BadRequest as e:
                return self._json({"error": str(e)}, 400)
            except ValueError:
                return self._json({"error": "bad request"}, 400)

    return Handler


def make_server(app: App, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    port_ref = [port]
    srv = ThreadingHTTPServer((LOOPBACK, port), make_handler(app, port_ref))
    port_ref[0] = srv.server_address[1]
    srv.daemon_threads = True
    return srv


def serve(port: int = DEFAULT_PORT, *, open_browser: bool = True,
          deals_dir: Optional[str] = None) -> int:
    data = Path(os.environ.get("COMPING_DATA_DIR", "data"))
    deals = Path(deals_dir or os.environ.get("COMPING_DEALS_DIR", "deals"))
    app = App(deals, data)
    try:
        srv = make_server(app, port)
    except OSError as e:
        print(f"could not open port {port} on this computer: {e}", file=sys.stderr)
        return 1
    url = f"http://{LOOPBACK}:{srv.server_address[1]}/"
    print(f"comping is open at {url} (this computer only). Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        for slug in list(app.jobs):
            app.cancel(slug)
        srv.server_close()
    return 0
