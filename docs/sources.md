# Public property-fact sources

What `comping capture rebuild` can add to a PropStream capture, by market, and
what is still missing. Checked 2026-12-05. Choice of source: `comping/assessor/gather.py`
(`source_for`, from each property's postal city). Every source drops owner names
and mailing addresses before anything is stored, and caches under
`<data dir>/assessor/<source>/`.

## Wired

| Source | Covers | Facts | Sales | Module |
|---|---|---|---|---|
| Accurate Appraisal portal | every municipality on the portal's own dropdown (113 entries, saved in `comping/assessor/accurate_municipalities.json`, refreshed from the portal on each use); a postal city with the same name uses it, Towns by parcel number only (see below) | above-grade area, finished basement (incl. rec room), beds, full/half baths, year built, style, garage type and sq ft (stalls at 240 sf), grade, kitchen/bath condition, permits | yes, with Valid/Invalid and conveyance | `accurate.py` |
| City of Milwaukee open data: MPROP + Property Sales Data | City of Milwaukee parcels | finished area, beds, full baths, powder rooms, year built, stories, style, units, basement (yes/no), garage type (attached/detached, where filled), lot, land use | valid arm's-length sales list, by year; MPROP last conveyance | `milwaukee.py` |
| City of Madison parcel layer (ArcGIS `Public/Property_Lookup/MapServer/9`) | City of Madison parcels | total living area (above grade), finished basement, basement sq ft, beds, full/half baths, year built, style, stories, units, lot | none | `madison.py` |
| City of Waukesha Parcel Inquiry map (public app linked from the City Assessor page) | City of Waukesha parcels | above-grade area, finished basement + rec room, beds, full/half baths, year built, style, stories, attached/detached/tuck-under garage sq ft, acres | last sale with the assessor's Valid / not valid mark | `waukesha.py` |
| assessordata.org (thin fallback) | Sun Prairie, City of Sheboygan, City and Village of Pewaukee | size (outside measurement), year built, style/stories, last permit date; nothing else | none | `assessordata.py` |

### Attribution

Milwaukee data: "Contains data from the City of Milwaukee Open Data Portal
(data.milwaukee.gov), Creative Commons Attribution (CC-BY)." The same line is
saved in `<data dir>/assessor/milwaukee/meta.json` and on every Milwaukee record
(`attribution`). Keep it on anything shared that uses these facts.

### Accurate: which municipalities, and towns

The portal's dropdown gives bare names ("Delavan"), and several are the Town,
not the City: reading one record in each of 42 nearby municipalities showed
Delavan, Sheboygan Falls, Geneva, Sugar Creek, Darien, Lyons, Richmond, Spring
Prairie, Oregon, Deerfield, Pleasant Springs, Rutland, Albion, Blooming Grove,
Primrose, Caledonia and Burlington Town are Towns; Elkhorn, Whitewater, Monona,
Stoughton, Delafield, Cudahy, Glendale and Burlington are Cities; Fontana,
Williams Bay, Walworth Village, McFarland, Cambridge, Belleville, Brooklyn,
Blue Mounds, Cross Plains Village, Deerfield Village, Oregon Village, Lisbon,
Summit, Bayside, Shorewood and Saukville are Villages. The kind is read from
a record the first time a municipality is used and saved. A postal city
matches a portal name; a Town is searched by parcel number only (its parcels
carry a nearby city's postal name, so a street match could be the wrong
house). The City of Delavan and City of Sheboygan Falls are not on the portal.
The portal does not name counties.

Live checks 2026-12-05 (two addresses each): Cudahy 6004 and 6000 S Packard Ave
(1,487 / 1,594 sf, 3 bed, 2 / 1.5 bath, attached garage); Whitewater 916 and
910 E Main St (1,164 / 792 sf, detached garages; 916 lists 1,698 sf of
basement finish under a 1,164 sf first story, a card oddity worth checking);
Monona 5500 Monona Pass (1,461 sf, 3 bed, 1.5 bath, attached).

### Attachment type (zero lot line, condo, detached)

No source has an attachment field, so `comping/attachment.py` reads it from
several signals and records which one decided (in the comp's verification log,
the area sale's `attachment_source`, and `subject_fact_sources`):
condo land use / condo subdivision / unit number -> condo; listing text
("zero lot line", "twin home", "half duplex", "side by side" next to duplex /
ranch / unit) -> zero lot line; an assessor neighbourhood named "Condo" on a
parcel PropStream calls single family (Elkhorn: "34 Rendon Condo", "33 Nichols
Condo") -> zero lot line; a split lot (PT LOT, 1/2 LOT, "Portion of a lot", a
parcel number ending in a letter) under 7,500 sf built 1970 or later -> zero
lot line (weak). Otherwise single family -> detached. Accurate cards give the
neighbourhood; the other sources rarely help. Some Wisconsin twin homes are
platted as condominiums; those stay condos (rejected) unless the user says
otherwise in extra.yaml.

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

City of Waukesha
- The map's data comes from the city's Portal/ParcelInquiry service through an
  ArcGIS Online proxy (utility.arcgis.com), the URL the public app calls; the
  city's own server asks for a token. No login is involved; only fact fields
  are requested (owner fields never). If the city restricts the proxy, the
  run stops with a clear message.
- MAIN_LV_AREA includes finished basement living area; above grade =
  MAIN_LV_AREA - FN_BSMT_LV_L (2528 Broken Hill Ct: 2,584 - 1,472 = 1,112).
  Finished basement = FN_BSMT_LV_L + FN_BSMT_RC_L.
- Residential fill (13,251 parcels in the main styles): area 99.98%, beds
  99.98%, year built 100%, a garage 83%, finished basement > 0 on 13%.
- Live checks: 2528 Broken Hill Ct (1982 ranch, 1,112 sf + 1,472 finished
  basement, 3 bed, 2.5 bath, 2-stall attached, sold $338,000 2023-09-28, Valid);
  2316 Bramblewood Ct (by tax key; 1972 colonial, 2,748 sf); 1000 Dresser Ave.

assessordata.org
- Size and year built only; sizes are outside measurements (a little high).
  Live checks: Sun Prairie 866 and 899 Steven St (1,232 sf 1977; 1,568 sf
  1978); City of Sheboygan 1013 N 12th St (949 sf, 1874); Pewaukee
  W239 N3194 Pewaukee Rd (1,676 sf, 1960). Some City of Sheboygan records
  have no building block ($0 values). A "View Full Report" PDF exists; not
  fetched.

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

| Market | What was checked | Result |
|---|---|---|
| City of Sheboygan (beds, baths, basement, garage) | sheboyganwi.gov assessor page; Sheboygan County Land Records portal; county open-data parcels | city site shows a Cloudflare bot check (stopped, not attempted); the county portal needs a "Guest Sign In" that accepts terms (not done); county open-data parcels have no building facts. Only assessordata.org size and year built. |
| Waukesha County outside the City (Brookfield, New Berlin, Menomonee Falls ...) | tax.waukeshacounty.gov Property Details | values, acres and legal description only; no building facts |
| Milwaukee and Madison suburbs not on Accurate (Wauwatosa, West Allis, Fitchburg, Middleton ...) | | not checked yet |
| Towns whose parcels use another postal city (Sugar Creek, Geneva, Lyons ... under "Elkhorn", "Lake Geneva") | | on Accurate, but not tried for those postal cities; would need a postal-city -> nearby-towns list |
| City of Delavan, City of Lake Geneva | | not on Accurate |

Condition and remodel status are not in any of these except Accurate's
kitchen/bath condition and permits; photos (or MLS) remain the only real
condition evidence.
