# Back-test: what five rounds showed (settled 2026-12-10)

The tool was scored against sold houses with the sold price hidden, valued
"as is" on the day before the sale from data saved at capture time
(`backtest/`, kept on Paul's Mac and out of git). Only listed (MLS) sales of
single-family houses count as valid; deed-only transfers do not.

After round 5 Paul chose to stop tuning rounds and settle the tool around
the evidence-based confidence label. No further back-test pulls are planned.

## How to read the numbers

- **Miss**: tool value against the sold price, in percent (minus is low).
- **Seen** houses informed a fix later on, so their scores flatter the
  tool. Only **fresh** houses (rounds 4 and 5) are a clean test.
- **Label**: High / Fair / Low from points of doubt in the evidence
  (`comping/compute/confidence.py`); High is 0-4 points, Fair 5-6, Low 7 or more.
  The cut-offs were set on the 29 houses seen in rounds 1-4 and then checked
  on round 5.

## The rounds

| Round | Houses | Score at the time | What it taught |
|---|---|---|---|
| 1 pilot | 4 (+1 later) | 1 of 4 within 10% | The pipeline runs end to end; condition from assessor cards is weak. |
| 2 tuning | 15 (12 listed) | 12 listed sales: median 4.0%, 9 within 10%, 10 in range | Pick listed sales only; deed-only transfers are not market answers. |
| 3 | 7 new | median 17.3%, 2 within 10%, runs low (-13%) | Small-town and bath-cap dials hurt; condition evidence drives the misses. |
| 4 (fresh) | 10 | median 5.8%, 6 within 10%; four big misses | The letter grade (A-D) did not track accuracy: it came from range width. Basement facts and dated or fixer houses cause the tails. |
| 5 (fresh) | 9 | median 11.7% as frozen; 9.1% after undoing the town rule | The parcel-town rule hurt (comps split at West Allis / Town of Delavan) and was undone for comps. The evidence label held on fresh houses. |

Round 5 pulled 9, not 10: both Lake Geneva seeds found no qualifying sale
even at 3 miles (an open pick-filter question).

## Where it stands (code as of this file)

Re-scored from saved data with the settled code (town rule undone, label on):

| Set | Houses | Median miss | Within 10% | Within 15% | Lean | Inside range |
|---|---|---|---|---|---|---|
| Fresh, rounds 4+5 | 19 | 8.0% | 12 | 14 | -5.6% | 13 |
| Round 5 alone | 9 | 9.1% | 6 | 8 | -9.1% | 7 |
| All valid | 38 | 7.6% | 24 | 30 | -3.5% | 30 |

Label against the miss:

| Label | Fresh houses (19) | All valid (38) |
|---|---|---|
| High | 6: median 3.0%, 5 within 10%, none over 20% | 10: median 2.0%, 9 within 10%, none over 20% |
| Fair | 7: median 8.0%, 4 within 10%, 1 over 20% | 15: median 9.4%, 8 within 10%, 3 over 20% |
| Low | 6: median 15.2%, 3 within 10%, 3 over 20% | 13: median 9.7%, 7 within 10%, 3 over 20% |

High is the label that has earned trust. Fair and Low differ mainly in tail
risk on fresh houses; on all 38 their medians are close. The plain line under
each label (`LABEL_LINE`) is written from these numbers; samples are small.

The range is a separate calculation with a floor of 5% plus 1.5% per point of
doubt (at most 20%). It holds 30 of 38 sold prices and 13 of 19 fresh ones,
below the 80% aim on fresh houses.

## What limits accuracy

1. **Condition.** Listed sales are rarely fixers (about 1 dated pick in 90
   listings read), the photo rater sees finish quality but not datedness
   reliably, and many comps' condition is only guessed. Most big misses are
   condition calls.
2. **Finished basement.** Assessor records often show none while the MLS
   total counts the whole basement footprint, finished or not. Using the MLS
   difference made five seen houses worse; the conflict is now a warning and a
   point of doubt, and the assessor figure is kept.
3. **Thin markets.** Small towns (Delavan, Lake Geneva) and old comps leave
   few close sales; typical figures stand in for local rates.

## Open proposals (not applied)

1. **Photo-checked basement credit.** Credit the MLS basement figure only when
   the listing photos show a finished lower level (the v2 photo prompt records
   finish era and datedness; it would need a finished-lower-level field). On
   fresh houses the MLS figure fixed 1417 Wyoming Way (-14.9% to +3.4%) but
   overshot 812 S East Ave (-11.7% to +10.6%).
2. **C3 vs C4 step.** Pooled over 204 saved sales (log-price fit with area,
   size, age, lot and month), C3 sold 23% above C4 (95% interval 16-30%)
   against the built-in 8%. Measure it locally before changing it.
3. **The dated-house step** (C4 to C5 when the photos and the words agree) is
   built but off (`DATED_STEP`): it helped one seen house and hurt another.
   The fixer step (C5/C6 vs C4) measured -6% (interval -22% to +9%, n=9), so
   the built-in 15% stays.
4. **Lake Geneva picks.** Find out why seeds there found no qualifying sale.
5. **Fixers** should come from a distressed or off-market list if fixer
   accuracy matters; listed sales rarely include them.

## Where in the range (lean and what would move it)

Paul asked whether the tool can say if a sale is likelier at the low or high
end of the range. Signed signals the value does not already use were tested
on the 38 valid houses (19 fresh; all have now been seen):

| Signal (fires when at least 5% / 3% away) | Right side, all 38 | Right side, fresh 19 |
|---|---|---|
| Same-kind price per sq ft points higher or lower | 11 of 15 | 9 of 11 |
| Best-supported comps (photo-rated, near, recent) vs the value | 8 of 15 | 3 of 5 |
| Two closest sales vs the value | 8 of 18 | 5 of 9 |
| Finished basement the records disagree on (points higher) | 1 of 2 | 1 of 1 |
| PropStream's estimate | not testable (hidden in the back-test) | |

Combined lean calls: "toward the high end" was right 8 of 12 times (5 of 5
fresh) and "toward the low end" 5 of 13 (2 of 5 fresh). But the tool came in
below the sold price on 24 of 38 houses (14 of 19 fresh), so a "high" call is
right about as often as a guess that always says high: the price-per-sq-ft
"higher" signal (7 of 8) has a 14% chance of doing that well by luck. No
signal beats that base rate, and the "low" calls do worse than a coin flip.
So **no lean is shown** (`LEAN_KEYS` is empty); the signals are recorded with
each run for a later look. The steady low lean (-3.5% median) is itself a
finding worth a separate fix.

What is shown instead is **What would move it**: up to four lines on each
side, each an actual one-fact re-run of the valuation from the saved deal
(stored ratings only, nothing written): this house one condition step better
or worse when its condition is a guess (as-is), the finish level one step up
or down (after repairs), the guessed comps one step better or worse
together, the finished basement at the disputed figure, and the value
without the highest or lowest comp when one comp carries a lot or the comps
disagree. A re-run that moves against the change (a reserve comp stepping
in) is left out. The sold price fell between the lowest and highest of these
lines on 15 of 38 houses: they show what each doubt is worth, not a range.

## All valid houses (settled code)

| Round | House | Sold | Tool | Miss | Label (points) | In range |
|---|---|---|---|---|---|---|
| 5 (fresh) | 1417 Wyoming Way, Madison | $328k | $279k | -14.9% | Fair (5) | yes |
| 5 (fresh) | 165 N 85th St, Milwaukee | $476k | $497k | +4.3% | High (4) | yes |
| 5 (fresh) | 1821 Manley St, Madison | $485k | $447k | -7.8% | Low (8) | yes |
| 5 (fresh) | 2416 N 11th St, Sheboygan | $260k | $214k | -17.7% | High (3) | no |
| 5 (fresh) | 30 Powers Ave, Madison | $375k | $345k | -8.0% | Fair (6) | yes |
| 5 (fresh) | 513 Sugar Creek Rd, Delavan | $290k | $262k | -9.7% | Low (11) | yes |
| 5 (fresh) | 530 S 66th St, Milwaukee | $230k | $209k | -9.1% | Low (9) | yes |
| 5 (fresh) | 812 S East Ave, Waukesha | $350k | $309k | -11.7% | Fair (5) | no |
| 5 (fresh) | 8601 Stickney Ave, Milwaukee | $436k | $420k | -3.7% | High (3) | yes |
| 4 (fresh) | 1118 Cottonwood St, Delavan | $305k | $294k | -3.6% | Fair (6) | yes |
| 4 (fresh) | 1139 Dogwood Ln, Waukesha | $424k | $420k | -0.9% | High (3) | yes |
| 4 (fresh) | 15 S Hancock St, Madison | $460k | $248k | -46.1% | Low (9) | no |
| 4 (fresh) | 1817 Wilson Ave, Sheboygan | $242k | $240k | -1.0% | High (2) | yes |
| 4 (fresh) | 2400 S 100th St, Milwaukee | $250k | $363k | +45.2% | Fair (5) | no |
| 4 (fresh) | 308 King William Ct S, Waukesha | $350k | $371k | +6.0% | Fair (5) | yes |
| 4 (fresh) | 3582 Ridgeway Ave, Madison | $305k | $288k | -5.6% | Fair (5) | yes |
| 4 (fresh) | 433 W Rockwell St, Elkhorn | $256k | $203k | -20.7% | Low (9) | no |
| 4 (fresh) | 640 S 104th St, Milwaukee | $180k | $241k | +33.9% | Low (8) | no |
| 4 (fresh) | 703 Saint Clair Ave, Sheboygan | $300k | $307k | +2.3% | High (3) | yes |
| 3 | 1032 Stonehaven Dr, Sun Prairie | $342k | $379k | +10.8% | Low (7) | yes |
| 3 | 149 W Wabash Ave, Waukesha | $330k | $339k | +2.7% | Fair (5) | yes |
| 3 | 1520 Carmen Ave, Sheboygan | $385k | $421k | +9.4% | Fair (5) | yes |
| 3 | 28 Spencer St, Elkhorn | $300k | $256k | -14.7% | Fair (6) | yes |
| 3 | 2910 W Mitchell St, Milwaukee | $231k | $214k | -7.4% | Fair (6) | yes |
| 3 | 3902 Paus St, Madison | $407k | $381k | -6.4% | Low (7) | yes |
| 3 | 735 S 2nd St, Delavan | $480k | $332k | -30.8% | Fair (5) | no |
| 2 | 1019 Glenview Ave, Milwaukee | $350k | $441k | +26.0% | Fair (5) | no |
| 2 | 1074 Mobile St, Lake Geneva | $418k | $471k | +12.7% | Fair (5) | yes |
| 2 | 1218 Georgia Ave, Sheboygan | $225k | $221k | -1.8% | High (4) | yes |
| 2 | 132 S 2nd St, Delavan | $330k | $319k | -3.3% | High (4) | yes |
| 2 | 2824 S 8th St, Sheboygan | $285k | $279k | -2.1% | Low (7) | yes |
| 2 | 4810 Ilene Ln, Madison | $371k | $381k | +2.7% | Low (10) | yes |
| 2 | 638 N Hine Ave, Waukesha | $315k | $320k | +1.6% | High (4) | yes |
| 1 pilot | 1913 Windom Way, Madison | $416k | $363k | -12.8% | Low (7) | yes |
| 1 pilot | 3420 S 12th St, Sheboygan | $270k | $252k | -6.6% | Fair (6) | yes |
| 1 pilot | 431 Dunbar Ave, Waukesha | $320k | $322k | +0.6% | High (4) | yes |
| 1 pilot | 649 Gerard St, Elkhorn | $312k | $366k | +17.3% | Low (7) | yes |
| 1 pilot | 7000 W Stevenson St, Milwaukee | $250k | $240k | -4.0% | Low (10) | yes |
