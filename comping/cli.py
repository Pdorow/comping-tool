"""`comping` command line (SPEC 6).

  comping run deal.json [--no-rate] [--json]
  comping show RUN_ID [--json]
  comping list
  comping review RUN_ID
  comping apply-review file.yaml
  comping backtest dir/ [--rate]
  comping rates check
  comping ui [--port 8765]
  comping capture login
  comping capture browser      (keep a signed-in window open; capture runs attach to it)
  comping capture deal --address "866 Steven St, Sun Prairie, WI" --out deals/<slug>
  comping capture rebuild --out deals/<slug> --premise arv --extra x.yaml [--municipality Elkhorn]
  comping backtest-pilot capture|run [--plan pulls/backtest-pilot.yaml] [--out backtest/pilot]
  comping capture twins --anchors pulls/twins-elkhorn.yaml --out deals/<slug>
      [--premise as_is|arv] [--purpose offer] [--extra extra.yaml] [--max-candidates 20]

Data lives under env COMPING_DATA_DIR (default ./data).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional


def _store():
    from comping.store import Store
    return Store()


def _load_json(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _fmt_value(b: Optional[dict]) -> str:
    if not b:
        return "n/a"
    return f"{b['point']:,.0f} (range {b['low']:,.0f} - {b['high']:,.0f}, grade {b['grade']})"


def cmd_run(args) -> int:
    from comping.pipeline.run import run_deal
    deal = _load_json(args.deal)
    if getattr(args, "best_effort", False):
        deal["best_effort"] = True
    store = _store()
    out = run_deal(deal, store, rate=not args.no_rate)
    if args.json:
        print(json.dumps({k: v for k, v in out.items() if k != "memo_markdown"},
                         indent=2, default=str))
        return 0
    print(f"run_id: {out['run_id']}")
    print(f"status: {out['status']}")
    print(f"market as-is: {_fmt_value(out.get('market_as_is'))}")
    print(f"arv: {_fmt_value(out.get('arv'))}")
    if out.get("investor_mao"):
        m = out["investor_mao"]
        print(f"investor MAO: flip {m['flip']:,.0f}, wholesale {m['wholesale']:,.0f}, "
              f"70% screen {m['seventy_pct_screen']:,.0f}")
    for r in out.get("escalation_reasons") or []:
        print(f"needs a person: {r}")
    return 0


def cmd_show(args) -> int:
    run = _store().get_run(args.run_id)
    if run is None:
        print(f"no run {args.run_id}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(run, indent=2, default=str))
        return 0
    out = run.get("output") or {}
    memo = out.get("memo_markdown")
    if memo:
        print(memo)
    else:
        print(f"run {run['run_id']}: status {run['status']} (no output yet)")
        for r in run.get("escalation_reasons") or []:
            print(f"- {r}")
    return 0


def cmd_list(args) -> int:
    for r in _store().list_runs():
        print(f"{r['run_id']}  {r['created_at']}  {r['status']:<12} {r['confidence'] or '-'}  "
              f"{r['premise'] or '-'}  {r['subject_address'] or ''}")
    return 0


def cmd_review(args) -> int:
    from comping.pipeline.review import export_review
    try:
        h, y = export_review(args.run_id, _store())
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f"review page: {h}")
    print(f"edit then apply: {y}")
    return 0


def cmd_apply_review(args) -> int:
    from comping.pipeline.review import apply_review
    res = apply_review(args.file, _store())
    for a in res["applied"]:
        print(f"applied: {a['comp_id']} {a['status']} {a['condition_rating']}")
    for e in res["errors"]:
        print(f"error: {e}", file=sys.stderr)
    print(f"{len(res['applied'])} applied, {len(res['skipped'])} skipped, "
          f"{len(res['errors'])} errors")
    return 1 if res["errors"] else 0


def cmd_backtest(args) -> int:
    from comping.backtest.harness import backtest
    deals = []
    for p in sorted(Path(args.dir).glob("*.json")):
        data = _load_json(str(p))
        deals.extend(data if isinstance(data, list) else [data])
    if not deals:
        print(f"no deal files (*.json) in {args.dir}", file=sys.stderr)
        return 1
    res = backtest(deals, _store(), rate=args.rate)
    summary = {k: v for k, v in res.items() if k not in ("results",)}
    print(json.dumps(summary, indent=2, default=str))
    return 0


def cmd_rates(args) -> int:
    from comping.pipeline.rates_gate import (load_starter_sheet, missing_starter_lines,
                                             rates_from_rows)
    sheet = load_starter_sheet()
    print(f"starter sheet: {sheet['source']}")
    for p in sheet["problems"] + rates_from_rows(sheet["rows"])[1]:
        print(f"problem: {p}")
    missing = missing_starter_lines(sheet["rows"])
    if missing:
        print("lines with no starter rate:")
        for ln in missing:
            print(f"  {ln}")
    else:
        print("every starter line has a rate")
    return 0


def cmd_capture(args) -> int:
    try:
        from comping.propstream import runner
    except ImportError as e:  # playwright missing
        print(f"capture needs the browser extra: pip install -e '.[browser]' ({e})",
              file=sys.stderr)
        return 1
    if args.action == "login":
        return runner.login()
    if args.action == "browser":
        return runner.browser_host()
    if args.action == "rebuild":
        if not args.out:
            print("capture rebuild needs --out (a folder with capture.json)", file=sys.stderr)
            return 1
        from pathlib import Path
        from comping.assessor.accurate import AssessorBlocked
        from comping.assessor.gather import fill_rates, rebuild
        try:
            deal = rebuild(Path(args.out), premise=args.premise, purpose=args.purpose,
                           extra=runner.load_extra(args.extra), data_dir=runner.data_dir(),
                           municipality=args.municipality, scope=args.scope)
        except AssessorBlocked as e:
            print(f"rebuild stopped: {e}", file=sys.stderr)
            return 3
        print(json.dumps(fill_rates(deal), indent=1))
        return 0
    if args.action == "twins":
        if not args.anchors or not args.out:
            print("capture twins needs --anchors (plan YAML) and --out (the deal folder)",
                  file=sys.stderr)
            return 1
        return runner.twins(args)
    if not args.address or not args.out:
        print("capture deal needs --address and --out", file=sys.stderr)
        return 1
    return runner.deal(args)


def cmd_pilot(args) -> int:
    """Back-test pilot: capture (PropStream window, fixed pick rule) or run
    (hidden-answer valuation of each captured house, compared with its sale)."""
    from comping.backtest import pilot as bp
    root = Path(args.out)
    if args.action == "capture":
        try:
            from comping.propstream import runner
        except ImportError as e:
            print(f"capture needs the browser extra: pip install -e '.[browser]' ({e})",
                  file=sys.stderr)
            return 1
        args.action_photos = False
        return runner.pilot(args)
    if args.action == "photos":
        from comping.propstream import runner
        args.action_photos = True
        return runner.pilot(args)
    store = _store()
    rows = []
    for f in sorted(root.glob("*/answer.json")):
        if args.only and args.only.lower() not in f.parent.name:
            continue
        res = bp.run_house(f.parent, store, rate=not args.no_rate)
        rows.append({k: res.get(k) for k in ("address", "price", "point", "low", "high",
                                             "grade", "miss_pct", "inside_range", "status")})
    print(json.dumps(rows, indent=1, default=str))
    return 0


def cmd_ui(args) -> int:
    from comping.web.server import serve
    return serve(args.port, open_browser=not args.no_open, deals_dir=args.deals)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="comping", description="Residential comp analysis "
                                "(a comp analysis tool)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a deal file")
    r.add_argument("deal")
    r.add_argument("--no-rate", action="store_true", help="do not call the photo rater")
    r.add_argument("--json", action="store_true")
    r.add_argument("--best-effort", action="store_true",
                   help="always give a value when any comp qualifies: assume, flag and lower "
                        "the confidence instead of stopping to ask")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("show", help="show a run's memo")
    s.add_argument("run_id")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_show)
    ls = sub.add_parser("list", help="list runs")
    ls.set_defaults(fn=cmd_list)
    rv = sub.add_parser("review", help="export a rating review page and YAML")
    rv.add_argument("run_id")
    rv.set_defaults(fn=cmd_review)
    ar = sub.add_parser("apply-review", help="apply an edited review YAML")
    ar.add_argument("file")
    ar.set_defaults(fn=cmd_apply_review)
    bt = sub.add_parser("backtest", help="hold-out back-test over a folder of deal files")
    bt.add_argument("dir")
    bt.add_argument("--rate", action="store_true", help="allow photo rating calls")
    bt.set_defaults(fn=cmd_backtest)
    rt = sub.add_parser("rates", help="starter rate sheet tools")
    rt.add_argument("action", choices=["check"])
    rt.set_defaults(fn=cmd_rates)
    ui = sub.add_parser("ui", help="open the local browser interface (this computer only)")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-open", action="store_true", help="do not open the browser")
    ui.add_argument("--deals", help="deals folder (default ./deals or COMPING_DEALS_DIR)")
    ui.set_defaults(fn=cmd_ui)
    cp = sub.add_parser("capture", help="PropStream browser capture")
    cp.add_argument("action", choices=["login", "browser", "deal", "rebuild", "twins"],
                    help="rebuild: re-make deal.json from a saved capture, with assessor facts; "
                         "twins: the twin-home pull of an --anchors plan into --out")
    cp.add_argument("--anchors", help="twin pull plan YAML (pulls/twins-*.yaml)")
    cp.add_argument("--scope", choices=["all", "comps"], default="all",
                    help="rebuild: comps = look up only the subject and comp candidates "
                         "(area sales use saved records or PropStream facts); a first pass")
    cp.add_argument("--address", help='"<street>, <city>, WI"')
    cp.add_argument("--out", help="output folder, e.g. deals/<slug>")
    cp.add_argument("--premise", choices=["as_is", "arv"], default="as_is")
    cp.add_argument("--purpose", default="offer")
    cp.add_argument("--extra", help="YAML of user facts merged into the deal")
    cp.add_argument("--max-candidates", type=int, default=20)
    cp.add_argument("--municipality", help="force an Accurate Appraisal municipality, e.g. Elkhorn "
                    "(default: source chosen from each property's city)")
    cp.set_defaults(fn=cmd_capture)
    bp = sub.add_parser("backtest-pilot", help="back-test pilot: capture sold houses, run hidden")
    bp.add_argument("action", choices=["capture", "photos", "run"])
    bp.add_argument("--plan", default="pulls/backtest-pilot.yaml")
    bp.add_argument("--out", default="backtest/pilot")
    bp.add_argument("--only", help="one area (capture) or folder name part (run)")
    bp.add_argument("--no-rate", action="store_true", help="no photo rating calls")
    bp.set_defaults(fn=cmd_pilot)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    from comping.keyfile import load_photo_key
    load_photo_key()            # the key saved from the interface, if any (never printed)
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
