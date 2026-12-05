# Comping tool: Phase 1 build spec (slim)

Method: `docs/knowledge-base.md` (KB v1.1). Shared types: `comping/models.py`
(do not change field names; add fields only if this spec says so).
Python 3.11+, stdlib + numpy + PyYAML. Tests with pytest.

Hard rules (KB A.2), enforced in code:
- A comp without a source ID never enters a grid (R18).
- All arithmetic is in `comping/compute`. No model output is ever used as a number.
- No ILLUSTRATIVE KB number is shipped as a rate. Illustrative numbers may appear
  only in `tests/` fixtures.
- Every rejected candidate is stored with a reason.
- Outputs say "comp analysis", never "appraisal". No seller names in outputs.
- `None` means unknown, never zero.

Layout:

```
comping/models.py            shared dataclasses (done)
comping/compute/             pure, deterministic, no I/O, no network
comping/store/               SQLite + photo folder
comping/vision/              photo condition rating (Anthropic API)
comping/pipeline/            screening, ranking, run orchestration, memo
comping/backtest/            hold-out accuracy test
comping/propstream/          browser worker (built later; emits deal JSON)
comping/cli.py               `comping` command
tests/
```

## 1. compute  (`comping/compute/`)

Export everything from `comping/compute/__init__.py`.

### grid.py
```python
def months_between(start: date, end: date) -> float      # days / 30.44 (KB 8.8)
def time_factor(contract_date, effective_date, *, rate_pct_per_month=None,
                series=None) -> float
    # linear: 1 + rate/100 * months.  series: dict {"YYYY-MM": index}; factor =
    # index[effective month] / index[contract month] (KB 8.8). Exactly one of the two.
    # Missing month in series -> ValueError.
def cash_equivalent(price, concessions_usd, market_reaction=1.0) -> float
    # price - concessions*reaction. concessions None -> price unchanged.
    # Negative concessions (would be a positive adjustment) -> ValueError (KB 3.3).
def effective_contract_date(comp, median_contract_to_close_days=40) -> tuple[date, bool]
    # contract_date if known, else closing_date - median days, estimated=True (KB 8.8)
def build_row(comp: Comp, subject: Subject, premise: str, effective_date: date,
              rates: RateTable, *, time_series: dict | None = None,
              months_override: float | None = None) -> GridRow
```
`build_row` order (KB 7.1, 7.3):
1. `concessions` line = -(concessions * reaction); reaction from Rate `concessions`
   (unit ratio; default 1.0 if no rate and concessions known). cash_equivalent = price + line.
2. `conditions_of_sale`: comp.conditions_of_sale_pct (of cash-equivalent price) if not None.
3. `expenditures_after`: + comp.expenditures_after_usd if not None.
4. `time`: applied to the running price after 1-3. Uses time_series if given,
   else Rate `time` (pct_per_month, linear), else no line and "time" added to
   `missing_rates` unless a Rate `time` exists with value 0 (analysed, flat).
   Dollar amount rounded to `rates.time_round_to` (0 = no rounding).
   `months_override` replaces the date arithmetic (used by the KB 13 test,
   which states whole months).
   time_adjusted = running price after this step.
5. Property lines, additive on time_adjusted, comp toward subject (CBS, KB 7.5),
   using `subject.valued_characteristics(premise)` and `subject.valued_condition(premise)`:
   - `location`: comp.location_adj_usd if not None.
   - `condition`: walk the C ladder from comp.condition to subject condition, summing
     step rates `cond:C5->C4`, `cond:C4->C3`, `cond:C3->C2`, `cond:C2->C1`,
     `cond:C6->C5`. Unit usd, or pct (of the comp's time_adjusted price). Comp worse
     than subject -> positive. A missing step rate -> add that line name to
     missing_rates and make no condition adjustment. Either condition None -> missing_rates "condition".
   - `gla`: (subject - comp) sf * rate `gla` (usd_per_sf); 0 if |diff| <= rates.gla_threshold_sf.
   - `bath_full`, `bath_half`: (subject - comp) count * rate, separate lines.
   - `bsmt_finish`: (subject - comp) finished sf * rate (usd_per_sf).
   - `garage_stall`: (subject - comp) stalls * rate.
   A line is skipped when either value is None (note it in a GridLine with amount 0
   and note "unknown"? No: skip silently but record in row.missing_rates as
   "data:<line>"). A difference with no rate -> missing_rates gets the line name.
   Zero differences produce no GridLine.
6. adjusted = time_adjusted + sum(property lines).
   net = adjusted - sale_price. gross = sum(abs(amount)) over EVERY line including
   concessions and time, never netting (KB 13.4). pct of sale_price.
   lines_adjusted = count of non-zero lines.

### qc.py
```python
def tightening_test(unadjusted: list[float], adjusted: list[float]) -> dict
    # {unadj_range, adj_range, unadj_std, adj_std, tightened: bool}  (KB 8.5; population std)
def sensitivity(comps, subject, premise, effective_date, rates, line, candidate_values,
                *, exclude=(), **build_kw) -> list[dict]
    # for each candidate value of Rate `line`: adjusted price per comp, range_all,
    # range_excl (excluding comp_ids in `exclude`)  (KB 13.5)
def gross_flags(rows) -> dict[comp_id, str|None]   # ">25%: explain" / ">40%: support only" (KB 10.1)
def bracketing(comps, subject, premise) -> dict    # per feature (gla, condition, baths, garage,
    # bsmt_finish): {"superior": bool, "inferior": bool, "bracketed": bool}  (KB 6.4)
```

### reconcile.py
```python
def weights(rows: list[GridRow], comps: list[Comp]) -> tuple[dict, dict]
    # KB 10.2 + 8.8 + 14.9: w = 1/(gross_pct + 0.02); x0.5 if comp.unresolved_issue or
    # concessions unknown (concessions_usd is None); x0.9 if contract date estimated;
    # x1.25 if same_subdivision; normalise. Returns (weights, reasons).
def reconcile(rows, comps, *, weights_override: dict | None = None,
              round_to=1000.0) -> Reconciliation
    # weighted_value = sum(w*adjusted). point = rounded to round_to, then clamped
    # inside [min adjusted, max adjusted]. range_low/high = min/max adjusted over
    # comps with weight >= 0.15 (all comps if fewer than 2 qualify); never outside
    # the full adjusted min/max.
def base_grade(rows, comps, recon, effective_date) -> tuple[str, list[str]]
    # KB 10.3. half_range_pct = (range_high-range_low)/2/point.
    # A: >=3 comps, all contract dates <= 6 mo, half_range <= 3%, at most one comp gross >= 15%
    # B: >=3 comps, all <= 12 mo, half_range <= 6%
    # C: half_range <= 10%
    # D: otherwise, or < 3 comps.
def apply_caps(grade, rates: RateTable, comps, premise, *, subject_interior_seen=True,
               has_scope=True, market_thin_or_fast=False, used_lines: set[str] | None = None)
               -> tuple[str, list[str]]
    # R19: arv and not has_scope -> D.
    # R20: fallback rates among used_lines: one -> cap B, two or more -> cap C.
    # R22: rate.level county -> B, region -> C, state/none -> C, and D if two or more
    #      used lines at state/none level or fallback.
    # R21: subject interior not seen -> cap C.
    # R23: premise arv and any used comp with condition_confidence in (inferred_weak, none) -> cap C.
    # 6.6: market_thin_or_fast -> cap B.
    # A cap never raises a grade. Return reasons naming the rule.
```

### mao.py
```python
def mao(arv: float, inp: MaoInputs) -> dict
    # seventy_pct_screen = arv*screen_pct - rehab
    # selling = round(arv*selling_cost_pct, selling_round_to)
    # flip = arv - selling - rehab - rehab*contingency_pct - months*per_month
    #        - buy_closing - arv*target_profit_pct
    # wholesale = flip - assignment_fee.  Return all components (KB 11.4).
```

### rates.py  (per-deal derivation, pure numpy)
```python
def monthly_medians(sales: list[dict]) -> dict   # sales: {date, price, gla_sf}; -> {"YYYY-MM": {n, median_price, median_ppsf}}
def time_trend(sales, effective_date, *, window_months=18, min_n=20) -> dict
    # OLS of ln(price/gla) on month index (fractional months before effective date).
    # Returns {rate_pct_per_month, std_err, n, t_stat, method, usable: bool, note}.
    # usable False when n < min_n. Seasonality warning in note if window < 12 months.
def gla_rate(sales, *, time_rate_pct_per_month=0.0, effective_date=None, min_n=15) -> dict
    # sales: {price, gla_sf, date, bsmt_finished_sf?, baths_full?, garage_stalls?, condition?}
    # time-adjust prices, OLS price ~ gla (+ controls that are present on >= 80% of rows
    # and vary). Guardrails (KB 8.9 step 9): coefficient must be > 0 and < median $/sf;
    # else usable False. Returns {rate_usd_per_sf, std_err, n, median_ppsf, ratio_to_avg,
    # controls, usable, note}.
def gla_fallback(median_price, median_gla, site_value, fixed_allowance) -> dict
    # KB 14.9 extraction ceiling; returns {ceiling, half_ceiling}
def should_time_adjust(rate_pct_per_month, max_months) -> bool   # R7: >= ~1% over the window
def feature_rates(sales, *, effective_date, time_rate_pct_per_month=0.0, price_level=None,
                  min_n=30, level_gla=None) -> dict
    # KB 8.9 steps 3, 5, 6, 9: ONE log-price model, ln(time-adjusted price) ~ ln(gla)
    # + baths_full + baths_half + garage_stalls + bsmt_finished_sf + condition index
    # (+ ln(lot), year_built when present); regressors known on >= 80% of rows and varying.
    # Wrong-sign feature coefficients dropped and refit. Per line (gla, bath_full,
    # bath_half, garage_stall, bsmt_finish, condition per step): pct, pct_se, t, n,
    # value_usd at price_level (default sample median; GLA: elasticity x level / GLA),
    # usable (right sign, |t| >= 2, n >= min_n, GLA $/sf < median $/sf), reason, and a
    # grouped-data check; > 2x disagreement -> weak_support (still usable).
    # attached: a 0/1 indicator (zero lot line = 1, detached = 0; condo / unknown rows
    # left out of it), no sign rule. It enters the model only with >= 5 sales on each
    # side (MIN_GROUP_N); with fewer it stays out (so it cannot move the other lines or
    # the trim) and a side fit reports pct / t / n for information (diagnostic True).
def subject_price_level(sales, subject_gla, *, effective_date=None,
                        time_rate_pct_per_month=0.0) -> dict
    # median time-adjusted price within +/-25% of subject GLA if >= 10 sales, else all
```

### Required unit test: `tests/test_kb13.py`
Reproduce KB Section 13 exactly using `months_override` (2, 5, 1, 3) and a fixture
rate table (time 0.25 %/mo, concessions 1.0, location -10000 on comp 3 via
location_adj_usd, cond:C4->C3 25000 usd, gla 60 with threshold 25, bath_full 8000,
bath_half 4000, bsmt_finish 20, garage_stall 9000):
- time lines 1700 / 3900 / 900 / 2200; time-adjusted 336700 / 315900 / 352900 / 291200
- adjusted 335700 / 334100 / 318900 / 335200
- net 700 / 16100 / -33100 / 46200; gross 6700 / 28100 / 42900 / 46200
- lines adjusted 3 / 5 / 7 / 4
- weighted value 333440 with override weights 0.4/0.3/0.1/0.2 (C1, C2, C3, C4); point 333000
- sensitivity table for gla at 40/60/80 (KB 13.5), exclude C3
- tightening: unadjusted range 63000, adjusted 16800
- 70% screen 185100; flip MAO 193150; wholesale 183150 (rehab 48000, selling 7%,
  contingency 10%, 5 mo x 2200, buy closing 2800, profit 15%, fee 10000)
Also test: negative concessions raise; un-netted gross with offsetting bath lines;
missing rate reported, not silently zero; caps (R19, R20, R21, R22, R23).

## 2. store  (`comping/store/db.py`)

SQLite file, default `data/comping.db`; photos under `data/photos/<comp_id>/<n>.jpg`.
Paths come from env `COMPING_DATA_DIR` (default `./data`). Never connects to anything else.

Tables (JSON stored as TEXT):
- `runs(run_id TEXT PK, created_at, subject_address, purpose, premise, effective_date,
   subject JSON, market_memo JSON, rates_used JSON, grid JSON, tests JSON, output JSON,
   confidence, status, escalation_reasons JSON, reviewer_notes, code_version)`
   status: running / needs_review / needs_human / complete / failed
- `comps(comp_id TEXT PK, data JSON, sale_price, closing_date, address, updated_at)`
   (data = Comp.to_dict(); a comp is reused across runs)
- `run_candidates(run_id, comp_id, status, reject_reason, distance_mi, rank_score,
   weight, weight_reason, PRIMARY KEY(run_id, comp_id))`
- `ratings(comp_id, listing_key, rating JSON, prompt_version, model, rating_status,
   reviewer_reason, created_at, PRIMARY KEY(comp_id, listing_key))`
- `backtests(id INTEGER PK, run_id, comp_id, actual_price, predicted_point, low, high,
   error_pct, grade, condition_confidence, created_at)`

API: class `Store(data_dir=None)` with `save_comp(comp)` (rejects a comp with no
non-empty source id: raises ValueError, R18), `get_comp(comp_id)`, `save_run(dict)`,
`get_run(run_id)`, `list_runs()`, `set_candidates(run_id, rows)`, `get_candidates(run_id)`,
`save_rating(...)`, `get_rating(comp_id, listing_key)`, `save_backtest(...)`,
`backtests()`, `import_photo(comp_id, src_path) -> stored path`.

## 3. vision  (`comping/vision/rater.py`)

```python
PROMPT_VERSION = "v1"
def rate_listing(photo_paths: list[str], remarks: str | None = None, *,
                 model: str | None = None, client=None) -> dict
```
One API call per listing with all photos (downscale to max 1024 px long edge, JPEG,
cap at 40 photos, spread evenly if more). Returns the house-level JSON of build plan 5.3:
`condition_rating, finish_tier, quality_q, coverage{kitchen,baths_shown,living,basement,exterior},
condition_confidence, rationale[], data_checks[]` plus `prompt_version`, `model`, `n_photos`.
Rubric: UAD definitions from KB 9.8 (C1-C6 table), absolute not relative to neighbours,
any C6 component makes the house C6, rate as of the listing photos only.
Structured output must be validated in code (`validate_rating`): enums checked,
coverage rules applied in code:
- kitchen + >=1 bath + living shown -> `photos` allowed
- kitchen missing or no bath shown -> confidence `inferred_strong` at best (rating unchanged)
- exterior only / no interior -> condition_rating None, confidence `inferred_weak`
- no photos -> no API call; rating None, confidence `none`
Model default from env `COMPING_VISION_MODEL`, else `claude-sonnet-5-5`. API key from
`ANTHROPIC_API_KEY`. `client` injectable for tests (tests must not hit the network).

## 4. pipeline  (`comping/pipeline/`)

Input: a deal file (JSON), the contract the browser worker will later emit:
```json
{"subject": {Subject}, "purpose": "offer", "premise": "arv", "effective_date": "YYYY-MM-DD",
 "candidates": [{Comp}, ...], "area_sales": [{"date","price","gla_sf", ...}],
 "actives": [{"address","list_price","dom","status"}], "mao": {MaoInputs},
 "interior_seen": true, "time_series": {"YYYY-MM": index} }
```
`screen.py`: `screen(candidates, subject, premise, effective_date) -> list[(comp, status, reason)]`
 applying, in order: R18 no source id -> rejected; R2 (sale_type related_party, deed_type
 quit claim / sheriff, multi_parcel, fractional_interest) -> rejected; price <= 0 or no closing date
 -> rejected; arms-length unclear (sale_type other) -> support_only; R4 crosses_boundary with no
 location_adj_usd -> rejected; R5 GLA outside +/-25% -> support_only; condition None ->
 rejected for arv, support_only for as_is (14.9); R23 arv and confidence weaker than
 inferred_strong -> support_only; contract date older than 12 months -> support_only (24 -> rejected);
 R3 reo/short_sale/estate need a condition rating else support_only.
Attachment (`comping/attachment.py`, on Characteristics.attachment: detached /
 zero_lot_line / condo / unknown; set by the mapper for subject, candidates and area sales
 with its source; extra.yaml overrides the subject): a condo comp is rejected for a
 non-condo subject, except a condo-platted twin home (condo_twin) for a zero-lot-line
 subject: support only, with that reason. Rare type: fewer than 3 eligible same-type
 comps within 12 months -> same-type comps are screened again with a 24-month window
 (RARE_TYPE_AGE_MONTHS) before any other-type comp counts; such a comp is time-adjusted
 when the trend is significant, else flagged and weighted x0.75 (reconcile.weights). With
 >= 3 eligible same-type comps, other-type comps become support_only. With fewer,
 run.value_premise keeps other-type comps only when a usable derived `attached` rate
 exists (usd, derived only, no starter row; |t| >= 2, >= 5 sales a side) and the grid
 applies it; otherwise they are support only, "shown as context, not blended into the
 value". For a zero-lot-line subject the mapper also builds candidates from sold rows
 whose detail was not captured (same type, or condo twins): facts from the row and the
 assessor, condition at best the assessor prior (support only for ARV until listing text,
 photos or a person rates them). A summary-field price is confirmed (issue cleared) when
 the assessor records the same valid sale within 1%.
 Attachment study: area sales from other towns (a wider pull, `capture twins`) go to
 deal["attachment_sales"], never to area_sales or comps (other-town candidates cross a
 boundary, R4); rates_gate measures the attached line on subject-town plus those sales
 with one town indicator per town (feature_rates group_field), all other lines from the
 subject town alone.
`rank.py`: `rank(comps, subject, premise, effective_date) -> list[(comp, score)]` KB 6.3: transparent
 additive score (same subdivision, condition match to premise, count of differing features,
 attachment mismatch -3, recency, distance, verification); same-attachment comps sort first. Pick top 3-6 `used` ensuring bracketing where possible.
`rates_gate.py`: build the RateTable for the run: time from `time_series` if present, else
 `compute.time_trend(area_sales)` when usable and R7 says adjust, else Rate time=0 with the
 analysis in basis. Property lines: `compute.feature_rates(area_sales)` converted to dollars
 at the subject price level when usable (source derived, level local, n, basis with the
 percent effect, t, n and the conversion); else the optional last-resort starter sheet
 `rates/starter_rates.yaml` (row: line, value, unit usd / usd_per_sf / pct_of_value, basis,
 entered_by; source starter_sheet, is_fallback True, pct_of_value converted at the price
 level); else missing. Condition: the derived per-step percent applies to every step unless
 the sheet gives that step.
`run.py`: `run_deal(deal: dict, store: Store, *, rate=True, rater=None) -> dict` implementing
 KB 14.8 gates 1-12 in order and writing the run row as it goes. Stops with status
 `needs_human` and escalation reasons on: ARV without scope (R19), < 3 used comps (R1),
 any used comp with missing_rates (cannot compute: list them), adjusted range wider than
 unadjusted (gate 8), grade D (R16), ARV point above the highest candidate sale price in
 12 months (R11). Output dict follows KB 14.7 `valuation_output` plus `memo_markdown`.
 Both ARV and as-is can be requested; as-is runs its own grid with as-is facts.
`memo.py`: short markdown memo: value, range, grade, top three reasons, top three risks,
 comps table, rates used with source, rejected list with reasons, cross-checks
 (actives, neighbourhood ceiling). Titled "Comp analysis".
`review.py`: `export_review(run_id)` writes `data/reviews/<run_id>.html` (comps with
 photo thumbnails, rating, rationale) and `<run_id>.yaml` to edit; `apply_review(yaml)`
 stores human rating changes with reasons (rating_status human_confirmed / human_changed).

## 5. backtest  (`comping/backtest/harness.py`)

`backtest(deals: list[dict], store) -> dict`: each deal's subject is a sold house whose
price is hidden (`actual_price`, `actual_contract_date` at top level). Leakage rules:
effective_date = actual contract date; drop candidates and area_sales with contract/closing
date on or after it, and the subject's own sale. Run `run_deal` (premise as_is, the
subject's condition = its at-sale rating), record error_pct = (point - actual)/actual.
Summary: n, median abs error, share within 5% and 10%, share inside range, by grade and
by condition_confidence. Runs that stop at `needs_human` are counted separately.

## 6. cli  (`comping/cli.py`)

`comping run deal.json`, `comping show RUN_ID`, `comping review RUN_ID`,
`comping apply-review file.yaml`, `comping backtest dir/`, `comping rates check`
(lists lines with no starter rate).

`comping capture login|deal|rebuild`: PropStream browser capture
(`comping/propstream/README.md`). `rebuild` re-makes `deal.json` from a saved
`capture.json` with public assessor facts; it makes no PropStream visits. It
exits 3 when an assessor source shows a CAPTCHA, block page, error or a page it
does not know.

## 7. assessor sources  (`comping/assessor/`)

Public assessor records fill the facts PropStream leaves blank or gets wrong
(size, finished basement, garage, baths, sale validity). Coverage and gaps:
`docs/sources.md`.

- `gather.source_for(city, municipality=None, names=None)` picks the source
  from each property's postal city: Milwaukee -> `milwaukee.py`; Madison ->
  `madison.py`; Waukesha -> `waukesha.py`; Sun Prairie, Sheboygan, Pewaukee ->
  `assessordata.py` (size and year built only); a name on the Accurate
  portal's own municipality list (`accurate.municipality_names`, plus
  `POSTAL_ALIASES` for village/town pairs) -> `accurate.py`, tried in order;
  anything else -> no source, PropStream facts alone. Accurate Towns
  (`AccurateClient.municipality_kind`, read from one record and saved) are
  matched by parcel number only. `--municipality` forces an Accurate
  municipality for every property.
- Every source returns the same record shape (`gla_sf` above grade,
  `bsmt_finished_sf`, `beds`, `baths_full`, `baths_half`, `year_built`,
  `garage_type`, `garage_stalls_est`, `acres`, `units`, `land_use`, `style`,
  `stories`, `sales` [{date, price, validity, conveyance}], `permits`, `found`,
  `source`). A fact a source does not hold is None, never 0, so
  `mapper.merge_facts` falls back to PropStream for it.
- Fact order: assessor, PropStream, listing text; the user's `extra.yaml` wins.
  An assessor `units` count above 1 rejects a candidate ("assessor record: N
  dwelling units") and sets the area-sale unit count.
- `deal["fact_sources"]` = {subject_city, subject_source, subject_found,
  looked_up, found_by_source, note}. The memo prints the note under
  "Property facts", including "No public assessor source is wired for <city>:
  property facts are from PropStream alone" when there is none.
- Owner names and mailing addresses are never stored by any source. Each source
  caches on disk under `<data dir>/assessor/<source>/` so a property (or file)
  is fetched once; a block, CAPTCHA or download error stops the run, no retry loop.
