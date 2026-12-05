---
title: Comping Bot Build Plan (DD-20)
project: Homestead Assets, residential comping bot
version: 1.0
created: 2026-12-05
owner: Paul
audience: builder agent
companion: residential-comping-knowledge-base-v1.1.md (the "KB"). Section numbers below like "KB 8.9" point there.
---

# Comping Bot Build Plan (DD-20)

## 0. Read this first

**What we're building.** An agent that produces an accurate, auditable comp analysis for any single-family house in Wisconsin: market as-is value, ARV for a defined rehab scope, and a maximum offer. It runs without MLS access. It pulls comps and listing photos from PropStream through its own browser, rates condition from photos, runs the adjustment grid in code, and stores everything in Supabase.

**Design priorities, in order:**
1. **Accuracy.** Right comps, verified, condition rated from photos, market-supported adjustments.
2. **Auditability.** Every number traces to a source ID, a photo, or a rate row. Anyone can re-run a deal and get the same answer.
3. **Reasonable build.** Ship Phase 1 as a working tool before building Phases 2–3. Don't over-engineer the schema.

**Where it lives.** Inside the existing `homestead-platform` repo and Supabase project. Use the existing `tasks` table as the job queue. Follow the repo's existing conventions.

**The KB is the method.** This plan says *what to build*. The KB says *how comping works and why*. When the plan says "per KB 7.3," implement what that section describes. If the plan and the KB conflict, the plan wins for build decisions; the KB wins for valuation method. Flag any conflict to Paul.

**Hard rules for the bot (from KB A.2), enforced in code, not just in prompts:**
- No comp enters a grid without a source ID (PropStream property/listing ID, RETR document number, or parcel ID + deed date).
- All arithmetic runs in the compute module. The LLM never calculates a number that appears in an output.
- No illustrative KB number is ever used as a rate.
- Comps are described as of their sale date, from that sale's listing photos.
- Every rejected candidate is stored with a reason.
- Outputs are called "comp analysis," never "appraisal."
- No seller PII in outputs or stored training examples.

---

## 1. Architecture

```
            ┌──────────────────────────────┐
            │  Orchestrator agent          │  (Claude Agent SDK or equivalent)
            │  runs KB Section 4 steps     │
            └──────┬───────────┬───────────┘
                   │           │
     ┌─────────────▼──┐   ┌────▼──────────────────┐
     │ Browser worker │   │ Vision worker         │
     │ PropStream web │   │ photo tagging +       │
     │ (own seat)     │   │ condition rating      │
     └─────┬──────────┘   └────┬──────────────────┘
           │                   │
     ┌─────▼───────────────────▼──────────────────┐
     │ Supabase: tables + Storage (photos)         │
     └─────▲───────────────────▲──────────────────┘
           │                   │
     ┌─────┴──────────┐   ┌────┴──────────────────┐
     │ Compute module │   │ Data loaders          │
     │ (Python): grid,│   │ RETR sales spine,     │
     │ rates, MAO,    │   │ FHFA, V12 parcels,    │
     │ tests          │   │ (Phase 2) API pulls   │
     └────────────────┘   └───────────────────────┘
```

- **Orchestrator.** Turns a deal request into steps, calls workers, applies gates (KB 14.8), writes the output. It makes judgment calls (which candidates look relevant, reading remarks) but never does math.
- **Browser worker.** The only component that touches PropStream. Runs in its own browser profile on its own PropStream seat (see 9, decision D1). One session at a time.
- **Vision worker.** Tags photos and proposes a condition rating using the rubric in Section 5. Returns structured JSON only.
- **Compute module.** Pure Python, deterministic, unit-tested. Takes structured inputs, returns structured outputs. No network calls.
- **Data loaders.** Scheduled jobs that keep the statewide tables fresh.

---

## 2. Phases and what "done" means

| Phase | Goal | Done when |
|---|---|---|
| **1. Per-deal tool** | Accurate, auditable comp analysis for one subject, end to end | Passes the Phase 1 acceptance tests (Section 8.1) on 10 real past deals reviewed by Paul |
| **2. Statewide rates** | Adjustment rates derived per area instead of a starter sheet (KB 8.9) | Rate cache populated for all regions; Phase 2 tests pass |
| **3. Feedback loop** | Measured accuracy by region; tool improves from outcomes | Back-test dashboard live; error targets met or gaps documented |

Build Phase 1 completely before starting Phase 2.

---

## 3. Supabase schema

Keep it lean. Grid detail is stored as JSON on the run, not as one table per line. Column lists below are the minimum; add timestamps (`created_at`, `updated_at`) and foreign keys per repo convention.

### 3.1 Phase 1 tables

**`comp_runs`** — one row per valuation run.
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| task_id | fk → tasks | job queue link |
| state_id | text | subject parcel key (county FIPS + parcel ID, V12 `STATEID` format) |
| subject_address | text | |
| purpose | text | `offer` / `arv_for_lender` / `as_is` / `rental` / `teardown_check` |
| value_premise | text | `as_is` / `arv` |
| rehab_scope | jsonb | scope items + target condition + finish tier; required if `arv` |
| effective_date | date | |
| subject | jsonb | subject record per KB 14.7 (as-is and post-rehab characteristics) |
| market_memo | jsonb | KB 6.6 metrics + time trend with support |
| rates_used | jsonb | each rate: line, value, unit, source (`starter_sheet` / `derived` / `cache:<id>`), level, n |
| grid | jsonb | full adjustment grid per comp, as computed |
| tests | jsonb | tightening test, gross/net per comp, sensitivity results |
| output | jsonb | `valuation_output` per KB 14.7 |
| confidence | text | A–D after all caps (R20, R22, R23) |
| status | text | `running` / `needs_human` / `complete` / `failed` |
| escalation_reasons | text[] | KB A.4 triggers hit |
| reviewer_notes | text | human edits and why |
| code_version | text | git SHA of the compute module, for reproducibility |

**`comps`** — one row per property-sale, reused across runs.
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| state_id | text | parcel key |
| address | text | |
| sale_price | numeric | |
| closing_date | date | |
| contract_date | date null | from listing pending date when visible |
| contract_date_estimated | bool | KB 8.8 |
| sale_type | text | `arms_length` / `reo` / `short_sale` / `estate` / `investor` / `related_party` / `other` |
| concessions_usd | numeric null | null = unknown, never 0 by default |
| concessions_verified | bool | |
| characteristics | jsonb | GLA above grade, beds, baths full/half, basement total/finished/walkout, garage stalls/type, lot, year built, style, quality |
| characteristics_sources | jsonb | which field came from PropStream / assessor / RETR / photos, and conflicts found |
| source_ids | jsonb | `{propstream_id, listing_id, retr_doc, parcel}`; at least one required |
| condition_rating | text | C1–C6 at time of sale |
| condition_confidence | text | `photos` / `inferred_strong` / `inferred_weak` / `none` (KB 3.7) |
| finish_tier | text | `rental_grade` / `retail_flip` / `full_gut_luxury` / `original` |
| rating_status | text | `auto` / `human_confirmed` / `human_changed` |
| verification_log | jsonb | list of {source, date, what was checked} |

Comps are reused: before pulling a comp, check whether it's already stored with photos and a rating. If yes, reuse it. Re-pull only if the record is missing photos or older than the comp's sale (shouldn't happen).

**`comp_run_candidates`** — join of runs to comps, holding run-specific status.
| column | type | notes |
|---|---|---|
| run_id | fk | |
| comp_id | fk | |
| status | text | `used` / `support_only` / `rejected` |
| reject_reason | text null | required if rejected |
| distance_mi | numeric | |
| rank_score | numeric | KB 6.3 |
| weight | numeric null | final reconciliation weight |
| weight_reason | text null | |

**`comp_photos`** — metadata for each stored photo.
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| comp_id | fk | |
| storage_path | text | Supabase Storage path: `comp-photos/{state_id}/{listing_date}/{n}.jpg` |
| listing_id | text | ties photo to the specific sale |
| listing_date | date | |
| seq | int | order in the listing |
| tags | jsonb | vision output per Section 5.2 |

**`retr_sales`** — the statewide sales spine (KB 2.10).
| column | type | notes |
|---|---|---|
| retr_doc | text pk | DOR document number |
| state_id | text | normalized parcel key |
| county | text | |
| municipality | text | |
| conveyance_date | date | |
| sale_price | numeric | |
| property_type | text | as reported |
| deed_type | text | |
| exemption_code | text null | |
| grantor_type, grantee_type | text | individual / LLC / bank / estate / government |
| multi_parcel | bool | |
| arms_length_flag | bool | derived, see 4.4 |
| flip_leg | text null | `buy` / `sell` when part of a flip pair |
| flip_pair_doc | text null | the other leg's document number |
| raw | jsonb | original row, for audit |

**`starter_rates`** — Phase 1 only. A small hand-entered sheet of feature rates by region, used until Phase 2 replaces it. Every row is a fallback (grade cap per R20).
| column | type | notes |
|---|---|---|
| region | text | KB 8.9 region list |
| tier | text | price tercile |
| line | text | `gla`, `bath_full`, `bath_half`, `bsmt_finish`, `garage_stall`, … |
| rate | numeric | |
| unit | text | `pct` or `usd` / `usd_per_sf` |
| entered_by | text | |
| basis | text | how the number was chosen |

### 3.2 Phase 2 tables
- **`property_characteristics`**: cached characteristics for calibration samples, keyed by `state_id`, with source and pull date (PropertyRadar API, or PropStream if no API).
- **`rate_cache`**: one row per rate per segment, per KB 14.5 / 14.7 `rate_table_row` (segment_key, line, level_used, rate, unit, n_local, n_parent, std_err, methods, date_range, refreshed, flags).
- **`v12_parcels`**: the needed columns from the Wisconsin V12 statewide parcel layer (state_id, lat/long, property class, acres, land value, improvement value, ESTFMKVALUE, school district).
- **`fhfa_hpi`**: index series by geography (ZIP, county, metro, non-metro) and period.

### 3.3 Phase 3 table
- **`backtests`**: run_id, holdout sale, predicted point/range, actual price, error %, region, tier, grade, condition_confidence. Also Homestead's own flips: predicted ARV vs. actual resale.

---

## 4. Phase 1 build steps

### 4.1 Compute module (build first)
Pure Python package, e.g. `comping/compute/`. Functions:
- `time_factor(contract_date, effective_date, series)` — index ratio or linear rate (KB 8.8).
- `cash_equivalent(price, concessions, market_reaction)` — never a positive concession adjustment (KB 3.3).
- `apply_transactional(comp, rates)` — sequential: rights, financing/concessions, conditions of sale, expenditures after purchase, time (KB 7.1, 7.3).
- `apply_property(comp, subject, rates)` — additive dollar lines, comp toward subject (CBS, KB 7.5), thresholds (e.g., GLA below threshold = 0).
- `gross_net(grid_row)` — gross sums each line's absolute value; never net lines first.
- `tightening_test(unadjusted, adjusted)` — range and std dev before/after (KB 8.5).
- `sensitivity(grid, line, candidate_rates)` (KB 13.5).
- `weights(grid, flags)` — KB 10.2 formula: 1 ÷ (gross % + 2%), ×0.5 for unresolved issues, ×0.9 for estimated contract date, ×1.25 for same-subdivision/model match, normalize.
- `reconcile(adjusted, weights)` — point (rounded), range (must not extend past highest/lowest adjusted comp without a reason), grade per KB 10.3 then caps.
- `mao(arv, inputs)` — 70% screen and detailed MAO, wholesale variant (KB 11.4).
- `confidence_caps(rates_used, comps)` — apply R20, R22, R23.

**Unit test that must pass exactly:** reproduce KB Section 13 (the corrected v1.1 numbers):
- adjusted prices 335,700 / 334,100 / 318,900 / 335,200
- gross: 6,700 / 28,100 / 42,900 / 46,200
- weighted value 333,440 with weights 40/30/20/10
- sensitivity table in KB 13.5
- 70% screen 185,100; detailed MAO 193,150; wholesale 183,150

### 4.2 Supabase tables
Create the Phase 1 tables in 3.1, plus the `comp-photos` Storage bucket (private).

### 4.3 RETR loader
1. Load DOR's historical monthly RETR CSV files (KB 2.3, source S11). **First inspect the actual CSV schema** and map it to `retr_sales`. Keep the raw row.
2. **2026+ data:** DOR moved RETR into the My Tax Account (MTA) public search in 2026, and 2026 data is available only there (KB 2.3). Check whether MTA offers a bulk export. If not, Phase 1 gets recent sales from PropStream and uses MTA search per parcel to verify price, date and parties on candidates. Report findings to Paul before building around either path.
3. Normalize parcel IDs to the `state_id` format. Keep a log of rows that don't normalize.
4. Schedule monthly refresh.

### 4.4 Arm's-length and flip-pair flags
Rules (tunable, logged):
- `arms_length_flag = true` when: conveyance type is a sale, no exemption code, price above a nominal floor (start at $10,000), not multi-parcel, grantor and grantee not related (no shared surname, not the same entity), grantor not government, deed not quit claim / sheriff's.
- Flip pair: same `state_id`, two arm's-length-or-investor sales within 12 months, first-leg grantee is an LLC/company or the first leg is REO/estate/sheriff's, second-leg price higher. Mark both legs.

### 4.5 Market and time module
For a subject's segment (Phase 1: county + price tier + property type, widening to region if thin):
- Compute KB 6.6 metrics from `retr_sales` (closed sales, medians, rolling 3-month).
- Time trend: index ratio from the most local FHFA series, cross-checked with the sales-spine median series (KB 8.9 step 8). Store both and the one chosen in `market_memo`.
- Active listings and DOM: from PropStream listing pages for the area during the browser session, if available.

### 4.6 Condition steps from flip pairs (Phase 1, data-derived)
From flip pairs in `retr_sales`, compute the time-adjusted resale ÷ purchase ratio by county and price tier, shrunk toward the region when n < 20 (KB 8.9 step 4 formula, k = 25 to start). Use it to support the condition line. For a specific C-step (e.g., C5→C3), combine it with the photo ratings of flip pairs where both legs have photos. That sample grows as comps are rated.

### 4.7 Browser worker: PropStream
**Setup:** dedicated browser profile, dedicated PropStream seat (decision D1). Credentials entered by a human once and kept in the browser profile; the agent never handles the password in plain text.

**Procedure per deal:**
1. Open the subject in PropStream. Capture subject characteristics, sales history, and any listing photos.
2. Run a comp search for sold properties around the subject per the KB 6.2 ladder (start: same area, ≤ 6 months, GLA ±15%, same style; widen one step at a time, logging each widening).
3. For each candidate (target 10–30), check `comps` first. If already stored with photos and a rating, reuse it.
4. Otherwise open the property, capture: sale price, sale date, listing/pending dates if shown, characteristics, sale type flags, remarks, and **all photos from the listing that matches that sale**. Save photos to Storage and rows to `comp_photos`.
5. Capture active and pending listings near the subject for KB 10.4 cross-checks.
6. Record a source ID on every comp. No ID = don't save it as a comp.

**Robustness:**
- Rate limit itself (pause a few seconds between page loads). One session at a time.
- If it gets logged out, hits a CAPTCHA, or sees a page it doesn't recognize: stop, mark the task `needs_human`, and notify. Never attempt to solve a CAPTCHA.
- Screenshot on any failure for debugging.
- Selectors will change. Keep page-reading logic in one place and prefer reading visible text over brittle selectors.

### 4.8 Vision worker
See Section 5. Called once per comp with new photos, and once for the subject (as-is).

### 4.9 Verification
Per comp, before the grid:
- Match to `retr_sales` by `state_id` and date (±60 days). Confirm price, parties, deed type. A mismatch over 2% in price is flagged; the deed/RETR price wins.
- Apply KB 3.1 rejects and the R-rules (R2–R6, R18, R23).
- GLA conflicts: KB 5.2 order; >10% unresolved → support only.

### 4.10 Orchestrator
Implements KB 14.8 gates 1–12 in order, writing to `comp_runs` as it goes. Escalate (`needs_human`) on any KB A.4 trigger. Produces a short human memo: value, range, grade, top three reasons, top three risks, and the comps table with photo thumbnails.

### 4.11 Human review step
While the tool is new: a reviewer sees the top 3–4 comps' ratings with their photos and can confirm or change each rating, with a reason. Changes are stored (`rating_status`, `reviewer_notes`) and become rubric training examples (Section 5.4).

---

## 5. Photo tagging and condition rating

### 5.1 Inputs
All photos from the comp's sale listing, in order, plus the listing remarks if captured.

### 5.2 Per-photo tags (vision worker output)
```json
{
  "photo_id": "uuid",
  "area": "kitchen | bath | living | bedroom | basement | exterior_front | exterior_rear | garage | mechanical | other",
  "materials": {
    "cabinets": "oak_original | painted_shaker | flat_slab_new | other | null",
    "counters": "laminate | solid_surface | granite | quartz | butcher_block | null",
    "flooring": ["carpet", "lvp", "hardwood", "tile", "sheet_vinyl"],
    "fixtures": "original | updated | new | null"
  },
  "age_cues": ["brass_hardware", "almond_fixtures", "popcorn_ceiling", "original_tile"],
  "red_flags": ["water_stain", "foundation_crack", "efflorescence", "damaged_drywall", "missing_trim", "old_furnace", "roof_wear"],
  "renovation_signals": ["fresh_paint", "new_flooring_throughout", "matching_new_fixtures", "new_mechanicals"],
  "notes": "one sentence, factual"
}
```

### 5.3 House-level rating (vision worker proposes, compute module validates)
```json
{
  "condition_rating": "C1-C6",
  "finish_tier": "rental_grade | retail_flip | full_gut_luxury | original",
  "quality_q": "Q1-Q6 | null",
  "coverage": {"kitchen": true, "baths_shown": 1, "living": true, "basement": false, "exterior": true},
  "condition_confidence": "photos | inferred_strong | inferred_weak | none",
  "rationale": ["kitchen fully updated, quartz + painted shaker", "both baths new tile and fixtures", "LVP throughout"],
  "data_checks": [{"field": "bsmt_finished_sf", "record": 0, "photos_show": "finished rec room"}]
}
```

**Rubric (from the UAD definitions in KB 9.8):**
- **C2:** everything visible new or like new, kitchen and baths fully redone, no wear.
- **C3:** kitchen and baths remodeled, most surfaces updated, minimal wear; some original components acceptable.
- **C4:** maintained, dated finishes, moderate wear, minor deferred maintenance.
- **C5:** obvious wear, components near end of life, deferred maintenance throughout, still livable.
- **C6:** damage affecting soundness or livability. **Any C6 component makes the house C6.**
- Ratings are absolute, judged against the definitions, not against neighbors.

**Coverage rules (enforced in code):**
- Kitchen + at least one bath + main living area shown → `photos` confidence allowed.
- Kitchen or every bath missing → confidence drops one level; the rating shifts one step toward the worse end unless remarks explain it.
- Exterior/cover photo only → no interior rating; `condition_confidence` comes from KB 3.7 signals (`inferred_strong` / `inferred_weak` / `none`).
- ARV comps need `photos` or `inferred_strong` (R23).

**`data_checks`** feed back into characteristics: finished basement in photos but not records, carport instead of garage, missing bedroom, etc. They are flagged for review, never silently applied.

### 5.4 Calibration of the vision step
- Build a labeled set: Homestead's own before/after photos with known scope, plus any appraisals received with UAD ratings. Target 50+ houses spread across C2–C6.
- Measure exact-match and within-one-step agreement. Target before trusting auto ratings without review: ≥ 70% exact, ≥ 95% within one step [starting targets; Paul to confirm].
- Every human rating change from 4.11 is added to the labeled set. Re-measure monthly.
- Keep the rubric prompt versioned in the repo; store the prompt version on each rating.

---

## 6. Phase 2 build steps (statewide rates)

1. Load the V12 parcel layer (needed columns only) and FHFA series.
2. Draw local market areas and assign segment keys to `retr_sales` and subjects (KB 8.9 step 1).
3. Pull characteristics for calibration samples: arm's-length sales per segment, 12–24 months, target n 30–50 per local area. Source: PropertyRadar API if decision D2 clears it; otherwise PropStream via the browser worker in overnight batches (slow; prioritize segments where Homestead has deals).
4. Fit the log-price model at local, county, region and state levels; apply shrinkage; convert to dollars at the subject's price level (KB 8.9 steps 3–5).
5. Guardrails and fallbacks (KB 8.9 step 9). Write `rate_cache`.
6. Switch the orchestrator's rate gate from `starter_rates` to `rate_cache`. Keep `starter_rates` only as the last fallback.
7. Quarterly refresh job.

---

## 7. Phase 3 build steps (feedback loop)

1. Back-test job: each month, take recent arm's-length sales with photos, value them as if they were subjects (hide their price), store results in `backtests`.
2. Log every Homestead flip's actual resale against the ARV the tool produced at acquisition.
3. Simple dashboard: median absolute error, % within ±5% and ±10%, by region, tier, grade and condition_confidence.
4. Rule: a region whose back-test median error exceeds the target gets its best grade capped one letter until it improves.

**Starting accuracy targets [Paul to confirm]:** for grade A/B results, median absolute error ≤ 5% and ≥ 80% within ±10%. Grade C results are reported with their measured error, not held to the target.

---

## 8. Acceptance tests

### 8.1 Phase 1
1. Compute module reproduces KB Section 13 exactly (4.1).
2. A run with an ARV premise and no scope stops and asks (R19).
3. A comp without a source ID cannot be saved to a grid (R18).
4. A seeded quit-claim, related-party and multi-parcel sale are rejected with reasons (R2).
5. Gross % is computed line by line; a test with offsetting bath lines shows the un-netted gross.
6. The reported range never extends beyond the adjusted comps without a stored reason.
7. Grade caps: a run using any starter-sheet rate cannot be grade A; an ARV comp with `inferred_weak` condition triggers R23.
8. Comp reuse: a second deal near the first reuses stored comps without re-downloading photos.
9. Browser failure (forced logout) ends in `needs_human` with a screenshot, not a crash or a retry loop.
10. Re-running a completed run with the same inputs and `code_version` gives identical numbers.
11. **Paul review:** 10 real past deals, statewide mix (at least 3 regions, at least 2 rural), compared against what actually happened or against Paul's own comps. Paul signs off.

### 8.2 Phase 2
1. Every region has rate rows for the core lines (time, GLA, basement finish, baths, garage, condition steps).
2. Guardrails reject a seeded model with a negative bath coefficient and fall back to the parent level.
3. A thin rural subject's rates visibly blend toward county/region, and its grade is capped per R22.

### 8.3 Phase 3
1. Back-test job runs monthly and writes to `backtests`.
2. Dashboard shows error by region and grade.

---

## 9. Decisions Paul owns (build can proceed; these gate specific pieces)

| # | Decision | Blocks | Notes |
|---|---|---|---|
| D1 | Dedicated PropStream seat for the agent, and acceptance of PropStream's terms on automated use | 4.7 in production | Shared seats will log each other out. Automated use of a web login may conflict with PropStream's terms; Paul's risk call. |
| D2 | PropertyRadar API for calibration samples (check Wisconsin county coverage, especially listings, and terms on AI use and caching) | Phase 2 step 3 | Without it, Phase 2 uses slower PropStream batches. |
| D3 | 2026+ RETR path (MTA bulk export vs. per-parcel verification) | 4.3 step 2 | Builder reports findings first. |
| D4 | Starter rate sheet values by region | Phase 1 feature lines | Paul/team enter; every row is a disclosed fallback. |
| D5 | Vision accuracy and back-test targets | 5.4, 7 | Starting targets given; Paul confirms. |
| D6 | Human review policy (which deals require review, for how long) | 4.11 | Suggest: all deals until vision targets are met, then grade C/D and any escalation only. |

---

## 10. Out of scope for this build
- Fractional-interest valuation (KB 12.5): the bot values the whole property and flags.
- Commercial and 5+ unit properties.
- States other than Wisconsin (method is portable; data loaders are WI-specific).
- Automated offers. The bot recommends; a human sends offers.
- Real-time MLS integration.

---

## 11. Suggested build order (checklist)
- [ ] Compute module + KB Section 13 unit test
- [ ] Phase 1 tables + Storage bucket
- [ ] RETR historical load + flags; report D3 findings
- [ ] Market/time module with FHFA + sales-spine series
- [ ] Browser worker on a test seat; failure handling
- [ ] Vision worker + rubric v1; labeled set started
- [ ] Verification + orchestrator gates
- [ ] Flip-pair condition support
- [ ] Human review screen
- [ ] Phase 1 acceptance tests; 10-deal Paul review
- [ ] Phase 2 (after sign-off)
- [ ] Phase 3

*End of plan. Contains no seller PII.*
