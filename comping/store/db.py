"""SQLite store for runs, comps, candidates, ratings, backtests, photos.

Stdlib only. JSON columns are TEXT. Paths come from COMPING_DATA_DIR
(default ./data). Never connects to anything but the local SQLite file.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

from comping.models import Comp

RUN_STATUSES = ["running", "needs_review", "needs_human", "complete", "failed"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, created_at TEXT, subject_address TEXT, purpose TEXT,
  premise TEXT, effective_date TEXT, subject TEXT, market_memo TEXT,
  rates_used TEXT, grid TEXT, tests TEXT, output TEXT, confidence TEXT,
  status TEXT, escalation_reasons TEXT, reviewer_notes TEXT, code_version TEXT);
CREATE TABLE IF NOT EXISTS comps(
  comp_id TEXT PRIMARY KEY, data TEXT, sale_price REAL, closing_date TEXT,
  address TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS run_candidates(
  run_id TEXT, comp_id TEXT, status TEXT, reject_reason TEXT, distance_mi REAL,
  rank_score REAL, weight REAL, weight_reason TEXT,
  PRIMARY KEY(run_id, comp_id));
CREATE TABLE IF NOT EXISTS ratings(
  comp_id TEXT, listing_key TEXT, rating TEXT, prompt_version TEXT, model TEXT,
  rating_status TEXT, reviewer_reason TEXT, created_at TEXT,
  PRIMARY KEY(comp_id, listing_key));
CREATE TABLE IF NOT EXISTS comp_facts(
  comp_id TEXT, field TEXT, value TEXT, note TEXT, created_at TEXT,
  PRIMARY KEY(comp_id, field));
CREATE TABLE IF NOT EXISTS backtests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, comp_id TEXT,
  actual_price REAL, predicted_point REAL, low REAL, high REAL, error_pct REAL,
  grade TEXT, condition_confidence TEXT, created_at TEXT);
"""

_RUN_JSON = ["subject", "market_memo", "rates_used", "grid", "tests", "output",
             "escalation_reasons"]
_RUN_COLS = ["run_id", "created_at", "subject_address", "purpose", "premise",
             "effective_date", "subject", "market_memo", "rates_used", "grid",
             "tests", "output", "confidence", "status", "escalation_reasons",
             "reviewer_notes", "code_version"]
_CAND_COLS = ["status", "reject_reason", "distance_mi", "rank_score", "weight",
              "weight_reason"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dumps(v: Any) -> Optional[str]:
    return None if v is None else json.dumps(v, default=_default)


def _default(o: Any):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if hasattr(o, "to_dict"):
        return o.to_dict()
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def _loads(s: Optional[str]) -> Any:
    return None if s is None else json.loads(s)


class Store:
    def __init__(self, data_dir: str | os.PathLike | None = None):
        self.data_dir = Path(data_dir or os.environ.get("COMPING_DATA_DIR") or "data")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "comping.db"
        self.photos_dir = self.data_dir / "photos"
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # comps ---------------------------------------------------------------
    def save_comp(self, comp: Comp) -> None:
        ids = comp.source_ids or {}
        if not any(str(v).strip() for v in ids.values() if v is not None):
            raise ValueError(f"comp {comp.comp_id!r} has no source ID (R18)")
        if not comp.comp_id:
            raise ValueError("comp has no comp_id")
        d = comp.to_dict()
        self._conn.execute(
            "INSERT OR REPLACE INTO comps VALUES(?,?,?,?,?,?)",
            (comp.comp_id, json.dumps(d), comp.sale_price,
             d.get("closing_date"), comp.address, _now()))
        self._conn.commit()

    def get_comp(self, comp_id: str) -> Optional[Comp]:
        r = self._conn.execute("SELECT data FROM comps WHERE comp_id=?",
                               (comp_id,)).fetchone()
        return Comp.from_dict(json.loads(r["data"])) if r else None

    # runs ----------------------------------------------------------------
    def save_run(self, run: dict) -> None:
        if not run.get("run_id"):
            raise ValueError("run needs run_id")
        row = {k: run.get(k) for k in _RUN_COLS}
        row["created_at"] = row["created_at"] or _now()
        for k in _RUN_JSON:
            row[k] = _dumps(row[k])
        for k in ("effective_date",):
            if isinstance(row[k], date):
                row[k] = row[k].isoformat()
        self._conn.execute(
            f"INSERT OR REPLACE INTO runs({','.join(_RUN_COLS)}) "
            f"VALUES({','.join('?' * len(_RUN_COLS))})",
            [row[k] for k in _RUN_COLS])
        self._conn.commit()

    def get_run(self, run_id: str) -> Optional[dict]:
        r = self._conn.execute("SELECT * FROM runs WHERE run_id=?",
                               (run_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in _RUN_JSON:
            d[k] = _loads(d[k])
        return d

    def list_runs(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT run_id, created_at, subject_address, purpose, premise, "
            "status, confidence FROM runs ORDER BY created_at DESC, run_id"
        ).fetchall()
        return [dict(r) for r in rows]

    # candidates ----------------------------------------------------------
    def set_candidates(self, run_id: str, rows: list[dict]) -> None:
        self._conn.execute("DELETE FROM run_candidates WHERE run_id=?", (run_id,))
        for r in rows:
            self._conn.execute(
                "INSERT INTO run_candidates VALUES(?,?,?,?,?,?,?,?)",
                (run_id, r["comp_id"], *[r.get(k) for k in _CAND_COLS]))
        self._conn.commit()

    def get_candidates(self, run_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM run_candidates WHERE run_id=? ORDER BY rowid",
            (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # ratings -------------------------------------------------------------
    def save_rating(self, comp_id: str, listing_key: str, rating: dict, *,
                    prompt_version: Optional[str] = None,
                    model: Optional[str] = None,
                    rating_status: str = "auto",
                    reviewer_reason: Optional[str] = None) -> None:
        prompt_version = prompt_version or rating.get("prompt_version")
        model = model or rating.get("model")
        self._conn.execute(
            "INSERT OR REPLACE INTO ratings VALUES(?,?,?,?,?,?,?,?)",
            (comp_id, listing_key, json.dumps(rating), prompt_version, model,
             rating_status, reviewer_reason, _now()))
        self._conn.commit()

    def get_rating(self, comp_id: str, listing_key: str) -> Optional[dict]:
        r = self._conn.execute(
            "SELECT * FROM ratings WHERE comp_id=? AND listing_key=?",
            (comp_id, listing_key)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["rating"] = json.loads(d["rating"])
        return d

    def get_human_rating(self, comp_id: str) -> Optional[dict]:
        """The latest person-reviewed rating of a comp under any listing key: a
        rating given before photos arrived (key "default") still holds after."""
        r = self._conn.execute(
            "SELECT * FROM ratings WHERE comp_id=? AND rating_status IN "
            "('human_confirmed','human_changed') ORDER BY created_at DESC LIMIT 1",
            (comp_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["rating"] = json.loads(d["rating"])
        return d

    def delete_rating(self, comp_id: str, listing_key: str) -> None:
        self._conn.execute("DELETE FROM ratings WHERE comp_id=? AND listing_key=?",
                           (comp_id, listing_key))
        self._conn.commit()

    # owner facts about a comp (e.g. its finished basement) ----------------
    def set_comp_fact(self, comp_id: str, field: str, value: Any,
                      note: Optional[str] = None) -> None:
        self._conn.execute("INSERT OR REPLACE INTO comp_facts VALUES(?,?,?,?,?)",
                           (comp_id, field, json.dumps(value), note, _now()))
        self._conn.commit()

    def get_comp_fact(self, comp_id: str, field: str) -> Optional[dict]:
        r = self._conn.execute("SELECT * FROM comp_facts WHERE comp_id=? AND field=?",
                               (comp_id, field)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["value"] = json.loads(d["value"])
        return d

    def clear_comp_fact(self, comp_id: str, field: str) -> bool:
        cur = self._conn.execute("DELETE FROM comp_facts WHERE comp_id=? AND field=?",
                                 (comp_id, field))
        self._conn.commit()
        return cur.rowcount > 0

    # backtests -----------------------------------------------------------
    def save_backtest(self, run_id: str, comp_id: Optional[str],
                      actual_price: float, predicted_point: Optional[float],
                      low: Optional[float] = None, high: Optional[float] = None,
                      error_pct: Optional[float] = None,
                      grade: Optional[str] = None,
                      condition_confidence: Optional[str] = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO backtests(run_id, comp_id, actual_price, predicted_point,"
            " low, high, error_pct, grade, condition_confidence, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (run_id, comp_id, actual_price, predicted_point, low, high,
             error_pct, grade, condition_confidence, _now()))
        self._conn.commit()
        return cur.lastrowid

    def backtests(self) -> list[dict]:
        return [dict(r) for r in
                self._conn.execute("SELECT * FROM backtests ORDER BY id")]

    # photos --------------------------------------------------------------
    def import_photo(self, comp_id: str, src_path: str) -> str:
        """Copy a photo to data/photos/<comp_id>/<n>.jpg and return the path."""
        src = Path(src_path)
        if not src.is_file():
            raise FileNotFoundError(src_path)
        dest_dir = self.photos_dir / comp_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        nums = [int(p.stem) for p in dest_dir.glob("*.jpg") if p.stem.isdigit()]
        dest = dest_dir / f"{max(nums, default=0) + 1}.jpg"
        shutil.copyfile(src, dest)
        return str(dest)
