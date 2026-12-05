# PropStream intake

Turns what the signed-in PropStream web app already loads into a comping deal
file. Nothing here calls PropStream: `capture.js` only observes the app's own
requests, and `mapper.py` / `photos.py` are pure functions. Field names come from
`docs/propstream-notes.md`.

## Automated runner (`comping capture`)

`runner.py` drives a headed Chromium (Playwright, persistent profile in
`$COMPING_DATA_DIR/browser-profile`) through the steps below and writes
`<out>/capture.json`, `<out>/deal.json` and `<out>/photos/`:

```bash
export COMPING_DATA_DIR=~/comping-tool/data
comping capture deal --address "866 Steven St, Sun Prairie, WI" \
    --out deals/866-steven-st-sun-prairie-wi --premise as_is --extra extra.yaml
comping run deals/866-steven-st-sun-prairie-wi/deal.json
```

If PropStream shows its login page at start-up (it does after every browser
restart) the runner waits up to 10 minutes for you to sign in by hand in that
window; it never types or stores a password. Mid-run login pages, CAPTCHAs and
unknown pages stop the run with `<out>/failure.png` and a non-zero exit.

PropStream has no finished-basement field and no condition, so an as-is run
needs them from you, e.g. `extra.yaml`:

```yaml
interior_seen: true
condition: C4
condition_confidence: photos
subject:
  characteristics:
    bsmt_finished_sf: 0
```

The pulls: tight (Sold, Both, 12 months, sq ft +/-20%, 0.5 -> 1 -> 2 miles until
10 sold sales, then +/-25%), candidates = up to `--max-candidates` rows nearest
in size and distance whose photo viewer can be opened, then the area pull
(2 miles, 18 months, +/-50%) in 6-month windows (split again at the 100-row cap).

## Per-deal procedure (operator driving a signed-in browser)

Pacing rules: one browser session, one tab. Wait a few seconds between page
loads and between clicks that trigger requests. Do not run parallel sessions.
If you are logged out or see a CAPTCHA or challenge page, stop and hand back to
a human. Never try to solve a CAPTCHA or re-authenticate on your own.

1. Open the subject page: `https://app.propstream.com/search/<propertyId>`. Wait
   for it to load fully.
2. Inject `capture.js` (paste into the console, or run it with the browser
   tool's JavaScript call) now, before the Comparables tab is opened. It is safe
   to inject twice. Reload the subject page afterwards only if `window.__comping.details`
   does not contain the subject id (the detail request fires on page load, so
   injecting first and then re-opening the property from search also works).
3. Open the "Comparables & Nearby Listings" tab. Set filters per the KB 6.2
   ladder, one step at a time, recording why you widened: status Sold, data set
   Both (M and P rows are merged later), start at same subdivision / 0.5 mi,
   then 1 mi, then 2 mi; GLA +/-15%, then 25%; last 6, then 12 months. Each
   search the app runs is recorded.
4. Run a second wide pull for area sales (for example 2 miles, 18 months, wide
   GLA band, Sold, Both). These rows feed `area_sales` only (time trend and GLA
   rate); they do not need photo viewing.
5. For every candidate comp you want considered, click its camera icon so the
   photo viewer opens. That loads the comp's detail payload (transactions,
   MLS fields, remarks, image sets). A property with no captured detail is never
   a candidate (it still counts in area_sales from its row).
6. Export the capture. The driver can read only about 1,900 characters per call, so
   read it in chunks: call `window.__compingChunks(1800)` for the count, then
   `window.__compingChunk(i, 1800)` for i = 0..n-1, and concatenate in order
   into `capture.json`. Check that it parses and `details` has the subject.
   PII keys (owner, mailing, buyer, seller, grantee, lender, agent, office, phone,
   email, contact) were already removed in the page.
7. Photos: build the plan with
   `from comping.propstream import download_plan; download_plan(capture)`.
   Each entry is `{comp_id, url, dest}` (dest relative to the photo dir:
   `<comp_id>/<n>.jpg`). Only image sets dated on or before the sale and within
   12 months of it are listed; others are deliberately skipped, because those
   photos are not of the sale being comped. Save the files from the open viewer
   at the same slow pace (`images.propstream.com` returned 503 in the first
   session; if it fails, continue without photos and leave the comp's condition
   evidence weak). The package never downloads anything itself.
8. Build the deal:

   ```python
   import json
   from comping.propstream import build_deal
   cap = json.load(open("capture.json"))
   deal = build_deal(cap, subject_property_id="<id>", purpose="offer",
                     premise="as_is", effective_date="YYYY-MM-DD",
                     photo_dir="photos",
                     extra={"interior_seen": True, "condition": "C4",
                            "condition_confidence": "photos",
                            "mao": {...}})
   json.dump(deal, open("deal.json", "w"), indent=1)
   ```

   `extra` takes user-supplied facts: rehab scope (`rehab_scope`),
   `target_condition`, `finish_tier`, subject `condition`, `mao` inputs,
   `interior_seen` (defaults to False), `time_series`, `actives`.
9. `comping run deal.json`.

## What the mapper decides (and what it leaves open)

- Price and closing date come from the public-record transaction that matches the
  MLS sale within 90 days. Otherwise the MLS sale date and `mlsListingAmount` are used and the
  comp carries `unresolved_issue` "price from MLS field only, no recorded deed
  yet". A transaction with `amountEstimated` true is never a price.
- Contract date is None with `contract_date_estimated` True; concessions stay None;
  finished basement is None; condition is None until photos are rated.
- Deed types: quit claim and sheriff stay in `deed_type` (the pipeline rejects them);
  personal representative -> `estate`; foreclosed -> `reo`; flipper stays
  `arms_length` with a note in `verification_log`.
- Candidate photos are attached only from a qualifying image set (see step 7).
- `estimatedValue` (PropStream's AVM) is never used.
- Area sales carry year built, lot acres, beds and units (the rate model uses ln lot and
  year built as controls). Left out, each logged in `deal["area_sales_rejected"]` with a
  reason (the run reports the counts): no honest price, not arm's length, multi-parcel,
  more than one residential unit, sale date outside the pull window it came from.

## Assessor facts (Accurate Appraisal, Milwaukee, Madison)

`comping capture rebuild` chooses the source from each property's postal city
(`comping/assessor/gather.py`, `source_for`): Accurate Appraisal towns, the City
of Milwaukee's open data (`milwaukee.py`), the City of Madison's parcel layer
(`madison.py`). Other cities keep PropStream facts and the memo says so. Coverage,
field caveats and gaps: `docs/sources.md`. The Accurate details follow.

PropStream leaves size, finished basement and garage blank on most Walworth
sales. `comping/assessor/accurate.py` reads the public building card from the
Accurate Appraisal portal (contract assessor for ~110 Wisconsin municipalities,
including Elkhorn, Delavan, Whitewater, Williams Bay and Sheboygan Falls).

    comping capture rebuild --out deals/437-patricia-st --premise arv \
        --extra deals/437-patricia-st/extra.yaml     # --municipality X forces an Accurate town

re-makes `deal.json` from the saved `capture.json`; it makes no PropStream visits.
It looks up the subject, every candidate and every area row that is not plainly
non-single-family; searches by parcel number first, then by house number and street.

* Fact order: assessor, then PropStream, then listing text; `extra.yaml` always wins.
  The subject's sources are in `subject_fact_sources`; where the user's value differs
  from the assessor's, `subject_record_differences` keeps both and the memo notes it.
  Comps log `fact sources: ...` and the assessor card (grade, kitchen/bath condition).
* Garage stalls are estimated from garage sq ft (240 sf a stall; 484 -> 2).
* The assessor's sale Valid/Invalid mark: an Invalid sale is screened out as not
  arm's length (logged, kept in the reject list). A Valid mark never overrides a
  PropStream non-arm's-length deed type; it is logged.
* Pacing 3-5 s per request, one headless browser. Every record is cached in
  `<data dir>/assessor/accurate/<municipality>/<parcel>.json` (misses too), so a
  parcel is fetched once. A CAPTCHA, block page, HTTP error or unknown page stops
  the run (exit 3). Owner names and mailing addresses are never stored.

## Provisional runs (no photo ratings)

When a comp has no photo rating, `build_deal` stores a low-confidence condition
in `deal["condition_fallbacks"]` (comping/condition_fallback.py, rule-based, no
API calls): listing-description phrases for that sale (only a listing dated
within a year before the sale), assessor permits in the 3 years before, age at
sale, and the assessor kitchen/bath condition as a weak prior. Source is
`listing_text` (evidence phrases found) or `assessor_prior` (nothing in the text).

The run uses them only when no photo or stored rating exists, and then:

* labels the memo and output PROVISIONAL; status is needs_review;
* caps the grade at C and widens the range to at least +/-8% of the point;
* keeps `assessor_prior`-only comps support-only for ARV;
* needs a supported condition step rate for any comp whose condition differs
  from the subject's (none is invented), else that comp stays support-only;
* leaves property lines with no usable rate (t < 2, n too small, wrong sign)
  unadjusted, lists each difference per comp, ranks comps toward matching on
  them, and shows a with/without sensitivity using the unusable estimate.

Every other gate is unchanged; photo ratings replace the fallback as soon as
they exist. Candidates whose listing for the sale says duplex / side-by-side /
two units are rejected at intake.
