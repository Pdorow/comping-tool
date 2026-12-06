# Comping tool

Produces a comp analysis for a single-family house: market as-is value, ARV for a
defined rehab scope, and a maximum offer. It is a comp analysis, not an appraisal.

- Method: `docs/knowledge-base.md` (v1.1). Build spec: `docs/SPEC.md`.
- All arithmetic runs in `comping/compute` and is unit-tested against the
  knowledge base's worked example (`tests/test_kb13.py`).
- Data lives in a local SQLite file and photo folder under `data/` (not in git).
  The tool connects to no other database.

## Setup

```
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[vision,dev]"
python -m pytest -q
export ANTHROPIC_API_KEY=...        # only needed for photo condition rating
```

## Use

```
comping rates check            # lists adjustment lines that still have no starter rate
comping run deal.json          # runs the 12 gates, stores the run, prints the memo
comping review RUN_ID          # writes an HTML page and a YAML file to confirm ratings
comping apply-review FILE.yaml
comping backtest DIR/          # hold-out accuracy on sold houses with the price hidden
```

A deal file is the JSON described in `docs/SPEC.md` section 4. The PropStream
browser worker writes these files; they can also be written by hand.

```
comping capture deal --address "437 Patricia St, Elkhorn, WI" --out deals/437-patricia-st
comping capture rebuild --out deals/437-patricia-st --premise arv \
    --extra deals/437-patricia-st/extra.yaml   # adds public assessor facts
comping run deals/437-patricia-st/deal.json
```

`rebuild` picks the assessor source from each property's city: Accurate
Appraisal municipalities (Elkhorn, Whitewater, Monona, Cudahy ...), the City of
Milwaukee's open data, the City of Madison's parcel layer, the City of
Waukesha's Parcel Inquiry map, or assessordata.org (size and year built only)
for Sun Prairie, Sheboygan and Pewaukee. Elsewhere the deal keeps PropStream facts alone and the
memo says so. Coverage, field caveats and gaps: `docs/sources.md`.

## Browser interface

    comping ui

opens the tool at http://127.0.0.1:8765 in your browser. It runs on this
computer only: the server listens on the loopback address, refuses requests
addressed to any other host name, and needs a per-launch token for every change.
Type an address, fill in any facts you know (blank ones come from the public
records), and it pulls the sales from PropStream (you sign in by hand in the
window it opens), looks up the assessor records and values the house. Each
house keeps its folder under `deals/`; "Save and run again" re-values from the
saved sales without visiting PropStream. Stop it with Ctrl+C in Terminal.

## Twin homes (zero lot line)

Set `subject.characteristics.attachment: zero_lot_line` in extra.yaml when the
records do not show it. Twin-home comps are preferred; if fewer than 3 sold in
the last 12 months the window for twin homes widens to 24 months, and detached
sales are shown as context only until the area sales measure a twin-vs-detached
difference. To find more twin homes, a prepared pull plan opens each twin
home's listing and searches nearby towns (run it only once someone has signed
in to PropStream):

    comping capture twins --anchors pulls/twins-elkhorn.yaml --out deals/437-patricia-st
    comping capture rebuild --out deals/437-patricia-st --premise arv --extra deals/437-patricia-st/extra.yaml

## Rates

Time and square-footage rates are derived per deal from the area sales in the
deal file. Every other line comes from `rates/starter_rates.yaml`, which ships
empty on purpose: the knowledge base forbids using its illustrative numbers.
A run stops and names the line when it needs a rate that is not there.
Starter-sheet rates cap the confidence grade (rule R20).
