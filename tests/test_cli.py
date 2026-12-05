"""CLI tests: direct main() calls with a temp data dir (env COMPING_DATA_DIR)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from _synth import asis_deal, holdout_deal
from comping.cli import main

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("COMPING_RATES_FILE", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return tmp_path


def _write(path: Path, obj) -> str:
    path.write_text(json.dumps(obj, default=str))
    return str(path)


def _run_id(text: str) -> str:
    return next(l.split(": ", 1)[1] for l in text.splitlines() if l.startswith("run_id: "))


def test_run_and_show(env, capsys):
    f = _write(env / "deal.json", asis_deal())
    assert main(["run", f, "--no-rate"]) == 0
    out = capsys.readouterr().out
    rid = _run_id(out)
    assert "status: complete" in out
    assert (env / "data" / "comping.db").is_file()
    assert main(["show", rid]) == 0
    memo = capsys.readouterr().out
    assert memo.startswith("# Comp analysis")
    assert "This is a comp analysis, not an appraisal." in memo
    assert main(["show", rid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "complete"
    assert main(["list"]) == 0
    assert rid in capsys.readouterr().out
    assert main(["show", "nope"]) == 1


def test_run_needs_human_prints_reasons(env, capsys):
    d = asis_deal()
    d["candidates"] = d["candidates"][:1]
    assert main(["run", _write(env / "d.json", d), "--no-rate"]) == 0
    out = capsys.readouterr().out
    assert "status: needs_human" in out and "R1" in out


def test_review_and_apply_review(env, capsys):
    assert main(["run", _write(env / "deal.json", asis_deal()), "--no-rate"]) == 0
    rid = _run_id(capsys.readouterr().out)
    assert main(["review", rid]) == 0
    out = capsys.readouterr().out
    ypath = out.split("edit then apply: ")[1].strip()
    data = yaml.safe_load(open(ypath))
    data["reviews"][0]["decision"] = "confirm"
    data["reviews"][0]["reason"] = "matches photos"
    yaml.safe_dump(data, open(ypath, "w"))
    assert main(["apply-review", ypath]) == 0
    assert "1 applied" in capsys.readouterr().out


def test_backtest_command(env, capsys):
    d = env / "bt"
    d.mkdir()
    for s in range(3):
        _write(d / f"deal{s}.json", holdout_deal(s))
    assert main(["backtest", str(d)]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["n"] == 3 and res["n_valued"] >= 2


def test_rates_check_lists_empty_lines(env, capsys):
    assert main(["rates", "check"]) == 0
    out = capsys.readouterr().out
    assert "lines with no starter rate" in out
    for line in ("gla", "bath_full", "garage_stall", "cond:C4->C3"):
        assert f"  {line}\n" in out


def test_cli_subprocess(env):
    f = _write(env / "deal.json", asis_deal())
    e = dict(os.environ, PYTHONPATH=str(ROOT))
    p = subprocess.run([sys.executable, "-m", "comping.cli", "run", f, "--no-rate"],
                       capture_output=True, text=True, env=e, cwd=str(env))
    assert p.returncode == 0, p.stderr
    rid = _run_id(p.stdout)
    p2 = subprocess.run([sys.executable, "-m", "comping.cli", "show", rid],
                        capture_output=True, text=True, env=e, cwd=str(env))
    assert p2.returncode == 0 and "# Comp analysis" in p2.stdout
