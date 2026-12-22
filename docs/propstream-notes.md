# PropStream field notes (observed 2026-12-05, web app)

Observed by using the signed-in web app in a normal browser and watching the
requests the app itself makes. Nothing here is a documented API; names can change.
Owner, buyer, seller, agent and lender fields exist in these payloads and must be
dropped at capture time (no seller PII in stored data or outputs).

## Pages and the requests the app makes

- Property page: `https://app.propstream.com/search/<propertyId>`
  loads `GET /eqbackend/resource/auth/ps4/property/<propertyId>?m=F` (JSON detail).
- "Comparables & Nearby Listings" tab loads
  `POST /eqbackend/resource/auth/ps4/property/comparables` with the filter form as
  the JSON body (subjectPropertyId, saleDateMin/Max in epoch ms, squareFeetMin/Max,
  distanceFromSubjectMax, mlsListingStatus "SOLD", listingType "M" (MLS) / "P"
  (public record) / both, bedrooms/bathrooms/yearBuilt/lot min-max, subdivision,
  excludeMultiParcel, cashSale, flipLengthMin/Max ...). The response is a JSON
  array of comparable rows.
- Clicking a row's camera icon opens the photo viewer and loads
  `GET /eqbackend/resource/auth/ps4/property/<compPropertyId>?m=G` (same detail
  shape as the property page).
- Photos: `https://images.propstream.com/<path>/<n>`, n from 1.

UI filter defaults seen on the comps tab: last 12 months, square feet about +/-20%,
0.5 miles, status Sold, data set Both.

## Comparable row (array item) fields

id / propertyId, type ("M" MLS row, "P" public-record row; the same sale can
appear as two rows), yearBuilt, squareFeet, livingSquareFeet, bedrooms, bathrooms,
stories, lotSquareFeet, latitude, longitude, apn, subdivision, landUse,
lastSaleAmount, lastSaleDate (epoch ms), mlsListingAmount, mlsListingDate,
daysOnMarket, flipLength, estimatedValue (their AVM: never a comp input),
imageSetId, primaryImagePath.

## Property detail fields (m=F / m=G)

Characteristics: squareFeet, buildingSquareFeet, livingSquareFeet, grossSquareFeet,
basementSquareFeet (total; there is no finished-basement field), basementType,
garageSquareFeet, garageType, parkingSpaces, bedrooms, bathrooms, fullBathrooms,
stories, yearBuilt, effectiveYearBuilt, lotSquareFeet, lotAcres, fireplaces,
constructionStyle, airConditioningType, heatingType, propertyTypeCode ("SFR"),
landUse, subdivision, apn, apnUnformatted, countyName, latitude, longitude,
address{streetAddress, cityName, stateCode, zip, fips}, multiParcel, flipper,
distressed, foreclosed, hoaPresent.

Sale, public record: lastSaleAmount, lastSaleDate, lastRecordingDate,
purchaseMethod ("Financed" / cash), transactions[] {saleDate, recordingDate,
amount, amountEstimated, documentNumber, documentType, transactionType,
purchaseMethod}, lastSale{}, priorSale{}.

Sale, MLS: mlsListingStatus ("SOLD"), mlsSaleDate, mlsListingDate, mlsUpdateDate,
mlsListingAmount, mlsListingId, mlsBedrooms, mlsBathrooms, mlsSquareFeet,
daysOnMarket, details (listing remarks text), failedListing.

Photos: imageSets[] {date (epoch ms), images[] {url}}, imageSetId,
primaryImagePath.

## Things that matter for accuracy

1. Photo sets carry their own date. One comp showed an MLS sale in Nov 2026 with
   a single photo set dated July 2022. Photos are therefore NOT guaranteed to be
   from the sale being comped. The worker must compare each image set's date with
   the sale date and only treat a set as "photos of this sale" when it falls in a
   window before the sale (suggest: up to 12 months before, never after). Otherwise
   the comp's condition evidence is weaker than `photos` (KB A.2 rule 4, 3.7).
2. A recent MLS sale can have no public-record transaction yet. Its price is then
   only `mlsListingAmount`. It is unknown whether that is the true closed price or
   a derived figure (one comp showed $290,868). Prefer the public-record amount
   when both exist; when only the MLS figure exists mark the comp unverified
   (weight x0.5) until a deed or RETR lookup confirms it. `amountEstimated` on a
   transaction marks an estimated price: never use such a row as a comp price.
3. There is no contract/pending date. `daysOnMarket` plus `mlsListingDate` may
   allow an estimate; otherwise use closing minus the median contract-to-close
   period (KB 8.8) and flag it.
4. No seller-concession field. Concessions stay unknown (KB 14.9).
5. Half baths: `bathrooms` minus `fullBathrooms` (bathrooms may be fractional).
6. Garage stalls: `parkingSpaces`, or garageSquareFeet / ~240 when missing.
7. Finished basement is not in the data; it can only come from photos or remarks.
8. During the first session every request to images.propstream.com returned 503,
   including on PropStream's own search page, so photo download is untested.

## UI observations for the browser runner (2026-12-05)

- After sign-in the app lands on `https://app.propstream.com/search`. A logged-out
  session redirects to `https://login.propstream.com/?prompt=login`.
- A "PropStream Updates" popup can cover the page on first load; it has a "Close"
  button at the bottom.
- Search box placeholder: "Enter State, County, City, Zip Code(s) or APN #". Typing
  shows a react-autosuggest list (`li#react-autowhatever-1--item-0` is the first
  suggestion); the app calls `/property/suggestionsnew?q=...`. Choosing an address
  suggestion opens the property panel at `/search/<propertyId>`.
- Property panel tabs (text): Property Details, MLS Details, Comparables & Nearby
  Listings, Demographics, Tax Information, Mortgage & Transaction History,
  Documents & Reports.
- Comparables tab: "Data Set" radios (Public Record / MLS / Both); "Comparable
  Search" form with Date Range (two date inputs, MM/DD/YYYY), Square Footage
  min/max, Distance (Miles), Bedrooms, Bathrooms, Lot Size, Year Built min/max,
  Property Class, Status (select: Sold ...), Property Type, Public Record Sale
  Situation, Subdivision; a "Reset" link. Changing a control re-runs the search
  (POST /property/comparables). The results table has columns Address, Property
  Type, Photo (camera icon), Status ("MLS Sold" / "Public Record Sold"), Date,
  Amount, with a checkbox per row.
- Clicking a row's camera icon opens a full-panel photo viewer (thumbnails grouped
  under a month-year label, e.g. "July 2022") and loads that property's detail
  JSON (`?m=G`). The viewer closes with an X at top right.
- Prefer reading the JSON responses (Playwright `page.on("response")`) over
  reading the table text. Use text/role locators, not CSS class names (class
  names are hashed).

## Corrections from building the browser runner (2026-12-05, live)

- Session: the sign-in does not survive closing the browser, even with a
  persistent profile. The app keeps `JSESSIONID` session cookies and a
  `sessionStorage.isLoggedIn` flag; only a long-lived `authToken` cookie is kept,
  and it is not enough. The runner therefore waits for a manual sign-in at start.
  The seat allows one active session: signing in elsewhere shows a "Proceed"
  prompt that signs the other session out (a person answers it).
- Search box: the placeholder text disappears on focus, so a placeholder locator
  stops matching once clicked; type into the focused element. The suggestion
  list is `role=option`. Choosing a suggestion does NOT open `/search/<id>`: it
  centres the map and shows a property card; its "Details" button opens the
  panel at `/search/<id>` and loads `?m=F`. Opening a property also loads
  `/property/<id>/contact` (owner contact data: never captured).
- Comparables defaults: the first POST has `distanceFromSubjectMax: null` (the
  "0.5" in the Distance box is only a placeholder), squareFeet +/-20%, sale dates
  12 months, `listingType: null` (= Both). Data Set radios are
  `name=listingType` with values `U` (Public Record), `M` (MLS), `""` (Both).
- Filter inputs carry `name` attributes equal to the request fields
  (`saleDateMin`, `saleDateMax`, `squareFeetMin/Max`, `distanceFromSubjectMax`,
  `bedroomsMin` ...). Editing one re-runs the search after a short debounce;
  several quick edits merge into one search.
- Row cap: a search returns at most 30 rows with no distance set and at most
  100 rows with a distance, nearest first. The runner splits the 18-month area
  pull into 6-month windows and splits a window again when it still returns 100.
- Comparable rows: public-record rows are type `"U"` (not `"P"`); MLS rows are
  `"M"`; the same sale usually appears as both. Rows also carry
  `distanceFromSubject` (miles), `streetAddress`, `address{}`, `status` ("SOLD"),
  `saleDate`/`saleAmount` (= lastSaleDate/lastSaleAmount), `saleAmountEstimated`,
  `garageAvailable` (boolean only: garage stalls are unknown for area sales),
  `pricePerSquareFoot`, `imageUrl`. A row can show an MLS sale price with a
  much older `lastSaleDate` (e.g. MLS $290,868 with lastSaleDate 2016).
- Results table is an ag-grid: each row has `row-id` = type + id (e.g.
  `M1851681047`), cells have `col-id` (`imageUrl` is the camera column), and rows
  render lazily as `.ag-body-viewport` scrolls. Rows with no photos have no camera
  icon, so their detail cannot be loaded this way (they stay area sales only).
- Photo viewer: the comp detail is `?m=G`. It has NO `transactions[]`; the
  public-record sales are `lastSale` / `priorSale` objects (saleAmount, saleDate,
  recordingDate, documentNumber, documentType, transactionType, armsLength,
  interFamily, foreclosure, reoSale, amountEstimated, saleAmountEstimated ...).
  The mapper now reads those when `transactions` is absent; before that fix 12
  of 13 comps fell back to "MLS price only". The subject's `?m=F` detail does have
  `transactions[]` (and `sales[]`). The viewer and the property panel both close
  with `button[name=close]`; the viewer's is the last one.
- Photos: on 2026-12-05 images.propstream.com fails because its TLS certificate
  has expired ("certificate has expired"), so the viewer shows empty frames for
  everyone. The runner does not bypass certificate checks; photo download stays
  untested.
- Distance: the comps search never returns rows beyond about 1 mile, whatever is
  typed in Distance (2, 3 and 5 miles gave identical rows, max ~1.0 mi, Elkhorn
  2026-12-05). The area pull therefore widens by months (18 -> 24), not miles.
- With no sq ft filter (subject GLA unknown) the results mix property types:
  condominiums, commercial, vacant land and county-owned parcels appear. Rows and
  details carry `landUse` / `propertyTypeCode` ("SFR", "CONDO"); the runner skips
  non-single-family rows as candidates and the mapper rejects them (logged).
- Coverage gap (Walworth County / Elkhorn): squareFeet is null on most records,
  including the subject (also yearBuilt, fullBathrooms). In one pull 77% of rows
  had no squareFeet; only 3 of 14 single-family candidates had a GLA. PropStream
  alone cannot support GLA-based adjustments there; a second source (assessor,
  MLS or PropertyRadar) is needed for size.
- Search box: on focus it first shows a "Recent Searches" list (also role=option);
  wait for a suggestion that matches the typed address.
- Address search (from saved lookups, 2026-12-22): the list tolerates some typos itself ("Sun
  Pairie"; "210 E Rener Rd #205" lists 210 Remer Rd #205) but shows a single "No data" option
  for others (Menominee for Menomonie). Listed forms include `W370s1647 Utica Rd`, `182A Main
  St`, `1320 6th St E` and `210 Remer Rd #205`; house and lot-only records can share a title.
  `comping/propstream/address.py` does the matching. When no listed house is clearly the one
  typed, `capture deal` waits for the person to open it in the window.
