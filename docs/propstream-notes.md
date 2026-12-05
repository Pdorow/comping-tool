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
