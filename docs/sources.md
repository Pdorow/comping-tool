# Public property-fact sources

What `comping capture rebuild` can add to a PropStream capture, by market, and
what is still missing. Checked 2026-12-05. Choice of source: `comping/assessor/gather.py`
(`source_for`, from each property's postal city). Every source drops owner names
and mailing addresses before anything is stored, and caches under
`<data dir>/assessor/<source>/`.

## Wired

| Source | Covers | Facts | Sales | Module |
|---|---|---|---|---|
| Accurate Appraisal portal | Accurate client towns; wired for Elkhorn (add others to `MUNICIPALITY_BY_CITY`) | above-grade area, finished basement (incl. rec room), beds, full/half baths, year built, style, garage type and sq ft (stalls at 240 sf), grade, kitchen/bath condition, permits | yes, with Valid/Invalid and conveyance | `accurate.py` |
| City of Milwaukee open data: MPROP + Property Sales Data | City of Milwaukee parcels | finished area, beds, full baths, powder rooms, year built, stories, style, units, basement (yes/no), garage type (attached/detached, where filled), lot, land use | valid arm's-length sales list, by year; MPROP last conveyance | `milwaukee.py` |
| City of Madison parcel layer (ArcGIS `Public/Property_Lookup/MapServer/9`) | City of Madison parcels | total living area (above grade), finished basement, basement sq ft, beds, full/half baths, year built, style, stories, units, lot | none | `madison.py` |

### Attribution

Milwaukee data: "Contains data from the City of Milwaukee Open Data Portal
(data.milwaukee.gov), Creative Commons Attribution (CC-BY)." The same line is
saved in `<data dir>/assessor/milwaukee/meta.json` and on every Milwaukee record
(`attribution`). Keep it on anything shared that uses these facts.

### Field caveats

Milwaukee
- `BLDG_AREA` ("total useable floor area") equals the sales file's FinishedSqft
  on 91% of 2026 single-family sales. Neither file has a finished-basement field,
  so the tool treats it as above-grade living area and leaves finished basement
  unknown (None), not 0. A finished basement in Milwaukee must come from the
  listing or the user.
- `PARKING_TYPE` is filled on about 10% of single-family rows (219 of 2,189
  sold in 2026); blank means unknown, so PropStream's garage is kept.
  `PARKING_SPACES` is no longer kept by the city: no stall count.
- The sales files list only sales the City Assessor judged valid arm's-length.
  A sale missing from them is not marked invalid (the files lag a few weeks).
  MPROP's last conveyance is added with its price implied by the 0.3% transfer
  fee and no validity.
- Downloads: MPROP is ~90 MB (23 MB once owner columns are dropped); it and the
  current year's sales file are re-fetched after 30 days, earlier years kept.
  Files are fetched 3 s apart; the portal's S3 redirect is followed without ':443'.
- Match test, 2026 sales file: 3,127 of 3,127 residential sales found by address
  alone, all to the right tax key (ranges like 9306-9308, suffixes like 9324-A,
  garage parcels at the same number handled). Single-family fill: area, beds,
  baths, year built, stories 100%; style 99.8%; lot 99.6%; garage type 10%.

Madison
- `TotalLivingArea` = first + second + third + above-third floor + finished
  attic: above grade. `FinishedBasement` is separate (1913 Manley St: 906 total,
  906 first floor, 386 finished basement).
- No garage and no sales in the layer: garage comes from PropStream and Madison
  sales are not checked for validity.
- Single-family fill (49,806 parcels): living area 99.96%, year built 99.96%,
  beds 99.95%; finished basement > 0 on 64%.
- One query per property (parcel first, then house number + street), 3-5 s
  apart, cached as JSON per parcel or address (misses too).

## Not covered yet (PropStream facts alone)

| Market | Why | What would close it |
|---|---|---|
| City of Waukesha | Not an Accurate client; no open parcel-characteristics layer found in the source check | Waukesha County or city GIS, or MLS access |
| City of Sheboygan | Only assessordata.org, which shows style, sq ft and year built (no baths, basement or garage) | assessordata.org as a thin source, or MLS |
| Sun Prairie (866 Steven St) | assessordata.org only, same thin fields | as above |
| Milwaukee and Madison suburbs (Wauwatosa, West Allis, Fitchburg, Middleton, Town of Madison ...) | postal city "Milwaukee"/"Madison" parcels outside the city are simply not found | each municipality's own assessor, or MLS |
| Walworth towns other than Elkhorn | Accurate covers many (Delavan, Whitewater, Williams Bay ...) but only Elkhorn is mapped | add the postal city to `MUNICIPALITY_BY_CITY` and test two addresses |

Condition and remodel status are not in any of these except Accurate's
kitchen/bath condition and permits; photos (or MLS) remain the only real
condition evidence.
