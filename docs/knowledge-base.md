---
title: Residential House Comping Knowledge Base
project: Homestead Assets, comping bot (DD-20)
version: 1.1 (statewide, no-MLS revision)
created: 2026-12-05
updated: 2026-12-05
status: revised for agent use; Section 15 items still open for human review
tags: [real-estate, comping, appraisal, ARV, sales-comparison, homestead, knowledge-base]
scope: 1-4 unit residential, single-family focus, statewide Wisconsin (all 72 counties, urban to rural); method usable nationally
---

# Residential House Comping Knowledge Base

> [!info] How to read this file
> - **Purpose.** This is the reference brain for a future comping bot at Homestead Assets, a distressed-residential buyer with properties across Wisconsin. It is meant to take a new analyst (human or bot) to the level of a top residential appraiser or acquisitions analyst.
> - **Status.** Draft v0.9 for review by other models. Section 15 lists the open questions and the places where the industry disagrees.
> - **Evidence tags.** Every factual claim is either cited inline with a link, or marked as one of these:
>   - **[Practice]**: widely taught appraisal or investor practice, with no single authoritative source.
>   - **[Judgment]**: the author's recommendation, open to challenge.
>   - **[ILLUSTRATIVE]**: a made-up number used only to show the mechanics. **Never** use an illustrative number as a real market rate.
> - **Numbering.** Sources are numbered `[S#]` and listed in full in Section 17.
> - **Freshness.** Rules, products and prices change. Facts that were current when this was written (Dec 2026) carry a "checked" note. A bot should re-verify anything time-sensitive before relying on it.

> [!abstract] Changelog: v1.0 → v1.1 (Dec 5, 2026)
> - **Statewide, no fixed rate table.** The bot now derives adjustment rates for each run from the subject's own market and lets thin markets borrow from county, region and state levels (new 8.9). The Madison rate table is replaced by a statewide rate cache keyed by segment (14.5). Confidence grades now follow data depth (8.9 step 11, R22).
> - **No MLS dependency.** New data stack built on WI DOR RETR + the V12 statewide parcel layer + data APIs with MCP access, PropertyRadar first (2.1, 2.4, 2.10). MLS via an agent becomes an optional, deal-by-deal input.
> - **Condition evidence without MLS photos** (new 3.7), with rules on which evidence levels can support an ARV.
> - Madison-specific references generalized throughout; Dane County kept only as a worked example of county records.

> [!abstract] Changelog: v0.9 → v1.0 (Dec 5, 2026)
> - **Agent operating contract added** (Section A below, plus Sections 14.7–14.9): required inputs, hard rules, stop conditions, a missing-data playbook, and JSON record schemas for subject, comp, adjustment and output.
> - **Worked-example errors fixed** (Section 13): Comp 3 gross adjustment was $34,900 / 9.9% because the full-bath and half-bath lines were netted. Corrected to **$42,900 / 12.2%, 7 lines**. The stated ARV range ($325k–$338k) ran above every adjusted comp; corrected to **$325k–$336k**. The attached-vs-detached garage difference on Comp 4 is now called out.
> - **Facts re-verified:** Zillow's live accuracy page now shows **1.83% on-market / 7.01% off-market** median error (was 1.77% / 7.20%). Under UAD 3.6 the legacy form numbers (1004, **1004MC**, **1007**, etc.) are retired in favor of one dynamic URAR. Broad production began Jan 26, 2026. Fannie's HBU guidance is dated Sept 2, 2026; AO-41 was adopted Apr 23, 2026.
> - **New content:** market-conditions analysis (6.6), time-adjustment math (8.8), absolute vs. relative condition ratings (9.8), rehab-scope-to-grid translation (11.8), appraisal waivers and exit risk (11.9), resale seasoning beyond FHA (11.5).
> - **Section 15:** each open question now carries a v1.0 default recommendation, so the bot can run while humans decide.

---

## A. Agent quick start (read this first)

> [!important] Operating contract for any agent using this file
> This section tells a bot *how to run*. The rest of the file tells it *why*. If anything below conflicts with a later section, this section wins for bot behavior.

**A.1 Required inputs before comping.** Do not start a grid until these exist. If one is missing, ask, or record the assumption on the assignment card.
1. Subject address and parcel ID.
2. Purpose: `offer`, `arv_for_lender`, `as_is`, `rental`, or `teardown_check`.
3. Value premise: `as_is`, or `arv` with a **written rehab scope and target condition** (C2/C3). An ARV with no scope is graded D automatically.
4. Effective date (default: today).
5. Data sources available for this run, and whether each one's license allows AI processing (R17). Default stack: RETR sales spine, V12 parcels, PropertyRadar API/MCP, FHFA (2.10). MLS is optional.

**A.2 Hard rules (never break).**
1. **Never invent a comp, a price, a date or a rate.** Every comp row must carry at least one source ID (MLS number, RETR document number, or parcel ID plus deed date). A comp without a source ID is dropped.
2. **Do all arithmetic in code**, not in prose. Time adjustments, grid totals, net/gross %, weights and MAO are computed by a script and the script's output is what gets reported.
3. **Never reuse an [ILLUSTRATIVE] number** from this file as a real rate. If the local rate table (14.5) has no entry for a line, use the fallback in 14.9, lower the confidence grade, and say so.
4. **Describe each comp as of its sale date**, from the listing photos of that sale, never from today's street view or a later listing.
5. **Log every rejected candidate with a reason** (R2, 10.5 #16).
6. **Never call the output an appraisal.** Call it a "comp analysis" or "broker-style valuation."
7. **Keep seller PII out** of every output and every stored training example.

**A.3 Run order.** Follow Section 4 (steps 1–12). The output of each step is a record in Section 14.7's schema.

**A.4 Stop and escalate to a human (Paul) when:** confidence is D (R16); the ARV is above the highest neighborhood sale in 12 months (R11); fewer than 3 verified closed comps survive the ladder (R1); the HBU may be teardown/land (R14); the interest is partial (R15); or a data license is unclear (R17).

**A.5 What a finished run returns.** A point value, a range, a confidence grade, the comp grid, the rate table used (with its sources), the rejection log, the cross-checks (10.4), and, for investor purposes, *market as-is*, *ARV* and *investor MAO* as **three separate numbers** (11.3, 11.4). Format: Section 14.7 `valuation_output`.

---

## Table of contents

A. [Agent quick start (read this first)](#a-agent-quick-start-read-this-first)
0. [Executive summary: the 20 rules that matter most](#0-executive-summary-the-20-rules-that-matter-most)
1. [Core concepts and vocabulary](#1-core-concepts-and-vocabulary)
2. [Where the data comes from](#2-where-the-data-comes-from)
3. [Verifying a sale](#3-verifying-a-sale)
4. [The comping workflow, end to end](#4-the-comping-workflow-end-to-end)
5. [Subject analysis and highest and best use](#5-subject-analysis-and-highest-and-best-use)
6. [Market area, neighborhood and comp selection](#6-market-area-neighborhood-and-comp-selection)
7. [Elements of comparison and adjustment sequence](#7-elements-of-comparison-and-adjustment-sequence)
8. [Deriving adjustments from the market](#8-deriving-adjustments-from-the-market)
9. [Adjustment reference by feature](#9-adjustment-reference-by-feature)
10. [Reconciliation, final value and confidence](#10-reconciliation-final-value-and-confidence)
11. [Investor layer: ARV, as-is, MAO, rentals](#11-investor-layer-arv-as-is-mao-rentals)
12. [Special situations](#12-special-situations)
13. [Worked example: a fully adjusted grid (ILLUSTRATIVE)](#13-worked-example-a-fully-adjusted-grid-illustrative)
14. [Checklists, decision rules and red flags](#14-checklists-decision-rules-and-red-flags)
15. [Open questions and industry disagreements, for reviewers](#15-open-questions-and-industry-disagreements-for-reviewers)
16. [Glossary](#16-glossary)
17. [Sources](#17-sources)

---

## 0. Executive summary: the 20 rules that matter most

1. **Value is a range that the market tells you.** It is not the number you want. Every adjustment must reflect how buyers actually reacted to that difference. Fannie Mae says this outright: adjustments must be "market based," and a rule-of-thumb rate that the market contradicts is inappropriate [S1].
2. **Selection beats adjustment.** The best comp needs the fewest and smallest adjustments [S1]. Most bad comps fail at selection, not in the math.
3. **Comps must compete for the same buyer.** That means the same market area, highest and best use, style, size band, age, quality and condition tier. When you go outside the area, say so and adjust for location [S2].
4. **Use sales, not asks.** Use closed, verified, arm's-length sales. Listings and pendings show the direction of the market but do not prove value. Fannie requires at least three closed comps [S2].
5. **Verify every sale.** Check the price, the date, the concessions, whether it was arm's-length, the condition at the time of sale, and the GLA. One unverified REO, family transfer or "sold as-is to an investor" sale can sink an ARV (Section 3).
6. **Adjust in order.** Transactional elements come first: rights, financing and concessions, conditions of sale, expenditures right after purchase, and market conditions (time). Property elements come after: location, then physical [S6].
7. **Time-adjust from the contract date.** Measure from the comp's contract date (not the closing date) to the effective date, and support it with an HPI, paired resales or a trend analysis. Fannie treats a missing time adjustment, when the data shows one is needed, as unacceptable practice [S1][S14].
8. **The GLA adjustment is a marginal rate.** It is not the average $/sf. Dividing price by square feet includes the land, the kitchen and the roof. The extra 100 sf is worth much less than that [S12].
9. **Below-grade space is not GLA.** Keep basement area (finished and unfinished) on its own line with its own rate. Fannie requires ANSI Z765 measurement [S9][S12].
10. **Use UAD condition (C1-C6) and quality (Q1-Q6) language consistently.** Condition is usually the biggest single adjustment in investor work [S7][S8].
11. **For ARV, comp against rehabbed sales at the finish level you will actually deliver.** A C3 "rental-grade" rehab cannot borrow the price of a C2 designer flip.
12. **For as-is value, comp against as-is sales.** Better still, comp against investor-to-investor sales of similar condition. Do not use "ARV minus repairs" as the only as-is method.
13. **Bracket the subject.** On every key feature, have at least one comp that is superior and one that is inferior [Practice]. The final value must fall inside the range of adjusted comp prices [S1].
14. **There are no hard net/gross percentage limits.** Fannie dropped the old 15%/25% guidelines. Large adjustments are acceptable if supported, but they are a warning sign that the comp may be weak [S1][S15].
15. **Tightening is the test.** Good adjustments pull the adjusted prices closer together. If adjusting widens the spread, something is wrong: a bad rate, double counting, or two different markets mixed together [S12].
16. **Weight by reliability.** Give more weight to comps with the fewest and smallest adjustments, the closest location and date, and the best verification. Do not just average.
17. **AVMs are a sanity check, never the answer.** Zillow reports a 7.01% median error for off-market homes (checked Dec 5, 2026), and that means half of homes miss by more [S10]. Distressed homes are exactly where AVMs fail.
18. **State the value as a point plus a range, with a confidence grade.** List the assumptions, especially rehab scope and condition, that would change it.
19. **Document so it can be audited.** Record which comps were used, which were rejected and why, the source of every rate, and the data date. If a decision can't be reproduced, it can't be trusted.
20. **Respect the data's legal limits.** MLS data carries license terms, and some MLSs restrict sharing it with AI tools [S5]. Seller PII stays out of the shared docs.

---

## 1. Core concepts and vocabulary

### 1.1 What "comping" is

"Comping" is investor and agent shorthand for the **sales comparison approach (SCA)**: you estimate a property's value from the prices of similar properties that sold recently, adjusted for their differences. The SCA is one of three classic approaches. The other two are cost and income. For owner-occupied 1-4 unit homes, the SCA carries the most weight, and Freddie Mac requires an SCA in every appraisal report [S16].

The economic logic rests on the **principle of substitution**: an informed buyer won't pay more for a property than the cost of acquiring an equally desirable substitute [Practice; Appraisal Institute, *The Appraisal of Real Estate*].

### 1.2 Types of value, and why the label matters

| Term | Meaning | Where Homestead uses it |
|---|---|---|
| **Market value** | The most probable price in a competitive, open market, with typical motivation, reasonable exposure, and cash or cash-equivalent terms [Practice; GSE/agency definitions]. | The anchor for everything below. |
| **As-is value** | Market value in the property's current condition, on the effective date. | What a distressed house is worth today, to *any* buyer. |
| **ARV (after-repair value)** | An investor term for the prospective market value *after* a defined scope of repairs is finished. It is the same idea as an appraiser's "subject to completion per plans and specs" value. | Flip and wholetail exit price. Lender loan sizing. |
| **Investor / wholesale value** | The price a cash investor will pay. It is usually set by working backward from ARV (Section 11). | What Homestead can pay, and what an assignment buyer will pay. |
| **Liquidation / quick-sale value** | The price under a short marketing period and strong seller motivation. Not market value. | Downside case and exit stress test. |
| **Assessed value** | The tax roll value. Wisconsin requires assessors to value at market value, but there can be lags and equalization ratios [S20]. | A cross-check only. Never use it as a comp. |
| **AVM estimate** | An automated model output such as a Zestimate or Redfin Estimate. | A sanity check only (Section 2.7). |

### 1.3 The three dates

- **Effective date**: the date the value applies to. For a live deal, that's today.
- **Contract date** of a comp: when buyer and seller agreed on the price. This is the date that matters for time adjustments [S1].
- **Closing (settlement) date** of a comp: when the deed recorded. Public records show only this date, and it often lags the contract date by 30 to 60 days or more [Practice].

Fannie Mae's grid notation is "c" for the contract date and "s" for the settlement date, for example `c02/26` or `s04/26`. Use "Unk" if the contract date is unknown [S1].

### 1.4 Standards that govern professional comping

- **USPAP (Uniform Standards of Professional Appraisal Practice).** The 2024 edition took effect 1/1/2024 and has no end date [S17].
  - Standards Rule 1-4 requires the appraiser to collect, verify and analyze the data needed for each applicable approach.
  - Standards Rule 1-5 requires analyzing any current agreement of sale, option or listing for the subject, and all sales of the subject within the prior three years [S17][S18].
  - USPAP does not prescribe a particular adjustment method. It requires credible, supported results [S18].
  - The Appraisal Standards Board's AO-41, adopted April 23, 2026, covers using technology in an appraisal, including AVMs, regression and generative AI [S5].
- **Fannie Mae Selling Guide.**
  - B4-1.3-08: comparable sales.
  - B4-1.3-09: adjustments.
  - B4-1.3-05: measurement under ANSI Z765.
  - The UAD 3.6 Policy Supplement [S1][S2][S9].
- **Freddie Mac Guide Chapter 5605**: appraisal requirements, mostly parallel to Fannie's [S16].
- **UAD 3.6 and the redesigned URAR.**
  - Broad production (any lender may submit) began **Jan 26, 2026** [S45].
  - Mandatory for new GSE appraisal submissions from **Nov 2, 2026**.
  - The legacy form numbers are gone. One dynamic URAR replaces the 1004, 1073, 2055, 1025 and the add-on forms, including the **1004MC market conditions addendum** and the **1007 comparable rent schedule**. Market analysis and rental information are now sections of the URAR itself [S3][S45]. Expect lenders and appraisers to keep saying "1004" and "1007" informally for years.
  - Lenders that got a policy exception can submit UAD 2.6 until mid-2027 [S3][S4].
  - Under the new form, condition and quality are rated for each unit's interior and each dwelling's exterior, then reconciled [S8].
- **Wisconsin property assessment law.** Wis. Stat. 70.32 and the Wisconsin Property Assessment Manual follow a three-tier hierarchy [S20]:
  - Tier 1: a recent arm's-length sale of the subject.
  - Tier 2: sales of comparable properties.
  - Tier 3: other accepted methods, namely cost or income.

> [!note] Why an investor bot should care about appraisal standards
> Homestead is not an appraiser, and its internal comps don't need to be USPAP-compliant. But the end buyer of a flip usually finances through an appraisal that follows these rules. **An ARV that a lender's appraiser can't reproduce is not a real ARV.** The safe target is "what a competent appraiser would conclude." The bot should never call its output an "appraisal" [Judgment].

---

## 2. Where the data comes from

### 2.1 Source hierarchy for the no-MLS build (v1.1) [Judgment]

The bot is designed to run **without MLS access**, statewide. It leans on Wisconsin's public records for the backbone (every sale, every parcel) and on licensed data APIs for property details and listing evidence. MLS data, when an agent supplies it on a specific deal, is a bonus input, never a dependency.

| Rank | Source | Role in the bot | Strengths | Weaknesses |
|---|---|---|---|---|
| 1 | **WI DOR RETR transfer data** | Backbone: every sale, price, date, parties, deed type | Every recorded conveyance in all 72 counties, off-market included; legally filed price [S11] | Closing date only; no condition, concessions or photos |
| 2 | **Wisconsin V12 statewide parcel layer** | Backbone: geometry, location, assessed land vs. improvement value, school district, property class | Free, statewide, one schema [S47] | No building characteristics, no sale prices [S47] |
| 3 | **Data API with MCP access (PropertyRadar first; ATTOM, RentCast, HouseCanary as alternates)** | Property characteristics, comp candidates, transaction chains, sale-type tags, listings | Structured, agent-callable, nationwide [S48][S49][S50][S51] | Repackaged public record and listing data; characteristics can be stale; coverage varies by county |
| 4 | **Municipal assessor records** | Fill and correct GLA, basement, baths, year built | Most detailed source of characteristics | ~1,850 municipalities, inconsistent formats, many contract assessors [S47] |
| 5 | **Listing-photo evidence (API listing records, portal archives, street-level imagery)** | Condition at sale | The only practical non-MLS evidence of interior condition | Patchy; portals remove photos; scraping raises terms-of-service issues (2.5) |
| 6 | **FHFA HPI (county, ZIP, metro, non-metro)** | Time adjustments | Standardized, free [S37] | Lags; may not match segment |
| 7 | **AVMs (from the APIs above)** | QC flag only | Instant | Large error off-market and on distressed homes [S10] |
| — | **MLS via a cooperating agent** | Optional, deal-by-deal | Contract date, concessions, photos, remarks | Not available at scale without membership; license limits on AI use [S5] |

### 2.2 MLS (optional input; the bot does not require it)

> [!note] v1.1
> The bot runs without MLS access (2.1). Keep this section for deals where a cooperating agent can share comp photos and contract dates, which is still the fastest way to raise a grade (3.7 rule 4).


- **What it is.** A broker cooperative database. Membership is generally limited to licensed brokers and their agents.
  - **South Central Wisconsin MLS (SCWMLS)** membership is a *broker* membership, open to Realtors who hold a Wisconsin broker license (or are affiliated with one) [S21].
  - SCWMLS says it serves more than 4,000 members from more than 700 firms [S22].
- **Statewide reach in WI (WIREX).** Several Wisconsin MLSs pool their data in WIREX, which SCWMLS members can search inside Paragon. The pool covers active, sold and expired listings back to 7/1/2005, from roughly 90% of MLS-listed property in Wisconsin. The participants are [S23]:
  - South Central
  - Metro MLS
  - Northeast
  - Northwest
  - Central
  - Western
  - Lake Superior

  **Reviewer note:** the WIREX flyer is dated 07/2024. Confirm which front-end platform SCWMLS uses today before hard-coding "Paragon."
- **Common MLS platforms.** Flexmls (FBS), Matrix (made by CoreLogic, which rebranded as **Cotality** in March 2025 [S24]), Paragon (Black Knight / ICE), and others. Search logic is similar across them. Field names differ.
- **How investors get access** [Practice]:
  1. Hold a license and join a brokerage that belongs to the MLS. This is the cleanest route, but it brings license-law duties and disclosure obligations when you buy as principal.
  2. Use a cooperating agent who sets up auto-searches or portal access and pulls sold comps and CMAs on request. This is the most common route for non-licensed investors.
  3. Use investor tools that license MLS feeds. Privy describes itself as running on direct MLS feeds plus public records [S25].
- **MLS fields that matter for comping:**
  - list price history and original list price
  - DOM/CDOM
  - contract (pending) date
  - closing date and sold price
  - seller concessions
  - financing type (cash, conventional, FHA, VA)
  - special-sale flags (REO/bank-owned, short sale, estate, auction)
  - private/agent remarks
  - photos and virtual tours
  - room-level data and basement finish
  - year built and updates
- **Limits.**
  - Off-market and FSBO sales are absent.
  - GLA is agent-entered and inconsistent, especially on whether finished basement area is counted.
  - "Updated" means nothing until you look at the photos.
  - Data license rules may restrict redistribution, and some restrict feeding the data to AI tools. Fannie Mae's 2026 appraiser guidance specifically flags MLS terms on sharing data with AI [S5].

> [!warning] Compliance flag for the bot
> Before anyone pipes MLS exports into the bot, Paul should confirm the license terms of whichever MLS or agent account supplies the data. The same check applies to every API vendor's terms on AI use, caching and redistribution. These are **Paul decisions** (see Section 15).

### 2.3 County and state public records (Wisconsin focus)

**Wisconsin is a full-disclosure state.**
- Every conveyance must be accompanied by an e-filed **Real Estate Transfer Return (RETR)** filed with the county Register of Deeds [S11].
- The grantor pays a transfer fee of **$0.30 per $100 of value** ($3 per $1,000) unless an exemption applies [S26].
- The 12 states usually listed as non-disclosure are AK, ID, KS, LA, MS, MO (most counties), MT, NM, ND, TX, UT and WY. Some sources argue LA and ND no longer belong on the list [S27].

**RETR data (Wisconsin DOR).**
- **What it holds.** Sale price, conveyance date, property type, parcel, and the grantor/grantee type.
- **Where to search it.**
  - In 2026 the RETR system moved from the old eRETR site into DOR's **My Tax Account (MTA)** portal, under "Search Wisconsin Property Data."
  - 2026 RETR data is available *only* through the MTA public search.
  - The public search omits grantor and grantee emails and phone numbers [S11][S28].
  - Historical monthly CSV downloads exist (posted mid-month). They "may not reflect all sales," and DOR advises confirming with the county [S11].
  - For data older than five years, contact the county Register of Deeds [S11].
- **What DOR says about it.** DOR states that RETR information may be used to determine market value, and that the best indicator is an arm's-length transaction [S11].
- **Comping use.** RETR is the best way to catch **off-market sales** (investor-to-investor, wholesale assignments that close as a double close, FSBO). It is also the best check on whether an MLS "sold price" matches the deed.

**County land records (all 72 counties).** Every county has a Register of Deeds and a land information office, and most publish a parcel portal with assessment, tax and GIS links. Assessment itself is done by each municipality, so characteristics live on municipal assessor sites in many different formats [S47]. Dane County is shown below as one example of what a county stack looks like.

**Example: Dane County.**
- **AccessDane** (accessdane.danecounty.gov) is the county parcel portal [S29]. It shows:
  - assessment
  - tax
  - zoning
  - parcel characteristics
  - links to GIS (DCiMap), open data, and foreclosure and property sales
- **The City of Madison** keeps its own assessor records and property lookup (cityofmadison.com/assessor/property) [S30].
- **Dane County Register of Deeds** handles recorded documents. Its online records search is credit-card based (Tapestry) [S29][S31].
- Parcel numbers use a three-digit municipal prefix, for example `028-0610-013-8660-8` [S31].

**What to pull from public records for each comp and the subject:**
1. Deed type (warranty vs. quit claim vs. personal representative / trustee / sheriff's deed). This is a condition-of-sale clue.
2. Grantor and grantee *type* (individual, LLC, bank, estate, government). An LLC-to-individual sale soon after an estate-to-LLC sale is the classic flip pattern.
3. Sale chain: prior sales within 3 years (USPAP SR 1-5 for the subject [S17]).
4. Assessor characteristics: GLA, year built, basement, garage, bath count, and lot size.
5. Permits (building inspection / municipal permit portals). These confirm renovations, additions and new systems, and expose unpermitted finished space.
6. GIS layers: floodplain (FEMA), wetlands, zoning, traffic counts, school district boundaries, aerial history.

### 2.4 Data APIs and MCP servers (checked Dec 5, 2026; re-verify)

These replace MLS access for most of what the bot needs. **PropertyRadar is the default** because Homestead already pays for it and its API is now included in every plan. The others are alternates to test or to fill gaps.

| Source | What the bot gets | Access | Notes for comping |
|---|---|---|---|
| **PropertyRadar** (already paid) | Property search and details, transaction history (full title chain), on- and off-market comps, owner data, parcel tools, webhooks | REST API included on Solo, Team and Business plans; official MCP server with lookup, search and full property details [S48] | Tags each comp as a market sale, short sale, REO or flip [S48b], which feeds the conditions-of-sale screen (3.1) directly. Data refreshed daily. Coverage is listed as all 50 states, by county [S48c]; **check the Wisconsin county chart for the "For Sale Listings" column** before relying on its listing comps outside the big metros. |
| **PropStream** (already paid) | Comps, lists, skip tracing in the web app | No public developer API found; integrations are push-style (e.g., to BatchDialer) [S32] | Use for human spot-checks only. **Reviewer item:** ask the PropStream rep whether an API or bulk export exists for your plan. Without one, the bot can't call it. |
| **ATTOM** | Property details, AVMs, comps, sales history, plus foreclosure data | API (enterprise pricing) and an official MCP server [S49] | Strong second source, and it doubles as the foreclosure-data vendor Homestead was already evaluating. Good for bulk statewide pulls to train the calibration engine (8.9). |
| **RentCast** | Property records with attributes, sale and rental listings (active and inactive), value and rent AVMs with the comps used, market statistics | REST API; community MCP servers exist [S50] | Cheapest way to get **listing records** (list dates, prices, status) and **rental comps** statewide. Its AVM comps are a candidate list, not a comp set. |
| **HouseCanary** | AVMs, rent estimates, market insights at MSA/ZIP/block level, forecasts, listings and comps | MCP server with 149 tools [S51] | Useful for block-level market data in thin areas; enterprise pricing. |
| **RPR** | Property, AVM, market reports | Via a Realtor partner [S35] | Manual cross-check only. |

**Portal scrapers and third-party MCPs** (Apify actors and similar that return Zillow, Redfin or Realtor.com sold listings and photos) exist and are cheap [S52]. **Terms-of-service flag:** they extract data from sites whose terms generally prohibit scraping. That's Paul's risk call (Section 15 Q9). If used, keep them to photo and listing-history evidence for comps already identified from RETR, and log the source on each comp.

> [!tip] Rule
> Treat every API's "comps" list as **candidates**. The bot verifies each one against RETR (price, date, parties, deed type) and against the best available condition evidence (3.7) before it enters the grid [Judgment].

### 2.5 Consumer portals: Zillow, Redfin, Realtor.com

- **Useful for:**
  - listing photo archives (pre-rehab vs. post-rehab)
  - price history
  - DOM
  - quick neighborhood scanning
- **Limits:**
  - Sold data comes from MLS feeds or public records and can be incomplete or delayed.
  - "Sold" prices sometimes show list price or a stale price.
  - Characteristics are user- or agent-edited.
  - Concessions are almost never shown [Practice].
- **Zestimate accuracy, per Zillow's own published figures:**
  - Nationwide median error, as shown on Zillow's live page on Dec 5, 2026: **1.83% for on-market homes and 7.01% for off-market homes**. Earlier 2026 readings were 1.74–1.77% and 7.20%, so the figure moves with each model update; re-check before quoting it [S10].
  - "Median error" means half of homes miss by more than that [S10].
  - The on-market estimate partly reflects the list price, which is why it looks accurate [S10b].
  - Redfin publishes similar figures, about 1.9% on-market and 7.5% off-market (read Oct 2026) [S10b].

### 2.6 Appraisal-world data concepts (Fannie Mae UAD/UCDP)

- **UAD (Uniform Appraisal Dataset)** standardizes appraisal fields: C1–C6 condition, Q1–Q6 quality, sale type codes such as REO and short sale, and date formats [S1][S2][S3].
- **UCDP** is the GSE portal where lenders submit appraisals. Appraisals and their comp grids are *not* public. Investors see them only when a buyer's or lender's appraisal is shared.
- **Collateral Underwriter (CU)** is Fannie's appraisal risk tool. It compares an appraisal's comps and adjustments against a large database. AMCs gained CU access in 2026 [S5]. Investors can't access CU, but its logic is a useful model: flag comps and adjustments that are out of line with the market.
- **Practical takeaway.** When a deal is under contract with a financed buyer, the buyer's appraisal is the most valuable comp document Homestead can get. Store its grid, with seller PII removed, as a training example [Judgment].

### 2.7 Visual and site data

- **Street view history and dated aerials** (Google, county orthophotos via DCiMap) show:
  - exterior condition over time
  - additions
  - garages and outbuildings
  - pools
  - fences
  - external obsolescence: power lines, commercial neighbors, traffic
- **Listing photos** are the main evidence of interior condition and rehab level. Archive them for every comp when the deal is analyzed. Portals remove photos after the sale [Practice].

### 2.8 Rental comps

- **Sources:**
  - MLS lease listings, where the MLS tracks them
  - Zillow/Apartments.com/Rentometer-type tools
  - property managers
  - the appraisal's rent schedule when one exists: legacy Fannie Form 1007 on UAD 2.6 reports, or the Rental Information section of the UAD 3.6 URAR [S36][S3]
- **Verify:** lease date, actual vs. asking rent, utilities included, unit size and condition.

### 2.9 Data lag cheat sheet [Practice]

| Source | Typical lag after the contract date |
|---|---|
| MLS pending | Days |
| MLS sold | Closing (often 30–60+ days after contract) + entry delay |
| Deed / RETR | Closing + recording + posting. DOR historical files post monthly [S11]. |
| Assessor characteristics | Updated at the next assessment cycle. Can be years stale. |
| Aggregators / portals | Inherit the upstream lag plus their own refresh cycle |
| HPIs (FHFA quarterly) | One quarter or more [S37] |

**Implication:** in a fast-moving market, the freshest evidence is pendings plus recent list-to-sale ratios. Closed sales describe the market of 1–3 months ago.

### 2.10 The statewide data pipeline (how the pieces join) [Judgment]

**Join keys.** Everything joins on the parcel. The V12 layer's `STATEID` (county FIPS + local parcel ID) is the master key; RETR records carry the parcel number; API records carry an address and an APN that the bot normalizes to the same key [S47]. Keep a crosswalk table: `state_id ↔ api_property_id ↔ retr_doc_numbers ↔ assessor_url`.

**Layers, from cheapest to most expensive:**
1. **Sales spine (monthly, statewide, free).** Load the DOR RETR history into Supabase. Flag likely arm's-length sales: warranty deed, no exemption code, price above a nominal floor, not multi-parcel, grantor/grantee not related or government. Flag flip pairs (same parcel, two sales within 12 months, LLC buyer on the first leg).
2. **Parcel layer (annual, statewide, free).** Load the V12 statewide parcels: location, property class, acres, land vs. improvement assessed value, estimated fair market value, school district [S47]. Join to the sales spine.
3. **Characteristics (on demand, paid).** For the sales the calibration engine needs (8.9), pull characteristics from PropertyRadar (or ATTOM/RentCast) by parcel. Cache them. Correct with municipal assessor data where the bot can reach it.
4. **Condition evidence (on demand, per comp).** Only for the 10–30 candidates of a live deal: listing records, archived photos, street-level imagery, permits (3.7).
5. **Market and time (quarterly).** FHFA index series by county/ZIP/metro, plus monthly medians computed from the sales spine by segment.

**Cost control.** Never pull paid characteristics for every sale in the state. Pull for the calibration samples and the live candidates, and cache everything with a date.

**Wisconsin-specific quirks.**
- ESTFMKVALUE in the parcel layer is the equalized estimate of market value for most residential parcels [S47]. It's a useful *location and tier* signal for the model, never a comp or a value.
- Assessed land vs. improvement split gives a rough **land-to-total ratio** by area, useful for teardown screening (R14) and for site-value extraction in the GLA rate (9.1).
- Sale dates in RETR are closing-side. Estimate contract dates per 8.8.

---

## 3. Verifying a sale

A sale that hasn't been verified is a rumor. Verification asks five questions.

### 3.1 Was it arm's-length?

An arm's-length sale is one where both parties are typically motivated and informed, neither is under undue pressure, and the property had reasonable market exposure. Wisconsin assessment guidance describes it the same way: buyer and seller are equally motivated and neither is under duress [S20]. DOR calls the arm's-length transfer the best indicator of market value [S11].

**Non-arm's-length flags (reject, or adjust only with strong support):**

| Flag | Where you see it | Typical effect |
|---|---|---|
| Related parties (family, business partners, same surname, LLC with the same agent) | Deed, RETR, assessor | Usually below market. Reject. |
| Divorce, estate or trust distribution, quit claim | Deed type, RETR exemption | Often not a market sale. Reject. |
| Foreclosure auction / sheriff's deed | Deed type | Not market value. Reject as a retail comp. Useful for distressed-tier analysis. |
| REO (bank-owned) resale | MLS flag, grantor = lender | Often discounted for condition, as-is terms and limited disclosure. Usable when it is the best data and you account for the differences [S2]. |
| Short sale | MLS flag | Lender approval delays and as-is terms. Usable with care [S2]. |
| Estate sale (personal representative deed) | Deed, MLS remarks | Often dated or deferred condition. Can be arm's-length if it was marketed. |
| Investor-to-investor / wholesale assignment | LLC parties, cash, little or no DOM, double close | As-is investor price, **not** retail. Valuable for "what investors pay." |
| Off-market / no exposure | Not on MLS, short ownership | Unknown motivation. Verify or give low weight. |
| Relocation or employer sales | MLS remarks | Possible discount or concessions. |
| Partial interest / tenancy-in-common share | Deed language, fractional price | Not a 100% fee simple sale. Reject for whole-property value (Section 12.5). |
| Assemblage, or a neighbor buying | Grantee owns an adjoining parcel | Possible premium. Reject. |
| Multi-parcel sale | RETR lists several parcels | The price is not for the subject-type unit. Reject or allocate. |

### 3.2 What was actually conveyed?

- Fee simple vs. leased fee (for example, a tenant in place).
- Life estate or partial interest.
- Personal property included (furniture, equipment), or non-realty items. Fannie lists the "inclusion of non-realty items" as a concession [S1].

### 3.3 Financing and concessions

- Seller concessions (closing cost credits, rate buydowns, repair credits) must be adjusted when they lifted the price.
  - The adjustment should equal the market's reaction, not automatically the dollar amount, though dollar-for-dollar is acceptable if the market reacts in full.
  - **Positive adjustments for concessions are not acceptable** [S1].
- Where to find concessions:
  - the MLS concessions field
  - agent remarks
  - calls to the listing or selling agent
- Note the financing type (cash, conventional, FHA, VA). FHA and VA buyers often ask for concessions, and their appraisals bring condition requirements (Section 11.7).

### 3.4 Dates

- Get the **contract date** (MLS pending date). Public records show only closing.
- **Prior sale of the comp.** A comp bought as a distressed house and resold within 12 months is usually a flip. Its resale price is an ARV data point, and its purchase price is an as-is data point. That pair is gold (Section 8.2).

### 3.5 Physical facts at the time of sale

The comp must be described **as it was when it sold**, not as it is today.
- Use the listing photos from that sale.
- Check permits pulled *after* the sale. They signal that the buyer renovated, so the sold condition was worse than it looks now.
- Reconcile GLA across MLS, assessor and any sketch. Watch for finished basement area counted as GLA.

### 3.6 Verification sources, ranked [Judgment]

1. A party to the transaction (listing or selling agent, buyer, seller), via a short phone call or email.
2. MLS record plus photos.
3. Deed plus RETR.
4. Assessor card.
5. Aggregator or portal.

Log the source and date of verification for every comp.

### 3.7 Condition evidence without MLS photos [Judgment]

Condition is the largest adjustment in investor work (9.8), and MLS photos are normally the main evidence of it. Without MLS, the bot builds condition evidence from several weaker signals and says how confident it is.

| Signal | What it suggests | Strength |
|---|---|---|
| Listing record with photos from the time of sale (API listing data, portal archive) | Direct rating against UAD definitions | Strong |
| API sale-type tag: **flip** on the resale leg | Renovated; likely C2–C3 | Moderate |
| Flip pair in RETR: first leg LLC/investor at a low price, second leg retail within 12 months | First leg C4–C6; second leg C2–C3 | Moderate |
| Permits pulled between the two legs (roof, HVAC, electrical, kitchen) | Confirms renovation scope | Moderate |
| Deed type: sheriff's, personal representative, trustee; REO or estate tag | Often C4–C6, deferred maintenance | Weak to moderate |
| Sale price far below the area's typical price for its size and age | Possible C5–C6 or non-market | Weak (could be a condition of sale) |
| Street-level and aerial imagery around the sale date | Exterior condition, roof, additions | Weak for interiors |
| Assessor condition or grade code, where the municipality records one | Supporting evidence | Weak (often stale) |

**Rules:**
1. Record `condition_evidence` on every comp as `photos`, `inferred_strong` (two or more moderate signals agree), `inferred_weak`, or `none`.
2. **ARV comps need `photos` or `inferred_strong`.** An ARV built mostly on weaker evidence caps the grade at C.
3. As-is comps can use `inferred_weak` with a C-rating range (for example C4–C5); run both ends and report the spread.
4. When a live deal has a cooperating agent, ask for the MLS photos of the top 3–5 comps. That single step usually lifts the grade a full letter.

---

## 4. The comping workflow, end to end

The steps below are written as a checklist an agent can follow. Each step has an output.

| # | Step | Output |
|---|---|---|
| 1 | **Define the problem**: purpose (offer, ARV for lender, as-is, rental), effective date, value premise (as-is vs. ARV with a defined scope), interest valued (fee simple vs. partial) | Assignment card |
| 2 | **Subject analysis**: characteristics, condition, quality, HBU, legal (zoning, permits), external factors, sales/listing history 3 yrs | Subject profile (Section 5) |
| 3 | **Market area definition** and market conditions analysis (6.6): boundaries, competing areas, price tier, supply/demand, trend | Market memo + trend rate |
| 4 | **Candidate search**: wide net per Section 6 rules | 10–30 candidates |
| 5 | **Verify + screen**: arm's-length, condition at sale, GLA check | Verified pool + reject log |
| 6 | **Rank and pick** 3–6 best, ensuring bracketing; keep 2–3 listings/pendings as support | Comp set |
| 7 | **Derive adjustment rates** from local data (Section 8) | Rate table with support |
| 8 | **Adjust in sequence** (Section 7) | Adjusted grid |
| 9 | **Test**: range tightening, sensitivity, outlier check | QC notes |
| 10 | **Reconcile**: weighting, point value, range, confidence grade | Value opinion |
| 11 | **Investor overlay**: ARV/as-is/MAO, rehab tier match, exit check | Deal numbers |
| 12 | **Document** for audit and review | Comp report (no seller PII) |

---

## 5. Subject analysis and highest and best use

### 5.1 Subject profile fields (minimum)

- **Identity.** Parcel ID, municipality, school district, zoning, lot size and shape, frontage, flood zone.
- **Improvements.**
  - style/design (ranch, 1.5-story, 2-story, split-level, bi-level/raised ranch, Cape Cod, bungalow, Victorian, contemporary, etc.)
  - stories
  - year built and effective age
  - above-grade GLA (ANSI Z765 [S9])
  - room count, bedrooms, full and half baths
  - basement: total area, finished area, walkout/exposure, egress, ceiling height
  - garage (attached/detached/built-in, stall count)
  - carport and outbuildings
  - heating/cooling
  - fireplace(s), porches/decks/patios, pool
  - energy features
  - ADU
- **Quality (Q1–Q6) and condition (C1–C6)** using the UAD definitions [S7][S8]. Under UAD 3.6, rate the interior and the exterior, then reconcile. **If any component meets the C6 definition, the dwelling is C6** [S8].
- **Functional utility.**
  - layout problems (bedroom only reachable through another bedroom, a bath only reachable through a bedroom, no main-floor bath in a 2-story)
  - very low basement ceilings
  - poor kitchen location
  - over-improvement for the area
- **External factors.**
  - busy street
  - rail line
  - commercial adjacency
  - power lines
  - water view or frontage
  - park or golf adjacency
  - flood zone
- **History.** Sales, listings and expired listings in the last 3 years (USPAP SR 1-5 [S17]). Open permits. Code violations.

### 5.2 Measuring GLA correctly

- Fannie Mae requires **ANSI Z765-2021** for appraisals with interior/exterior inspections and hybrids effective on or after April 1, 2022 [S9][S9b].
- **Above-grade area is finished, heated space entirely above grade, measured to the exterior wall.** Any level partly below grade is reported as below-grade, even if finished, and even for a walkout [S9b].
- Investor practice should mirror this: GLA = above-grade finished only. Basement goes on its own lines [Judgment, consistent with S12].
- Conflicting sources (MLS vs. assessor vs. a tape measure) are a top-3 cause of bad ARVs. Measure or sketch the subject when possible. For comps, use the assessor sketch over the MLS where they disagree, unless permits show an addition [Practice].

### 5.3 Highest and best use (HBU)

- **The four tests:** legally permissible, physically possible, financially feasible, maximally productive.
- **Fannie's UAD 3.6 policy (Selling Guide Supplement, Sept 2, 2026)** has the appraiser:
  - report each test for the property **as improved** (not "as if vacant")
  - answer whether the present use is the HBU [S5]
- **When the present use isn't the HBU, the comps change.** Examples:
  - a teardown on a valuable lot
  - a house on land zoned for denser use

  Comps should share the same HBU, and comps that don't must be identified [S5].
- **Investor translation:**
  - Before comping houses, ask whether the lot is worth more than the house.
  - In desirable close-in neighborhoods (Milwaukee's east side and suburbs, Madison's isthmus, lake and resort areas up north), a small, poor-condition house can trade at **land value** (teardown or rebuild). In that case, comp against lot and teardown sales, not against rehab sales. The parcel layer's land-to-total assessed ratio is a quick first screen (2.10) [Judgment].

---

## 6. Market area, neighborhood and comp selection

### 6.1 Market area

Fannie defines market area as "the geographic region, for a subject property, from which most demand comes and in which most of the competition is located." Comps should be competitive and appeal to the same buyers. Same-neighborhood sales are the best indicator because they share the same location influences [S2].

**How to draw boundaries** [Practice]:
- **Hard boundaries.** Arterial roads and highways, rail lines, rivers and lakes, large parks, commercial corridors, and changes in zoning or land use.
- **Soft boundaries.** School attendance zones, subdivision lines, era of construction, price tier, and lot pattern.
- **Test.** Would a buyer looking at the subject also tour this comp?

**Don't stretch the neighborhood to fit your comps.** Fannie says that when you use competing areas, you must not expand the neighborhood boundaries just to take in the comps you picked. Identify them as competing-area comps and address the differences [S2].

### 6.2 Selection criteria (screening defaults) [Judgment; starting points to tune locally]

Distances and windows **are not GSE rules**. Fannie has no fixed distance rule and allows distant comps in rural areas with an explanation [S2]. The defaults below are a search ladder. Widen one step at a time and record why.

| Criterion | Urban/suburban default | Widen to | Rural |
|---|---|---|---|
| Distance | Same subdivision → 0.5 mi → 1 mi | 2 mi (same market area) | 5–20+ mi, same type of rural setting |
| Sale recency (contract) | ≤ 6 mo | 12 mo (Fannie expects closed ≤ 12 mo; older OK with explanation [S2]) | 12–24 mo with time adj |
| GLA | ±15% | ±25% | ±30% |
| Style | Same | Similar appeal (e.g., ranch vs. raised ranch? — test locally) | Similar |
| Age/era | ±10 yrs (same construction era) | ±20 yrs | Similar |
| Quality | Same Q | ±1 Q | ±1 Q |
| Condition | Same C tier as value premise | ±1 C with adjustment | ±1 C |
| Beds | Same | ±1 | ±1 |
| Baths | ±0.5 | ±1 | ±1 |
| Basement | Same type (full/partial/slab; walkout) | Adjust | Adjust |
| Garage | ±1 stall | ±2 | ±2 |
| Lot | Typical for area | Within site-value band | Similar acreage band |
| School district | Same | Competing with adjustment | Same if possible |
| External | Same exposure (busy road ↔ busy road) | Adjust | Adjust |

**Physical barriers.** Don't casually cross a major arterial, a rail line, water or a school boundary. Prices often step at those lines. If you must cross, find a paired sale to measure the step (Section 8) [Practice].

Fannie lists the flood zone as an external factor to consider in comp selection [S2].

### 6.3 Ranking comps

Score each verified candidate. Here is a simple, transparent ranking an agent can apply [Judgment]:
1. **Same market area and HBU.** If not, deprioritize heavily.
2. **Same condition and quality tier** as the value premise. ARV comps must be renovated to the same level.
3. **Fewest adjustment categories.** Then smallest gross dollar adjustment.
4. **Recency.**
5. **Proximity.**
6. **Verification quality.**

A nine-month-old sale with one time adjustment can beat a one-month-old sale that needs many adjustments. Fannie gives exactly this example [S2].

### 6.4 Bracketing

**Bracketing** means the comp set contains at least one comp superior and one inferior to the subject on each significant feature (GLA, condition, bath count, garage, lot, date), and ideally on overall unadjusted price as well [Practice].
- **Why it matters.** It keeps the value from depending entirely on the accuracy of one adjustment rate. If the rate is wrong, the errors partly cancel.
- **Fannie's related hard rule.** The indicated value must fall within the range of adjusted sale prices [S1].
- **Agent rule.** If the subject is the largest, newest or best house in the set, expect over-improvement risk. Look for superior comps before concluding [Judgment].

### 6.5 Number of comps

- Fannie requires a minimum of 3 closed comps [S2].
- Pro practice is 3–6 closed comps, plus 1–3 actives or pendings as support. The listings show the competition the subject will face at resale, which matters for ARV [Practice].
- New subdivisions and condo projects have special rules (comps both inside and outside the project) [S2].

### 6.6 Market conditions analysis (do this before selecting comps)

The legacy 1004MC addendum is retired under UAD 3.6, but the analysis it forced is still the backbone of a credible value, and it now lives in the URAR's market section [S3][S45]. For each assignment, compute these for the **subject's segment** (same market area, property type and price tier), over the last 12 months in quarterly or 3-month rolling buckets [Practice]:

| Metric | How to compute | What it tells the bot |
|---|---|---|
| Closed sales count | Count by bucket | Liquidity; whether comps will be thin |
| Median sale price and median $/sf | By bucket, rolling 3-mo | Direction and speed of the trend (feeds 8.7) |
| Active listings | Count at end of each bucket | Supply |
| **Months of inventory** | Active listings ÷ average monthly closed sales | Under about 4 months: seller's market; about 4–6: balanced; over 6: buyer's market [Practice; thresholds vary by market] |
| **Absorption rate** | Closed sales per month ÷ active listings | The inverse view of months of inventory |
| **Sale-to-list ratio** | Sold price ÷ final list price (and ÷ original list) | Negotiating room; a falling ratio leads price declines |
| Median DOM / CDOM | By bucket | Exit time for the flip; holding-cost input to MAO |
| Share of distressed sales | REO + short sale + estate ÷ all sales | Whether distressed sales *are* the market (12.4) |
| Price reductions | Share of actives with a cut | Early warning of softening |

**How the bot uses it:**
1. It sets the **time-adjustment** direction and supports the rate (8.7).
2. It sets the **holding period** in the MAO (11.4): use the segment's median DOM plus the contract-to-close period, not a default.
3. It feeds **confidence**: a fast-moving or thin market caps the grade at B.
4. It tells you whether **pendings** deserve extra weight (12.6).

Statewide sources: compute every metric directly from the RETR sales spine (2.10) for closed sales; use API listing records (PropertyRadar, RentCast) for active listings, list prices and DOM; use the Wisconsin REALTORS Association's monthly reports and FHFA indexes as cross-checks [S53][S37].

---

## 7. Elements of comparison and adjustment sequence

### 7.1 The elements (in standard order)

**Transactional elements**, adjusted first [S6]:
1. **Real property rights conveyed.** Fee simple vs. leased fee, life estate, partial interest.
2. **Financing terms.** Cash equivalency: below-market financing, buydowns.
3. **Conditions of sale.** Motivation and arm's-length status: REO, short sale, related party, duress.
4. **Expenditures immediately after purchase.** Repairs the buyer had to make and that were priced into the deal (for example, a failed roof the market required replacing). These are *added* to the comp's price. Optional remodels are not [S6].
5. **Market conditions (time).**

**Property elements** [S6]:
6. **Location.** Neighborhood, school, view, traffic, externalities.
7. **Physical characteristics.** Site, design/style, quality, age/condition, GLA, rooms, baths, basement, garage, amenities, functional utility, energy.
8. **Economic characteristics.** Mostly for income property. Rent level and lease terms for 2–4 units.
9. **Use / zoning (HBU consistency).**
10. **Non-realty components.** Furniture, equipment, business value.

In the Fannie/UAD residential grid, concessions and financing appear first, then date of sale/time, then location, site, view, design/style, quality, age, condition, room count, GLA, basement, functional utility, heating/cooling, energy, garage, porches/patios, and other amenities [S1].

### 7.2 Why the order matters

Transactional adjustments put each sale on a **cash-equivalent, arm's-length, same-date basis** *before* you adjust for property differences. If you adjust for a nicer kitchen before correcting a non-market price, you are polishing a non-market price [S6].

### 7.3 Sequential vs. additive (lump-sum) adjustment

- **Sequential (cumulative).** The transactional adjustments are applied one after another, and each percentage applies to the price already adjusted by the step before. Example: a −3% concessions adjustment, then +2% time applied to the concession-adjusted price.
- **Additive.** Property-element adjustments (location, physical) are usually computed as dollar amounts and summed against the *time-adjusted* price.

Standard practice: transactional elements sequentially, then property elements additively [Practice, S6]. For small residential adjustments, the difference between methods is usually minor. For big percentage adjustments, sequence matters.

> [!example] Mini-example [ILLUSTRATIVE]
> A comp sold for $300,000 with a $6,000 concession the market fully priced. Time adjustment is +2%.
> - Sequential: ($300,000 − $6,000) × 1.02 = **$299,880**
> - Naive additive: $300,000 − $6,000 + (2% × $300,000 = $6,000) = **$300,000**
> - Sequential is more correct, because time applies to the cash-equivalent price.

### 7.4 Dollar vs. percentage adjustments

- **Dollars.** For discrete physical features (garage stall, bath, fireplace, finished basement sf).
- **Percentages.** For market-wide influences that scale with price: time, location, and sometimes condition in a homogeneous tier.
- **Rule.** Express the adjustment the way the market reacts to it [Practice].

### 7.5 Direction rule (never get this wrong)

**Always adjust the comp toward the subject.**
- If the comp is *better* than the subject on a feature, adjust the comp **down** (−).
- If the comp is *worse*, adjust it **up** (+).
- Mnemonic: **CBS — Comp Better, Subtract** [Practice].

---

## 8. Deriving adjustments from the market

Fannie requires adjustments that reflect the market's reaction. It names statistical analysis, modeling, paired sales and other commonly accepted methods, and says that "a statement only recognizing that an adjustment has been made is not acceptable" [S1]. USPAP requires credible support but doesn't prescribe a method [S18].

### 8.1 Methods overview

| Method | How it works | Strengths | Weaknesses | Best for |
|---|---|---|---|---|
| **Paired sales** | Two sales identical except for one feature; price difference (after other adjustments, incl. time) = value of the feature | Intuitive, defensible | True pairs rare; a pair differing in 2 things isolates neither [S13] | Garage, pool, location step, condition, view |
| **Partial pooling (shrinkage)** | Blending a thin market's estimate with its parent area's estimate in proportion to sample size (8.9) |
| **Grouped data** | Split all sales by feature (with/without, size bands); compare medians | Uses more data; robust to one odd sale | Groups may differ in other ways (pools also newer) [S13] | Basement finish, garage count, bath count |
| **Resale (repeat-sales) pairs** | Same property sold twice; price change ÷ time | Controls for property | Property may have changed (renovation) | Time adjustments; condition (pre/post flip) |
| **Regression** (simple/multiple) | Fit price vs. features across many sales | Many variables at once | Needs enough clean data; multicollinearity (beds vs. GLA) yields nonsense signs [S13][S12] | GLA, age, lot, time trend |
| **Depreciated cost** | Replacement cost of feature − depreciation, tested vs. market | Works when sales are thin | Cost ≠ value; must check market acceptance [S13] | Garages, decks, new roof, outbuildings |
| **Sensitivity analysis** | Try candidate rates; pick the rate that minimizes spread of adjusted prices | Uses the comp set itself | Circular with small sets; can overfit [S13] | Any line; QC check |
| **Market interviews** | Ask agents, builders, appraisers | Context | Weak primary support [S13] | Sanity check |
| **HPI / trend analysis** | Index change between dates | Standardized | Index geography/segment may not match subject | Time |

**Pro practice:** use two or more methods and reconcile them. When methods disagree, there's usually a hidden correlated variable [S12][S13].

### 8.2 Paired sales, done right [Practice]

1. Hold everything constant except one feature: same subdivision, similar date (or time-adjusted), same style, GLA within a few percent, same condition.
2. Time-adjust both sales to a common date first.
3. Adjust any minor residual differences using already-supported rates.
4. The remaining difference is the indication for the feature.
5. Collect **several pairs** and report the range. One pair isn't proof. Several pairs pointing to a tight band is support [S13].

**The flip pair (investor-specific).**
- Purchase price (distressed, as-is) → resale price (renovated) on the same house within about 12 months, adjusted for time.
- The difference = renovation premium + time + investor margin. It is **not** the cost of repairs.
- Across many flips in a submarket, this measures what the market pays for moving a house from, say, C5 to C3.
- ATTOM's flip methodology (same property, two arm's-length sales within 12 months) is the formal version of this idea [S34].

### 8.3 Grouped data [Practice]

- Example: take all ranch sales in the market area over 12 months, split them by garage count (1 / 2 / 3), and compare median prices.
- Check that the groups are similar in GLA, age and condition. If 3-car homes are also 400 sf larger, the "garage" gap is mostly a size gap [S13].

### 8.4 Regression basics for an agent

- **Data set.** Same market area and property type, sensible time window, verified arm's-length sales only.
- **Model.** Price ~ GLA + basement finished sf + baths + garage stalls + age/condition + lot + time (month index) + location dummies.
- **Rules** [S13]:
  - Have enough sales for the number of variables. Twelve sales with five variables won't tell you much.
  - Look at the residuals.
  - Sanity-check signs and magnitudes. A *negative* bedroom coefficient usually reflects GLA and bedrooms fighting (collinearity), not a market fact.
  - Keep the data, output and reasoning in the workfile.
- **Log-price models** (ln price) give percentage effects. They often fit better across price tiers [Practice].

### 8.5 Sensitivity analysis (the "tightening test")

- Apply candidate rates (for example, GLA at $30, $50, $70/sf [ILLUSTRATIVE]) and watch the **range and standard deviation** of the adjusted prices.
- A correct rate brings the indications closer together. If the spread widens, the likely causes are, in order:
  1. an average rate used instead of a marginal one
  2. two different markets in the set
  3. double counting [S12]

### 8.6 What not to do

- Don't use a national "rule of thumb" ($X per bath, $Y per sf) without testing it locally. Fannie's own example is a $20/sf rule-of-thumb when the market shows $100/sf [S1].
- Don't use **sale price ÷ GLA** as the GLA adjustment (Section 9.1) [S12].
- Don't adjust for differences the market doesn't price, or for owner sentiment [S6].
- Don't double count. Example: a rich GLA rate *plus* bedroom *plus* bath adjustments when all three measure the same "bigger house" [S12].

### 8.7 Time (market conditions) adjustments

- **The requirement.** Analyze the change from each comp's **contract date** to the effective date. Support it with evidence (HPIs, statistical analysis, modeling, paired sales). Summarize the data sources and techniques. The time adjustment *or the lack of one* must be supported [S1].
  - Fannie stresses that a 12-month trend can differ from the trend over a specific comp's contract-to-effective window [S1].
  - Lender reminders tied to Fannie's March 1, 2025 update describe failing to make market-derived time adjustments when the data shows them as **unacceptable appraisal practice** [S14].
- **How to measure** [Practice]:
  1. **Repeat sales** in the market area, for houses not renovated between sales.
  2. **Monthly median $/sf or median price** for the segment over 12–24 months. Smooth it with rolling 3-month medians. Fit a trend line or a piecewise trend.
  3. **HPI.**
     - FHFA publishes quarterly indexes for metros and the non-metro part of each state, and annual indexes for counties and ZIP codes, all with a lag [S37]. Wisconsin has a dozen-plus metros; most rural counties fall under non-metro or county series.
     - Local MLS stats (SCWMLS/RASCW reports).
     - Use the most local index that matches the segment.
  4. **Paired sales over time.** The same model resold in the same subdivision.
  5. **List-to-sale ratio and DOM trends** as direction confirmation.
- **Apply.** Rate per month × months from contract to effective date, sequential to the cash-equivalent price.
- **Default when the trend is flat or unclear:** no time adjustment, *with the analysis that shows it's flat* [Judgment].

### 8.8 Time-adjustment math [Practice]

- **Months.** Count from the comp's contract date to the effective date. Use fractional months (days ÷ 30.44). If only the closing date is known, mark the date "Unk" (1.3) and estimate the contract date as closing minus the segment's median contract-to-close period (often 30–45 days). Flag the comp as `date_estimated` and apply ×0.9 to its reliability weight [Judgment].
- **Linear vs. compound.** At small monthly rates over a 12-month window the two are almost the same: 0.25%/mo gives 3.0% linear vs. 3.04% compounded. Use linear, and state it. Switch to compounding (or to the index ratio directly) when the window is long or the rate is large.
- **Index ratio method.** With an HPI or a monthly median series: time factor = index at the effective date ÷ index at the contract month. This handles changes in direction automatically.
- **Piecewise trends.** If the market rose then flattened (or fell), don't apply one 12-month average rate. Apply the rate of each segment to the months the comp spans. Fannie stresses that the 12-month trend can differ from the trend inside a particular comp's window [S1].
- **Seasonality.** Raw monthly medians in Wisconsin swing with the spring market. Use 3-month rolling or year-over-year comparisons before reading a trend, or the bot will "find" a spring rally every year [Practice].
- **Rounding.** Compute exactly in code; round the dollar adjustment to $100 for display only.

### 8.9 The statewide calibration engine (no fixed rate table) [Judgment]

The bot does not carry one rate table. It **derives rates for each run from the subject's own market**, and in thin markets it **borrows strength from wider areas in a controlled way**. This is what lets one bot comp a Milwaukee bungalow, a Fox Valley ranch and a Price County farmhouse without pretending any one market's numbers apply to the others.

**1. Segment the state.** Every sale and every subject gets a segment key:
- **Geography, four nested levels:** state → region → county → local market area (a municipality, a school district, or a cluster of census tracts the bot draws from sales density).
- **Area type:** urban, suburban, small town, rural (from population density and lot size).
- **Property type:** SFR, 2–4 unit, condo, manufactured.
- **Price tier:** within-county terciles of time-adjusted price.

Suggested regions [Judgment; tune with data]: Southeast (Milwaukee metro and Racine/Kenosha), South Central, Southwest/Driftless, Fox Valley/Northeast, Central, West Central (Eau Claire/La Crosse), Northwest, Northwoods.

**2. Pull the calibration sample.** Arm's-length sales from the sales spine (2.10) in the subject's local market area and segment, 12–24 months, with characteristics from the API cache. Widen geography one level at a time until n reaches a target (start at 30–50 sales).

**3. Fit a price model at every level.** A log-price regression: ln(price) ~ ln(GLA) + finished basement sf + full baths + half baths + garage stalls + age band + condition proxy + lot size band + month + location effects. Log form gives **percentage effects**, which carry across price levels far better than dollars (a garage stall is not worth the same dollars in Superior as in Waukesha).

**4. Shrink thin markets toward their parents (hierarchical / partial pooling).** Each coefficient is estimated at local, county, region and state levels. The local estimate is blended with its parent's in proportion to how much data the local market has:
> rate_used = w × rate_local + (1 − w) × rate_parent, where w = n_local ÷ (n_local + k)

`k` is a stiffness constant (start around 20–30 sales) that the engine can tune by back-testing. A local market with 200 sales mostly speaks for itself; one with 8 sales leans on the county. A Bayesian hierarchical model does the same thing more rigorously and is the target for v2.

**5. Convert to dollars at the subject's price level.** Multiply each percentage effect by the subject's market price level (the time-adjusted median for its segment) to get the dollar adjustment for the grid.

**6. Cross-check each rate with a second method** (8.1): paired sales or grouped data where there's enough local data, depreciated cost for feature lines, and flip-pair spreads for condition steps (step 7).

**7. Condition steps from flip pairs, by region.** From the sales spine, compute the time-adjusted spread between the investor purchase and the retail resale for flip pairs in each region and tier. Store it as a percentage. Shrink county estimates toward the regional ones as above.

**8. Time from the most local index.** Use the index ratio method (8.8) with the most local FHFA series available (ZIP or county annual, metro or non-metro quarterly) [S37], cross-checked against monthly medians from the sales spine for the segment. Where they disagree by more than about 2% over the comp's window, use the sales-spine series if its n is adequate and note the gap.

**9. Guardrails (reject and fall back if any fail).**
- GLA rate must come out below the segment's average $/sf, and below the extraction ceiling (14.9).
- Signs must make sense: a negative bedroom or bath effect means collinearity, not a market fact. Drop the variable or constrain it.
- Rates must be stable: if a rate moves more than about 30% between consecutive quarterly refreshes with no market reason, flag it for review.
- If the model fails, use the parent level's rate, then the fallbacks in 14.9.

**10. Cache and refresh.** Each rate is stored as a row with its segment key, level used, n, standard error, method and date (14.5). Reuse within the quarter; recompute when stale or when new sales would change n meaningfully.

**11. Confidence follows data depth.** The grade can be no better than the *weakest pooling level* used for any material adjustment line:

| Level supplying the rate | Best possible grade |
|---|---|
| Local market area, n ≥ 30 | A |
| County | B |
| Region | C |
| State or fallback | C, and D if two or more material lines |

**12. Back-test before trusting it.** Hold out recent arm's-length sales, value them with the engine as if they were subjects, and track median error and the share within ±5% and ±10%, by region and tier. Publish those numbers in the knowledge base. A region whose back-test error is poor gets its best grade capped until it improves.

---

## 9. Adjustment reference by feature

> [!warning] No national dollar figures here, on purpose
> This section gives **how to derive** each adjustment, how it behaves, and the traps. It deliberately doesn't give universal dollar amounts. Rates vary by market, price tier and era, and quoting national averages would invent precision. Every rate in Section 13 is labeled [ILLUSTRATIVE]. A production bot derives rates per run with the statewide calibration engine (8.9) and stores them in the rate cache (14.5), never a single market's table [Judgment].

### 9.1 Gross living area (GLA)

- **Concept.** The adjustment is the **marginal contribution** of additional above-grade finished area, not the average sale price per sf. Average $/sf includes the land, kitchen, baths, mechanicals and roof. A bigger version of the same house doesn't get a second lot or furnace, so marginal value is **always lower** than average $/sf [S12].
- **Why full $/sf is wrong.**
  - It overstates adjustments.
  - The error is worst on the comps that differ most in size [S12].
  - Pricing a subject at "neighborhood median $/sf × subject GLA" is an amateur method. Smaller homes have higher $/sf and larger homes lower $/sf (diminishing marginal utility) [Practice].
- **Derive it with:**
  - paired sales by size
  - grouped size bands
  - multiple regression (coefficient on GLA, with other features controlled)
  - extraction of site value first, so the rate measures the house [S12]
- **Ratio rules of thumb.** Trainees are sometimes taught "about 50% of average $/sf" (cited as a training anecdote in [S38]). AppraiserBench declines to give a typical ratio and says to measure it locally [S12]. Treat any ratio only as a sanity check.
- **Threshold.** Many appraisers don't adjust for small GLA differences (for example, under about 50–100 sf) because the market doesn't price them precisely [Practice; local].
- **Same rate for smaller and larger comps.** Usually yes. When the size gap is so large that the homes appeal to different buyers, the fix is a better comp, not a different rate [S12].

### 9.2 Bedrooms

- Bedroom count interacts with GLA. A 3-bed and a 4-bed of the same GLA differ in *utility*, not size.
- If GLA is adjusted, the separate bedroom adjustment is often small or zero, *unless* the market penalizes a functional deficiency. Common ones:
  - a 2-bed in a 3-bed neighborhood, which shrinks the buyer pool
  - a bedroom without legal egress or a closet [Practice]
- **Basement "bedrooms".**
  - Not counted in above-grade bedroom count under GSE practice.
  - Need egress to be legal sleeping rooms under building codes.
  - Value them in the basement-finish line [Practice].

### 9.3 Bathrooms (full / half / three-quarter)

- Adjust per full bath and per half bath. In UAD notation, "2.1" means 2 full + 1 half [Practice].
- **Functional thresholds matter more than counts:**
  - a 1-bath house in a market where 3-bed homes typically have 1.5 or 2 baths may carry a functional penalty larger than "one bath's worth"
  - no full bath on the main level of a 2-story
  - a bath reachable only through a bedroom
- **Derive it with** paired sales or grouped data. Cross-check with the cost to add a bath (depreciated cost) as a ceiling [Practice].
- **Location in the house.** Below-grade baths are valued within or alongside basement finish in many markets. The UAD grid separates above-grade room counts from below-grade rooms [Practice].

### 9.4 Basement: below-grade area, finished vs. unfinished

- **Basement is not GLA** (ANSI Z765 [S9b]). Use separate lines for:
  1. basement total area / type (full, partial, crawl, slab)
  2. finished area
  3. walkout/exposure
  4. below-grade rooms (rec room, bedroom with egress, bath)
- **Rates.** The finished below-grade rate is a fraction of the above-grade rate in most markets [S12]. Walkout and English (lookout) basements usually earn more.
- **Wisconsin context.** Full basements are the norm across much of southern Wisconsin [Practice]. A slab or crawl home may face a market penalty, or an entirely different buyer pool.
- **Quality of finish.** "Finished" means permanent, heated, code-like finish. Painted block plus carpet is not equivalent.
- **Water evidence** (efflorescence, sump history, staining) is a condition/functional issue. Evaluate it before crediting finish.

### 9.5 Garage and parking

- Adjust per stall, and for attached vs. detached vs. tuck-under (built-in).
- In Wisconsin winters, garages are highly valued [Practice; verify with local pairs].
- Oversized or heated garages and workshops: test the market reaction before crediting cost.
- A carport is not a garage. A converted garage (now living space): the GLA gained may be worth less than the garage lost if the conversion is poor or unpermitted.

### 9.6 Lot / site size and site features

- **Diminishing marginal value.** Beyond a typical, adequate lot, extra area adds less per sf. A whole-lot average $/sf overstates the adjustment for extra area [S39].
- **Derive it with:** lot sales (land extraction), paired sales with different lot sizes, regression on site area within the tier.
- Many suburban markets show **little or no adjustment within the typical lot-size band** [Practice].
- **Site features:**
  - corner vs. interior lots
  - cul-de-sac
  - topography
  - usable vs. unusable area (wetland, steep slope)
  - privacy
  - waterfront feet (on lakes, frontage is a primary value driver)

### 9.7 Location, view and external influences

- **Location** covers neighborhood desirability, school attendance zone, access, and nuisance or positive externalities. Support location adjustments with paired data across the boundary. Don't use a percentage per mile [S6].
- **Negative externalities:**
  - backing to or fronting a busy road
  - rail
  - commercial or industrial use
  - high-voltage lines
  - airport noise
  - flood zone (insurance cost)
- **Positive externalities:**
  - water view or frontage
  - park or greenbelt
  - golf course
  - walkable amenity
- **Best practice:** pick comps with the *same* exposure, so no adjustment is needed. Where you must adjust, use paired sales of homes on and off the busy road within the same subdivision [Practice].

### 9.8 Age vs. effective age; condition

- **Actual age** is calendar age. **Effective age** is how old the house *acts* given its maintenance and updates. Buyers pay for condition and updates, so in many markets the **condition** adjustment carries most of the value and the age adjustment is small, *once condition is controlled* [Practice].
- **Avoid double counting.** If the age adjustment and the condition adjustment both capture "older, more worn," you're counting twice. Many appraisers in older housing stock make little or no age adjustment between homes of the same era and handle the difference through condition [Practice].
- **UAD condition ratings (C1–C6).** Summary of the GSE definitions [S7][S8]:

| Rating | Short definition (UAD 3.6) | Investor shorthand |
|---|---|---|
| **C1** | New, completed within 12 months, never occupied, no wear; foundation 100% original to new construction | New build |
| **C2** | Like new; recently built or **entirely remodeled within 36 months** ("to the studs," new major components); no deferred maintenance | Full gut / high-end flip |
| **C3** | Well maintained, minimal wear; or most but not all major components updated (roof, some mechanicals, flooring, remodeled kitchen/bath) | Typical "retail-ready" flip or well-kept updated home |
| **C4** | Adequately maintained; moderate wear; some updating; minor/cosmetic deferred maintenance | Dated but livable; most "original but clean" homes |
| **C5** | Significant wear from inadequate maintenance; sound enough for occupancy; components near end of life; major components still functional | Classic distressed buy: needs roof/HVAC/kitchen/bath/floors |
| **C6** | Severe damage/defects affecting soundness or structure; not suitable for occupancy; **any component meeting C6 makes the dwelling C6** [S8] | Uninhabitable: active roof leaks, structural failure, no working kitchen/bath |

- **Ratings are absolute, not relative.** A C4 is a C4 against the GSE definition, not "average for this neighborhood." A street full of dated homes does not make a dated home C3 [Practice; GSE position, also the subject of Fannie's April 2025 Appraiser Update item "Absolute vs. Relative Ratings"]. For the bot: rate each comp from its sale-date photos against the definitions in the table above, never against its neighbors.
- **Investor shorthand is a reading aid, not a rule.** Rate from the definition, then use the shorthand column to sanity-check.
- **Condition adjustments between tiers** are usually the largest dollar adjustments in investor work. Derive them from:
  1. flip pairs (as-is purchase vs. renovated resale, time-adjusted)
  2. same-subdivision C3 vs. C4 vs. C5 sales
  3. depreciated cost of the curable items, tested against the market

  Expect the C4→C3 step to be smaller than the C5→C4 step in many markets, because the buyer pool and financing change at C5/C6 [Judgment; verify locally].
- **Financing cliff.** Properties rated C5/C6 often can't get conventional or FHA financing without repairs. Freddie Mac requires identifying deficiencies consistent with C5/C6 [S16b]. That shrinks the buyer pool to cash or renovation-loan buyers, which is why as-is prices drop non-linearly (Section 11.3).

### 9.9 Quality of construction (Q1–Q6)

Summary of the UAD quality ratings [S7]:

| Rating | Short definition |
|---|---|
| **Q1** | Individually designed, one-of-a-kind, exceptional materials and workmanship; rare |
| **Q2** | High quality; customized or complex plans; premium materials, high energy efficiency, custom finishes |
| **Q3** | Above standard; semi-custom; standard plans with more complexity; or older home upgraded with premium materials |
| **Q4** | Standard plans, reproducible, widely available materials (mix of standard and economy); typical tract/builder-grade |
| **Q5** | Basic design meeting minimum standards; economy materials; few refinements |
| **Q6** | Lowest quality; may not meet code; often owner-built or very old/substandard |

- Prefer same-Q comps. Quality adjustments are hard to support because quality tends to move together with location, size and price tier.
- **Investor trap.** A renovation can raise *condition* to C2/C3 without raising *quality* above Q4. Builder-grade finishes in a Q4 shell don't earn Q3 prices.

### 9.10 Style / design

- **Styles:** ranch (1-story), 1.5-story (Cape Cod), 2-story (colonial), split-level (tri-level), bi-level/raised ranch, bungalow, Victorian, contemporary, farmhouse.
- **Market preferences differ by area and buyer age.** Ranches often command a premium from downsizers. Split-levels and bi-levels can trade at a discount in some markets [Practice; verify locally].
- **Rules.** Comp the same style first. If you must cross styles, derive a style adjustment with grouped data (median $/sf by style, controlling for GLA and age) or paired sales.
- **Story count interacts with GLA.** For the same footprint, a 2-story has about twice the GLA of a ranch on half the foundation and roof. Don't compare a ranch and a 2-story on GLA alone.

### 9.11 Functional obsolescence

- **Definition.** Loss in value from design or utility defects:
  - poor floor plan
  - bedroom pass-through
  - inadequate baths for the bedroom count
  - tiny kitchen
  - low basement ceilings
  - outdated systems
  - **over-improvement** (an addition or finish beyond what the neighborhood supports)
- **Curable vs. incurable.** If the cost to cure is less than the value it adds, it's curable. Rehab scopes should target curable obsolescence first [Practice].
- **Derive it with** paired sales, or the cost to cure (for curable items), tested against the market.

### 9.12 Amenities: pools, fireplaces, decks/porches, outbuildings

- **Pools.** In northern climates, in-ground pools often add little and can be negative for some buyers (maintenance, insurance) [Practice; verify with local grouped data].
- **Fireplaces.** Usually a modest positive; test locally. Non-functional fireplaces get no credit.
- **Decks, porches, patios, three-season rooms.** A three-season room is not GLA if it isn't heated with the main system and finished like the rest of the home (ANSI) [S9b]. Credit it as an amenity line.
- **Outbuildings, pole sheds, shops.** Their importance rises sharply in rural markets. Use depreciated cost tested against rural pairs.

### 9.13 Energy features and updates

- **Energy features:**
  - solar (owned vs. leased; leased panels can complicate sales)
  - high-efficiency HVAC
  - insulation and windows
  - Credit only when the market recognizes them [S6].
- **Kitchen and bath updates.** These are reflected mostly through the condition rating (C3 vs. C4 criteria explicitly reference remodeled kitchens and baths [S7]).
  - National "cost vs. value" studies are based on surveys of real estate professionals' *opinions* of resale value, not sale-pair analysis [S40]. Don't use them as adjustment support.
  - Do use them as a rough check on whether a remodel is likely to pay back.

### 9.14 Room count and other lines

- Total room count (above-grade, excluding baths) is usually redundant with GLA and bedrooms [Practice].
- Heating/cooling: no central air in a market where it is standard is a functional line (cost to cure).
- **Unit count / ADUs.** An illegal ADU requires at least two comps with the same illegal ADU use under Fannie's 2026 policy [S5].

---

## 10. Reconciliation, final value and confidence

### 10.1 Net and gross adjustments

- **Net adjustment** = the sum of signed adjustments. **Gross adjustment** = the sum of absolute adjustments. Both are expressed as a % of the comp's sale price.
- **History.** The legacy GSE guidelines were net ≤ 15% and gross ≤ 25%. Fannie and Freddie removed them around 2014 [S15]. Fannie now states it has *no* specific net/gross limits, that the number or size of adjustments must not be the sole test, and that adjustments must not be held to arbitrary limits [S1].
- **Under UAD 3.6,** the URAR reports net adjustments in dollars and the adjusted price, not percentages [S15].
- Some lenders and AMCs still use internal thresholds. Don't confuse those with GSE rules [S15].
- **Agent rule** [Judgment]:
  - Use gross % as a *reliability weight*, not a pass/fail test.
  - Gross > 25% means "explain, and seek a better comp."
  - Gross > 40% means "support only, low weight," unless the market is genuinely thin.

### 10.2 Weighting the comps

Reconciliation is **not averaging**. Fannie requires the appraiser to explain which sales got the most weight and why. The indicated value must fall within the range of adjusted sale prices [S1].

**Weighting factors, roughly in order of importance** [Judgment]:
1. Similarity *before* adjustment: fewest lines adjusted and smallest gross %.
2. Location: same subdivision or market area.
3. Recency: no or small time adjustment.
4. Quality of verification.
5. Condition and finish match to the value premise (critical for ARV).
6. Reliability of the specific adjustments applied. Weight goes down if the comp leans on a weakly supported line, such as location.

**A transparent weighting scheme an agent can use** [Judgment]:
1. Start each comp at a weight proportional to 1 ÷ (gross adjustment % + 2%).
2. Then apply ×0.5 for a significant unresolved issue (unverified concessions, uncertain condition).
3. Then apply ×1.25 for same-subdivision and same-model matches.
4. Normalize the weights.

Show the weights. A human reviewer can override them.

### 10.3 Point value, range and confidence

Report the value as:
- **Point value.** Rounded to a sensible increment, for example $1,000 or $2,500 [Practice].
- **Range.**
  - One version: the interquartile or full range of the adjusted prices of the heavily weighted comps.
  - Another: point ± the market's typical dispersion.
- **Confidence grade** [Judgment]:

| Grade | Criteria |
|---|---|
| **A** | ≥3 same-area, same-tier sales ≤6 mo; adjusted range ≤ ±3% of point; gross adj mostly <15%; rates locally supported |
| **B** | 3+ good sales but some ≤12 mo or one location/condition adjustment of size; adjusted range ≤ ±6% |
| **C** | Thin market, older sales, cross-boundary comps, or large condition adjustments; range ≤ ±10% |
| **D** | Unique property, rural, or ARV dependent on undefined scope; range > ±10% — **do not price an offer off a D without human review** |

**Data-depth cap (v1.1).** Whatever the criteria above say, the grade can be no better than the cap set by the pooling level of the rates used (8.9 step 11, R22) and by the condition evidence on the ARV comps (3.7, R23).

### 10.4 Cross-checks before you finalize

- **Listings and pendings.** The ARV should sit at or below where competing renovated listings are *actually going under contract*. If the ARV exceeds every active listing that has been sitting 30+ days, you are probably above market [Practice].
- **Cost approach** for newer homes. **GRM/income** for rentals (Section 11.6).
- **AVMs:** if the result differs from multiple AVMs by more than about 10%, write a one-line reason. Typical reasons: condition, a renovation the AVM can't see, data error. [Judgment, informed by S10.]
- **Prior sales of the subject.** Reconcile the gap (USPAP SR 1-5 [S17]).
- **Price-tier ceiling.** Check the highest arm's-length sale in the neighborhood within 12 months. Exceeding it needs explicit justification.

### 10.5 Review red flags (for reviewing anyone's comps, including the bot's)

1. Comps all from one side of a major boundary, while the subject sits on the other side.
2. Comps outside the market area with no location adjustment and no explanation [S2].
3. No time adjustment, and no market analysis, in a moving market [S1][S14].
4. A GLA adjustment equal to the average $/sf [S12].
5. Basement area counted as GLA on some comps but not others [S12].
6. Adjustments that widen the adjusted range.
7. The final value at the top of the range with no explanation, or outside the range [S1].
8. Only superior or only inferior comps (no bracketing).
9. A renovated-comp ARV for a property whose budget won't deliver that finish level.
10. REO, estate or investor sales used as retail comps with no condition analysis [S2].
11. Concessions ignored, or *positive* concession adjustments [S1].
12. Round-number adjustments everywhere ($5,000/$10,000) with no derivation.
13. The same adjustment rates used across different price tiers or towns.
14. Bedroom and bath adjustments stacked on a full-$/sf GLA adjustment (double count).
15. The comp's current condition used instead of its condition at sale.
16. Cherry-picking: higher-priced sales excluded without a stated reason. Every rejection must be logged.
17. Gross adjustments computed by netting lines (e.g., full and half bath netted to one figure). Gross must sum each line's absolute value.
18. A value range that extends past the highest or lowest adjusted comp with no stated reason.
19. (Bot-specific) A comp with no source ID, a rate with no rate-table row, or a number that appears in prose but not in the computed output.

---

## 11. Investor layer: ARV, as-is, MAO, rentals

### 11.1 ARV method (top-pro version)

1. **Define the scope first.** Use a written rehab scope with a target condition (usually C3; sometimes C2 for a full gut) and a target finish level. Examples:
   - LVP floors, shaker cabinets, quartz or laminate counters
   - fixture tier
   - roof/HVAC/windows replaced or not
2. **Comp only renovated sales at the same tier.** Use flips in the same market area whose listing photos show a comparable finish. Exclude:
   - homes that are "updated" at C2 designer level, if the scope is C3
   - original-condition C4 homes
3. **Include the scope's effect on lines other than condition.** If the rehab adds a bath, finishes the basement or adds GLA, the subject's *post-rehab* characteristics go in the grid.
4. **Check against the active competition.** Renovated listings now on the market are what the finished flip will compete against.
5. **Check the financed buyer's appraisal path.** Most retail buyers finance, so the ARV must survive an appraisal that uses closed sales (Section 1.4).
6. **Conservatism.** Use the reconciled point for underwriting and the low end of the range for the offer stress test [Judgment].

### 11.2 Rehab-level matching (finish tiers) [Judgment]

| Tier | UAD condition target | Typical scope | Comp with |
|---|---|---|---|
| Rental-grade | C4→C3- | Paint, flooring, minor fixtures, safety | Updated rentals, light flips |
| Retail flip | C3 | Kitchen + baths, flooring, paint, lighting, some mechanicals | Same-tier flips |
| Full gut / luxury | C2 | To studs, new systems, layout changes | Full renovations, new-ish homes |

**Rule:** never let the ARV rise above the tier the budget actually funds.

### 11.3 As-is value (comping distressed property)

As-is value is **what the property sells for today, as it stands.** For C5/C6 homes, the marginal buyer is usually a cash investor or a renovation-loan buyer.

**Methods, best used together** [Judgment]:
1. **Direct as-is comps.** Recent sales of similar C5/C6 homes in the market area:
   - REO and estate sales that were marketed
   - investor purchases visible as the first leg of flip pairs
   - adjust them as usual
2. **ARV minus a market-derived discount.** Measured by the flip-pair spread (as-is price ÷ resale price, time-adjusted) for similar houses.
3. **ARV minus costs and profit (residual)** (Section 11.4). This tells you *what an investor can pay*. It is not necessarily market value.

> [!important] As-is value ≠ ARV − repairs
> The as-is price of a distressed house is usually **lower** than ARV minus repair cost. The as-is buyer bears holding, financing, selling costs, risk and profit. Using "ARV − repairs" as the as-is value overstates it, unless retail buyers who can finance actively compete for that condition (some C4 homes) [Practice].

### 11.4 MAO (maximum allowable offer)

**The 70% rule (screening heuristic):**

> MAO = ARV × 0.70 − repair costs

The 30% spread is meant to cover selling costs, holding and financing costs, and profit [S41]. Many practitioners also subtract holding costs separately when financing costs are high [S41b].

**Limits of the 70% rule** [Judgment, with data context]:
- **It is price-insensitive.** On a low-ARV house, 30% may not cover fixed costs. On a high-ARV house, 30% may leave money on the table, or may be too thin if selling costs are high.
- **It ignores time.** Long rehabs, permit delays and slow markets erode the spread.
- **Market margins move.** ATTOM's Q2 2026 report shows a typical gross flipping ROI of 21.5% (purchase-to-resale, *before* rehab and other costs) and a typical gross profit of $60,526. Both have fallen for two years [S34].
  - Returns were strongest for acquisitions between $100k and $400k.
  - Homes bought for ≤$50k showed a typical loss [S34].
  - ATTOM notes that flipping veterans estimate rehab and other expenses at 20–33% of ARV [S34].
  - The trend is not one-way: Q1 2026 gross ROI had briefly risen to 25.4%, ending seven quarters of decline, before falling again in Q2 [S46]. The Q3 2026 report was not yet out on Dec 5, 2026; check for it before citing a current margin.
- **Use the 70% rule only as a screen.** Underwrite every deal with the **detailed MAO**:

> MAO = ARV − selling costs (commission + seller closing + concessions) − rehab − contingency − holding (taxes, insurance, utilities, interest, months) − buy-side closing − target profit (and for wholesale: − assignment fee)

**Wholesale vs. retail buyers.**
- A wholesaler's price must leave the *end investor* their full margin. So the wholesale MAO = the investor MAO − the assignment fee.
- **Comp for the buyer you'll sell to:**
  - Selling to an investor: their ARV comps and their MAO formula govern.
  - Selling retail (wholetail or flip): retail comps govern [Practice].

### 11.5 Exit-specific checks

- **FHA resale restriction.** FHA won't insure a purchase when the seller acquired the property 90 days or fewer before the resale contract. From days 91–180, a resale price ≥100% above the seller's acquisition price triggers a second appraisal [S42][S42b]. A quick flip that aims at FHA buyers must plan its timing.
- **Other resale seasoning.** VA and conventional loans have no FHA-style 90-day bar, but the buyer's appraiser must analyze the subject's prior sales (USPAP SR 1-5 [S17]), so a large quick markup needs documented renovation to survive review. Some lenders add their own seasoning overlays. Keep the purchase price, closing statement, scope, permits, invoices and before/after photos in a packet the listing agent can hand to the appraiser [Practice].
- **Appraisal gap risk.** If the ARV relies on actives rather than closed sales, the buyer's appraisal may come in low.

### 11.6 Rental and income comps

- **Market rent.** Comp with 3+ rentals (similar beds/baths, condition, location, utilities). Legacy Form 1007 and the UAD 3.6 URAR's Rental Information section use this structure [S36][S3].
- **GRM (gross rent multiplier)** = sale price ÷ gross rent.
  - Appraisals often express it monthly. An annual GRM of 10 = a monthly GRM of 120 [S43].
  - Derive it from sales of *rented* comparable homes: price ÷ the rent at the time of sale.
  - Apply it to the subject's market rent as an income cross-check.
- **For 2–4 units,** income often drives value more than for SFRs. Use both SCA and income.

### 11.7 Buyer-financing filter [Practice]

The likely end buyer's financing affects what condition sells and what the appraisal will require. FHA, VA and conventional loans all have property condition standards. C5/C6 properties face financing hurdles, which shrinks the buyer pool. Freddie requires that deficiencies consistent with C5/C6 be identified as such [S16b].

### 11.8 Translating a rehab scope into the grid [Judgment]

The ARV grid describes the subject **after** the work. Each scope item lands on a specific line, and each one is valued at its **contributory value** (what buyers pay for it), never its cost.

| Scope item | Grid line it changes | Trap |
|---|---|---|
| Kitchen, baths, flooring, paint, lighting | Condition (C rating) | Don't also add a separate "updated kitchen" line; that double-counts the condition step |
| Roof, HVAC, water heater, windows | Usually condition; sometimes nothing visible to buyers | Buyers often pay less than cost for systems they can't see. They do avoid a *missing* update (it shows up in inspections and appraisal repair conditions) |
| Add a bath | Bath count | Value the bath at the market rate, capped by depreciated cost; check the functional threshold (9.3) |
| Finish the basement | Basement-finish line, below-grade rooms | Never moves into GLA (5.2) |
| Add above-grade sf | GLA, plus possibly bed/bath | Permit required; unpermitted area may not be counted by the buyer's appraiser |
| Add a bedroom by splitting a room | Bed count; GLA unchanged | Only valuable where the market penalizes the lower count (9.2) |
| Garage or ADU | Garage line; unit count | ADUs change the comp universe and HBU (5.3, 9.14) |
| Finish level above the comps (quartz in a laminate market) | Nothing | **Over-improvement**: the market does not pay for it. Keep the scope at the tier the comps support (11.2) |

**Ceiling test.** After building the post-rehab grid, compare the ARV with the highest arm's-length sale in the neighborhood in the last 12 months (10.4, R11). A scope that pushes the subject past that ceiling is likely over-improved, whatever the cost sheet says.

**Cost vs. value report.** For each scope item, log `cost` and `contributory_value` separately. Items whose value is well below their cost are either required for financing or saleability (keep them), or optional (cut them).

### 11.9 Appraisal waivers and exit risk [Practice; verify current GSE terms]

- Not every financed resale gets a full appraisal. The GSEs offer appraisal alternatives for some loans: Fannie Mae's *value acceptance* (formerly appraisal waivers, often paired with a property data collection) and Freddie Mac's ACE program. Eligibility depends on loan purpose, LTV, occupancy and the GSEs' own models, and it changes over time.
- **Do not plan an exit around a waiver.** Underwrite every ARV as if a competent appraiser will review it (1.4 note). A waiver is upside, not the base case.
- Waivers do *not* protect against the buyer's own inspection, the buyer walking at a low appraisal on a non-waived loan, or FHA's resale rules (11.5).
- **Reviewer item:** confirm the current value acceptance LTV and occupancy limits, and whether recent-flip properties are excluded, before the bot cites them.

---

## 12. Special situations

### 12.1 Thin and rural markets

- Fannie allows older sales (with an explanation) and distant comps when they are the best indicators in rural areas [S2].
- **Techniques** [Practice]:
  - Widen time first (with time adjustments), then distance.
  - Match on *rural character* (acreage, outbuildings, road type, well/septic) over raw distance.
  - Use land sales to separate site value from improvements.
  - Lean on depreciated cost for outbuildings.
  - Report a wider range and a lower confidence grade.
- **Wisconsin rural specifics.** Well and septic (POWTS) condition, agricultural zoning, shoreland zoning, and town vs. village services.

### 12.2 Unique or atypical property

Earth homes, very large or very small homes, mixed use, illegal units: follow Fannie's unique-housing guidance [S5]. Use the best available comps with documented reasoning [S1]. Expect a "C" or "D" confidence grade.

### 12.3 New construction and new subdivisions

These need comps both inside and outside the project. Watch builder concessions and upgrades [S2].

### 12.4 REO, short sale and foreclosure-heavy areas

- These sales are usable when they are the best available. Address how prevalent they are and how they affect the market.
- Don't assume they are equal to the subject. Adjust for condition and stigma [S2].
- In neighborhoods with many REOs, distressed sales *are* part of the market and pull prices down [Practice].

### 12.5 Partial interests, heirs and estates (brief)

- **Sales of undivided fractional interests** (for example, one heir's 1/4 share) are not evidence of whole-property value. A fractional interest typically sells at a discount to its pro-rata share, because of lack of control, partition costs and illiquidity [Practice; Appraisal Institute literature].
  - **Comp the whole property first**, at full fee simple.
  - Then value the fractional interest separately. That analysis is outside the scope of this file.
- **Estate sales** (personal representative deeds) of whole properties *can* be arm's-length if they were marketed. They often show deferred maintenance and should be compared on condition.
- **Wisconsin disclosure.** Sellers generally must provide a Real Estate Condition Report under Wis. Stat. 709.01. Personal representatives, trustees, conservators and court-supervised fiduciaries who never occupied the property are exempt, and so are transfers exempt from the transfer fee [S44]. Expect less condition disclosure on estate and trust sales, and give more weight to inspection and photos.

### 12.6 Rapidly changing markets

- Shorten the time window.
- Weight pendings and list-to-sale trends more.
- Make explicit monthly time adjustments [S1].

### 12.7 Condos and townhomes

- Comp within the same project first.
- Adjust for HOA dues, special assessments and project amenities.
- Note project-level financing eligibility, which affects demand [Practice].

---

## 13. Worked example: a fully adjusted grid (ILLUSTRATIVE)

> [!danger] Every number in this section is ILLUSTRATIVE
> The property, the comps, the prices and the adjustment rates are invented to show the mechanics. They are **not** real Wisconsin market rates for any area, and they must not be reused as real adjustments. The example has no real addresses and no seller PII.

### 13.1 Assignment

- **Purpose.** ARV for a flip offer. The value premise is "subject to completion of the defined scope" (C3 retail-flip tier).
- **Effective date.** Dec 2026.
- **Subject as-is.** 1962 ranch, Q4, currently C5.
  - 1,250 sf above-grade GLA, 3 bedrooms, 1.1 baths (1 full + 1 half).
  - Full 1,250 sf basement with 500 sf finished. Basement finish is in fair shape and will be refreshed.
  - 2-car attached garage. Typical 0.22-acre lot, interior location.
- **Scope.** Kitchen, both baths, flooring, paint, lighting, roof and furnace. **Target C3.** No added GLA or bath.

### 13.2 Locally derived adjustment rates (ILLUSTRATIVE, with the method that *would* support each one)

| Line | Rate | How it would be supported |
|---|---|---|
| Time | +0.25%/month (contract → effective) | 24-mo repeat-sales of unrenovated homes in market area + rolling median $/sf; most local FHFA index as cross-check |
| Concessions | Market reaction = full $ (dollar-for-dollar) in this segment | Grouped comparison of sales with vs. without seller credits |
| Location (superior school zone across arterial) | −$10,000 | 3 paired sales across the boundary |
| Condition C4 → C3 | +$25,000 | 5 flip pairs + same-subdivision C3 vs. C4 grouped data |
| GLA | $60/sf (no adjustment if diff ≤ 25 sf) | Multiple regression on 60 sales; paired by size; site value extracted |
| Full bath | $8,000 | Grouped data + depreciated cost ceiling |
| Half bath | $4,000 | Grouped data |
| Basement finish | $20/sf | Grouped data (finished vs. unfinished, same GLA band) |
| Garage stall | $9,000 | 4 paired sales |

### 13.3 The comps (ILLUSTRATIVE)

| | Subject (post-rehab) | Comp 1 | Comp 2 | Comp 3 | Comp 4 |
|---|---|---|---|---|---|
| Proximity | — | 0.3 mi N | 0.6 mi SE | 0.9 mi W (across arterial) | 0.4 mi E |
| Sale price | — | $335,000 | $318,000 | $352,000 | $289,000 |
| Sale type | — | Arm's-length (flip resale) | Arm's-length | Arm's-length | REO, marketed 21 days |
| Concessions | — | $0 | $6,000 seller credit | $0 | $0 |
| Contract date | — | 2 mo ago | 5 mo ago | 1 mo ago | 3 mo ago |
| Location | Avg, interior | Same | Same | Superior school zone | Same |
| Style / Q | Ranch / Q4 | Ranch / Q4 | Ranch / Q4 | Ranch / Q4 | Ranch / Q4 |
| Year built | 1962 | 1960 | 1965 | 1968 | 1961 |
| Condition | **C3 (after rehab)** | C3 | C3 | C3 | C4 |
| GLA (sf) | 1,250 | 1,300 | 1,180 | 1,400 | 1,240 |
| Beds / Baths | 3 / 1.1 | 3 / 1.1 | 3 / 1.0 | 3 / 2.0 | 3 / 1.1 |
| Basement / finished | 1,250 / 500 | 1,300 / 400 | 1,180 / 0 | 1,400 / 600 | 1,240 / 0 |
| Garage | 2 att | 2 att | 2 att | 3 att | 1 det |

### 13.4 Adjustment grid (ILLUSTRATIVE)

Sequence: concessions first, then time on the cash-equivalent price (sequential). Property adjustments are then added (additive). Time adjustments are rounded to $100.

| Line | Comp 1 | Comp 2 | Comp 3 | Comp 4 |
|---|---|---|---|---|
| Sale price | 335,000 | 318,000 | 352,000 | 289,000 |
| Concessions | 0 | −6,000 | 0 | 0 |
| Cash-equivalent price | 335,000 | 312,000 | 352,000 | 289,000 |
| Conditions of sale (REO) | 0 | 0 | 0 | 0 *(see note a)* |
| Time (+0.25%/mo) | +1,700 (2 mo) | +3,900 (5 mo) | +900 (1 mo) | +2,200 (3 mo) |
| **Time-adjusted price** | **336,700** | **315,900** | **352,900** | **291,200** |
| Location | 0 | 0 | −10,000 | 0 |
| Condition | 0 | 0 | 0 | +25,000 |
| GLA @ $60 | −3,000 (−50 sf) | +4,200 (+70 sf) | −9,000 (−150 sf) | 0 (10 sf, below threshold) |
| Full baths | 0 | 0 | −8,000 (2 vs. 1) | 0 |
| Half baths | 0 | +4,000 (0 vs. 1) | +4,000 (0 vs. 1) | 0 |
| Basement finish @ $20 | +2,000 (−100 sf) | +10,000 (−500 sf) | −2,000 (+100 sf) | +10,000 (−500 sf) |
| Garage @ $9,000 | 0 | 0 | −9,000 | +9,000 |
| **Adjusted price** | **335,700** | **334,100** | **318,900** | **335,200** |
| Net adj ($ / %) | +700 / +0.2% | +16,100 / +5.1% | −33,100 / −9.4% | +46,200 / +16.0% |
| Gross adj ($ / %) | 6,700 / 2.0% | 28,100 / 8.8% | 42,900 / 12.2% | 46,200 / 16.0% |
| Lines adjusted | 3 | 5 | 7 | 4 |

> Comp 3 baths: the subject is 1.1 and the comp is 2.0. The comp has +1 full (−$8,000) and −1 half (+$4,000), a net of −$4,000. **Gross counts each line at its absolute value** ($8,000 + $4,000 = $12,000), never the netted $4,000. v0.9 netted them and understated Comp 3's gross as $34,900 / 9.9%. Netting lines inside a gross figure hides how much a comp is being reshaped [Judgment].
>
> Comp 4 garage: the comp's single stall is also *detached* while the subject's garage is attached. Only the stall count is adjusted here because (ILLUSTRATIVE) local pairs showed no separate attached/detached difference in this tier. In a real run, that line needs its own support or a stated reason for zero.

**Notes**
- **a. REO.** The REO sale was marketed on MLS for 21 days with normal exposure. Local grouped data (ILLUSTRATIVE) showed no REO discount beyond the condition difference, so the condition line handles it. If the data had shown an extra REO discount, it would go on the conditions-of-sale line *before* time.
- **b. Unadjusted vs. adjusted spread.** The unadjusted range was $289,000–$352,000, a $63,000 spread. The adjusted range is $318,900–$335,700, a $16,800 spread. Without Comp 3 it is $334,100–$335,700. **The adjustments tightened the set, which is the sign of reasonable rates.**
- **c. Comp 3 is the outlier.** It needs the most lines (7) and the second-largest gross adjustment, and its location adjustment rests on the thinnest support. Possible explanations a pro would investigate:
  - The location step is larger than $10k.
  - The third garage stall is worth less than $9k in this tier.
  - It is simply a lower-motivation sale.

  Action: give it the lowest weight, and flag the location rate for more paired-sales work.

### 13.5 Sensitivity check on the GLA rate (ILLUSTRATIVE)

| GLA rate | C1 | C2 | C3 | C4 | Range, all 4 | Range excl. C3 |
|---|---|---|---|---|---|---|
| $40/sf | 336,700 | 332,700 | 321,900 | 335,200 | 14,800 | 4,000 |
| $60/sf | 335,700 | 334,100 | 318,900 | 335,200 | 16,800 | 1,600 |
| $80/sf | 334,700 | 335,500 | 315,900 | 335,200 | 19,600 | 800 |

**Lesson.** With all four comps, a lower rate looks "best." Without the outlier, a higher rate tightens the set. On 3–4 comps, sensitivity analysis is **noisy and can mislead**. The rate should come from the larger data set (Section 8), and sensitivity is used as a check, not as the source [Judgment; see S13 on circularity].

### 13.6 Reconciliation (ILLUSTRATIVE)

| Comp | Adjusted | Weight | Reason |
|---|---|---|---|
| C1 | 335,700 | 40% | Fewest/smallest adjustments; recent flip at same tier; closest |
| C2 | 334,100 | 30% | Same area; moderate adjustments; concession verified with agent |
| C4 | 335,200 | 20% | Brackets condition and garage from below; relies on the condition rate |
| C3 | 318,900 | 10% | Most adjustments; weakest-supported location line |
| **Weighted** | **333,440** | | |

- **ARV point:** **$333,000** (rounded).
- **Range:** **$325,000–$336,000**. The top is set just above the highest adjusted comp ($335,700), and the bottom splits the gap toward the low-weighted Comp 3. *v0.9 stated $338,000 as the top, which sat above every adjusted comp and above the 12-DOM active; a range should not claim support that no comp gives* [Judgment].
- **Confidence:** **B**. There are three solid same-area sales, but one comp relies on a large condition adjustment and the outlier is unresolved.
- **Cross-checks** (ILLUSTRATIVE):
  - Two renovated actives are listed at $339,900 (12 DOM) and $344,900 (41 DOM). The stale $344,900 listing suggests a ceiling near $340k, which is consistent.
  - The AVM range is $290k–$315k. The difference is explained: the AVMs read the subject's current C5 condition.

### 13.7 Investor overlay (ILLUSTRATIVE)

**70% screen**
- $333,000 × 0.70 − $48,000 rehab = **$185,100**

**Detailed MAO**

| Item | Amount |
|---|---|
| ARV | 333,000 |
| − Selling costs (7% incl. commission, seller closing, typical concession) | −23,300 |
| − Rehab | −48,000 |
| − Contingency (10% of rehab) | −4,800 |
| − Holding (5 mo × $2,200: taxes, insurance, utilities, interest) | −11,000 |
| − Buy-side closing | −2,800 |
| − Target profit (15% of ARV) | −49,950 |
| **= MAO (flip)** | **≈ 193,150** |
| − Assignment fee if wholesaling (e.g., $10,000) | **≈ 183,150 wholesale MAO** |

**As-is cross-check**
- Three C5 sales in the market area, adjusted, indicate about $205,000–$215,000 as-is market value (ILLUSTRATIVE).
- The MAO sits below as-is market value, as it should. A buy at MAO leaves the spread that pays for risk and work.
- **If the MAO had come out *above* the as-is comps,** recheck the ARV and the rehab budget. A real deal rarely beats the investor market by that much.
- The 70% screen ($185k) and the detailed MAO ($193k) differ by about $8k. In this case the 70% rule is slightly *more* conservative.

---

## 14. Checklists, decision rules and red flags

### 14.1 Pre-comp intake checklist

- [ ] Purpose and value premise (as-is / ARV with written scope / rental)
- [ ] Effective date
- [ ] Interest valued (fee simple; partial interest → separate analysis)
- [ ] Subject facts verified: GLA (ANSI above-grade), basement, beds/baths, garage, year built, lot, zoning, flood zone, school district
- [ ] Condition (C) and quality (Q), interior and exterior; any C6 component?
- [ ] Subject's 3-year sale/listing history and current contract
- [ ] HBU: is the house the HBU, or is the lot worth more?

### 14.2 Comp search and verification checklist

- [ ] Market area boundaries written down (and why)
- [ ] Search ladder applied (distance → time → size), with each widening logged
- [ ] For each candidate: MLS record + photos at time of sale, deed/RETR, assessor card, permits
- [ ] Arm's-length screen (Section 3.1); concessions and contract date captured
- [ ] Condition at time of sale rated C1–C6
- [ ] Rejected candidates logged with reason
- [ ] ≥3 closed comps; bracketing on GLA, condition and price; 1–3 actives/pendings as support

### 14.3 Adjustment checklist

- [ ] Rate table is local, current (≤ 1 quarter old) and tier-specific, with a method note per line
- [ ] Transactional adjustments applied first, sequentially; time measured from the contract date
- [ ] Property adjustments made in comp → subject direction (CBS)
- [ ] No double counting (GLA vs. beds/baths; age vs. condition)
- [ ] Basement on its own lines
- [ ] Adjusted range tighter than unadjusted range
- [ ] Gross % per comp computed; high-gross comps explained

### 14.4 Decision rules for an agent (if → then) [Judgment]

| # | If… | Then… |
|---|---|---|
| R1 | Fewer than 3 verified closed comps in market area ≤12 mo | Widen per ladder; if still <3, grade ≤ C and require human review |
| R2 | Candidate is related-party, quit-claim, sheriff's deed, multi-parcel or fractional | Reject as comp (log it) |
| R3 | Candidate is REO/short sale/estate | Use only with condition-at-sale rating; check prevalence; adjust conditions of sale only with market support |
| R4 | Comp is across a major arterial/rail/water/school boundary | Require a supported location adjustment or reject |
| R5 | Comp GLA outside ±25% | Use only as support unless market is thin |
| R6 | Basement finished area appears in MLS GLA | Correct to above-grade GLA from assessor/sketch before adjusting |
| R7 | Trend over a comp's contract-to-effective window moves price ≥ ~1% (v1.0 default; see Section 15 Q8) | Apply time adjustments to all comps from contract date; below that, record "trend analyzed, no adjustment" with the numbers |
| R8 | Gross adjustment > 25% | Explain; seek better comp; reduce weight |
| R9 | Adjusted range > ±10% of median | Re-examine rates, comp set, and market area before reconciling |
| R10 | ARV comps' finish exceeds funded scope | Replace comps or raise scope/budget; never mix |
| R11 | ARV > highest neighborhood sale in 12 mo | Require written justification + human review |
| R12 | Valuation differs from AVMs by >10% | Write the reason (condition, data error, renovation) |
| R13 | Subject has C6 component | Treat as C6; comp as-is with C6/C5 sales, investor buyer pool |
| R14 | Lot value ≥ ~ as-is house value in area | Run teardown/land analysis alongside |
| R15 | Partial interest | Comp whole property; hand off fractional discount to a separate analysis |
| R16 | Confidence D | No automated offer; escalate to Paul |
| R17 | Any data source license restricts AI use | Do not ingest; flag |
| R18 | Comp has no source ID (MLS #, RETR doc #, or parcel + deed date) | Drop it; never estimate a comp |
| R19 | Value premise is ARV but no written scope exists | Grade D; stop and ask (A.1) |
| R20 | Any adjustment line uses a fallback rate (14.9) | Cap grade at B (one) or C (two or more); disclose |
| R21 | Subject interior not seen | Rate condition as a range; run both ends; cap grade at C |
| R22 | A material adjustment line's rate came from county / region / state level | Cap grade at B / C / C (D if two or more lines at state or fallback level); disclose (8.9 step 11) |
| R23 | An ARV comp's condition evidence is weaker than `inferred_strong` | Use as support only, or cap grade at C (3.7) |

### 14.5 Rate cache (statewide, replaces the fixed rate table)

There is no hand-maintained table. The calibration engine (8.9) writes one row per rate per segment, and the bot reads the row that matches the subject. Example layout (values are placeholders):

| segment_key | line | level_used | rate | unit | n_local | n_parent | std_err | methods | date_range | refreshed | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|
| WI/Fox Valley/Outagamie/Appleton-SD/suburban/SFR/T2 | gla | local | — | pct per ln(sf) | — | — | — | regression; pairs | — | — | |
| WI/Northwoods/Price/rural/SFR/T1 | condition_C5_C3 | region | — | pct | — | — | — | flip pairs | — | — | thin_local |
| WI/Southeast/Milwaukee/urban/2-4unit/T1 | time | county | — | pct per month | — | — | — | FHFA county; spine medians | — | — | |

Lines covered: time, GLA, basement total and finish (walkout separate), full bath, half bath, garage stall, condition steps (C5→C4, C4→C3, C3→C2), age band, lot band, style, location steps between named areas, and well/septic (POWTS) where rural data supports it.

### 14.6 Amateur vs. top-2% pro: the habits that separate them [Judgment]

| Amateur | Top pro |
|---|---|
| Median $/sf × subject sf | Adjusted grid; marginal GLA rate |
| Uses Zestimate or aggregator comps as-is | Verifies every comp with MLS photos + deed |
| Picks comps that support the desired number | Picks comps first, logs rejections, lets value fall out |
| Ignores time or uses closing date | Time-adjusts from contract date with evidence |
| Counts finished basement as GLA | ANSI above-grade GLA; basement on own lines |
| Comps C2 designer flips for a C3 budget rehab | Matches finish tier to funded scope |
| ARV − repairs = as-is | Uses as-is comps and flip-pair spreads |
| One method for adjustments | Two+ methods, reconciled; sensitivity test |
| Averages the comps | Weights by reliability, explains |
| Ignores concessions | Extracts concessions; never adjusts positive |
| Same rates everywhere | Tier- and town-specific rate table, refreshed |
| Crosses boundaries casually | Respects arterials, rails, school lines; measures steps |
| No range | Point + range + confidence grade |
| Forgets exit | Checks actives/pendings, FHA timing, buyer appraisal path |

### 14.7 Machine-readable records for the bot [Judgment]

Every step of Section 4 should produce a record in one of these shapes, stored as JSON (or as Supabase tables with the same fields). Field names are stable so later tools can audit runs. `null` means "unknown," never zero.

```json
{
  "assignment": {
    "run_id": "uuid",
    "parcel_id": "string",
    "purpose": "offer | arv_for_lender | as_is | rental | teardown_check",
    "value_premise": "as_is | arv",
    "rehab_scope_ref": "string | null",
    "target_condition": "C2 | C3 | null",
    "effective_date": "YYYY-MM-DD",
    "interest": "fee_simple | leased_fee | partial",
    "data_sources": [{"name": "string", "ai_use_permitted": "yes | no | unknown"}]
  },

  "subject": {
    "gla_above_grade_sf": 0, "gla_source": "measured | assessor | mls",
    "year_built": 0, "style": "ranch | 1.5_story | 2_story | split | bi_level | other",
    "beds": 0, "baths_full": 0, "baths_half": 0,
    "bsmt_total_sf": 0, "bsmt_finished_sf": 0, "bsmt_type": "full | partial | crawl | slab", "walkout": false,
    "garage_stalls": 0, "garage_type": "attached | detached | built_in | none",
    "lot_sf": 0, "quality_q": "Q1-Q6", "condition_c_as_is": "C1-C6", "condition_c_post_rehab": "C1-C6 | null",
    "external_factors": ["busy_road", "rail", "commercial", "flood_zone"],
    "hbu_present_use": true,
    "sales_history_3yr": [{"date": "YYYY-MM-DD", "price": 0, "type": "string"}]
  },

  "comp": {
    "comp_id": "string",
    "source_ids": {"mls": "string | null", "retr_doc": "string | null", "parcel": "string"},
    "sale_price": 0, "contract_date": "YYYY-MM-DD | null", "contract_date_estimated": false,
    "closing_date": "YYYY-MM-DD",
    "sale_type": "arms_length | reo | short_sale | estate | investor | related_party | other",
    "concessions_usd": 0, "concessions_verified": false,
    "condition_c_at_sale": "C1-C6", "condition_evidence": "photos | inferred_strong | inferred_weak | none",
    "api_sale_type_tag": "market | short_sale | reo | flip | null", "state_id": "string (V12 STATEID)",
    "distance_mi": 0.0, "same_market_area": true, "crosses_boundary": "string | null",
    "verification": [{"source": "agent | mls | retr | assessor | portal", "date": "YYYY-MM-DD"}],
    "status": "used | support_only | rejected", "reject_reason": "string | null"
  },

  "adjustment": {
    "comp_id": "string", "line": "concessions | time | location | condition | gla | bath_full | bath_half | bsmt_finish | garage | ...",
    "subject_value": "any", "comp_value": "any",
    "rate_ref": "rate_table row id", "amount_usd": 0,
    "basis": "computed | zero_below_threshold | zero_no_market_reaction"
  },

  "rate_table_row": {
    "id": "string", "segment_key": "WI/region/county/local/area_type/property_type/tier", "line": "string",
    "level_used": "local | county | region | state | fallback", "n_local": 0, "n_parent": 0, "std_err": 0,
    "rate": 0, "unit": "pct | pct_per_month | usd | usd_per_sf",
    "methods": ["pairs", "grouped", "regression", "cost", "hpi"], "n": 0,
    "date_range": "YYYY-MM to YYYY-MM", "last_updated": "YYYY-MM-DD",
    "is_fallback": false, "notes": "string"
  },

  "valuation_output": {
    "run_id": "uuid",
    "market_as_is": {"point": 0, "low": 0, "high": 0},
    "arv": {"point": 0, "low": 0, "high": 0},
    "investor_mao": {"flip": 0, "wholesale": 0, "seventy_pct_screen": 0},
    "confidence": "A | B | C | D",
    "weights": [{"comp_id": "string", "weight": 0.0, "reason": "string"}],
    "unadjusted_range": [0, 0], "adjusted_range": [0, 0],
    "cross_checks": {"actives_pendings": "string", "avm_gap_pct": 0, "neighborhood_ceiling": 0, "prior_subject_sales": "string"},
    "flags": ["R11", "R14"],
    "escalate_to_human": false,
    "assumptions": ["string"]
  }
}
```

### 14.8 Agent run procedure (prompt contract) [Judgment]

A bot running this file should work in this order and should not skip a gate:

1. **Intake gate.** Build the `assignment` record. If the value premise is ARV and there is no scope, stop and ask.
2. **Subject gate.** Build `subject`. If GLA sources disagree by more than 5%, use the order in 5.2 and log the conflict.
3. **Market gate.** Run 6.6. Output a trend rate with its support, or "flat, with analysis."
4. **Candidate pull.** 10–30 candidates using the 6.2 ladder. Every candidate gets a `comp` record, including the ones later rejected.
5. **Verification gate.** Apply 3.1–3.5 and the R-rules. Mark status. If fewer than 3 survive, widen per R1 or stop.
6. **Rate gate.** For every line the grid will use, pull a `rate_table_row` from the calibration engine (8.9) for the subject's segment. Record the level that supplied it. Apply R20/R22 grade caps.
7. **Compute.** Run the grid in code: transactional lines sequentially, then property lines additively (7.3). Output `adjustment` records.
8. **Test gate.** Tightening test (8.5), gross % per comp, R8/R9. If the adjusted range is wider than the unadjusted range, stop and investigate before reconciling.
9. **Reconcile.** Weights per 10.2, point, range, grade. The point must fall inside the adjusted range; the range must not extend past the highest or lowest adjusted comp without a written reason.
10. **Investor overlay.** As-is, ARV and MAO as separate numbers (11.3–11.4).
11. **Cross-checks** (10.4) and escalation check (A.4).
12. **Write** `valuation_output` plus a short human-readable memo: the value, the top three reasons, the top three risks.

### 14.9 Missing-data playbook [Judgment]

| Missing or uncertain | What the bot does |
|---|---|
| Contract date | Estimate from closing date (8.8), flag, weight ×0.9 |
| Concessions | Treat as unknown, not zero. Ask the agent if possible. Otherwise weight ×0.5 and note it |
| Condition at sale (no photos) | Do not use as an ARV comp. May use as support-only for as-is with a C-rating range |
| GLA conflict between sources | Use 5.2 order; if conflict >10% and unresolved, support-only |
| No local rate for a line | Use the calibration engine's parent-level rate (8.9 step 4); if every level fails, use the fallback below, mark `is_fallback`, cap grade per R20/R22 |
| No time trend data from the sales spine | Use the most local FHFA index ratio (ZIP → county → metro/non-metro) as the fallback; cap grade at B |
| Arm's-length status unclear | Support-only until verified |
| Subject interior not seen | Rate condition as a range (e.g., C4–C5), run both, report the spread, cap grade at C |

**Fallback rates when local data is too thin** (use only to keep a run moving, always disclosed):
- **GLA:** take the *extraction ceiling*, (segment median price − typical site value − an allowance for fixed components such as kitchen, baths and mechanicals) ÷ segment median GLA. The fallback rate must sit **below** that ceiling and below the segment's average $/sf. Then run a sensitivity check at the ceiling and at half of it, and report the value spread. Do not quote the "50% of average $/sf" shortcut as support (Section 15 Q1).
- **Feature lines (bath, garage stall, basement finish):** depreciated cost of the feature, discounted for market acceptance, capped by any paired-sale indication available.
- **Condition steps:** the median flip-pair spread for the segment (8.2), net of time. If fewer than 5 pairs exist, widen the area before widening the date.

---

## 15. Open questions and industry disagreements, for reviewers

> [!question] Reviewers: please challenge these specifically

1. **GLA rate derivation.** The trainee shortcut is "about 50% of average $/sf" [S38]. Others call any fixed ratio invented precision and require local measurement [S12]. *Question:* should the bot carry a fallback ratio band when the data is too thin for regression? If so, what band, and what evidence supports it?
   - **v1.0 default:** no fixed ratio. Use the extraction ceiling plus a sensitivity run (14.9), mark the rate as a fallback, and cap the grade (R20).
2. **Age vs. condition.** Many practitioners make no age adjustment within the same construction era and let condition carry it. Others use regression-derived age coefficients. *Question:* what is the default for Wisconsin's 1950s–1970s ranch stock?
   - **v1.0 default:** no age adjustment between comps within ±10 years of the subject in the same construction era; condition carries the difference. Beyond ±10 years, derive an age line from regression and check it isn't double-counting condition.
3. **Net/gross thresholds.** The GSEs have no limits [S1][S15]. The author proposed 25% and 40% soft gates (Section 10.1). *Question:* are those the right gates for an investor bot?
   - **v1.0 default:** keep 25% (explain and seek a better comp) and 40% (support only) as weighting gates, not pass/fail. Compute gross without netting lines (13.4 note).
4. **Weighting formula.** Section 10.2 offers an inverse-gross weighting heuristic. Many appraisers object to formulaic weighting. *Question:* keep the formula with human override, or use qualitative weighting only?
   - **v1.0 default:** keep the formula as a transparent starting point, require a one-line reason per weight, and let the human override. Formula weights make bot runs reproducible, which qualitative weighting alone does not.
5. **REO and short-sale discounts.** Should a separate conditions-of-sale adjustment for REO exist beyond condition? The literature and market evidence vary by era and market. The default here is "only with local support."
   - **v1.0 default:** unchanged. No REO line unless grouped data in the same segment shows a discount *after* condition is controlled.
6. **As-is value method.** The author ranks direct as-is comps above flip-pair discounts and the residual. Some investors use the residual (MAO logic) as "value." *Question:* should the bot report both *market as-is* and *investor price* as separate outputs? (Recommended: yes.)
   - **v1.0 default:** yes, adopted in A.5 and the `valuation_output` schema.
7. **70% rule.** Keep it as a screen only (the recommendation here), or tune it by price tier using ATTOM-style margin data [S34]?
   - **v1.0 default:** screen only. Every offer uses the detailed MAO. Revisit tier-tuning after Homestead has 20+ closed deals of its own to calibrate against.
8. **Time adjustment threshold.** Below what monthly trend should the bot skip time adjustments? Fannie requires support either way [S1]. R7 proposes about 0.25%/mo as a *placeholder*.
   - **v1.0 default:** always compute the trend (6.6, 8.7). Apply it when the trend over that comp's own contract-to-effective window moves price by about 1% or more (about $3,000 on a $300k house); below that, record "no adjustment, trend analyzed" with the numbers.
9. **MLS data and AI licensing.** Can SCWMLS data, or whatever data Homestead's agent supplies, legally be fed to the bot? Fannie flags MLS terms on AI use [S5]. **This needs Paul's decision and a check of the license terms.**
   - **v1.1 update:** the bot no longer depends on MLS. The live questions are now (a) each API vendor's terms on AI use, caching and redistribution (PropertyRadar, ATTOM, RentCast), and (b) whether to use portal-scraper sources for photo evidence, which conflict with those portals' terms (2.4). Both are Paul's risk calls.
10. **Platform facts.** Confirm SCWMLS's current front-end system: the WIREX flyer (07/2024) references Paragon [S23]. Confirm DOR's MTA search features and the RETR CSV schema for 2026 [S28].
11. **Wisconsin specifics.** Should POWTS/septic, well and shoreland rules get their own adjustment lines in rural counties statewide?
   - **v1.1 default:** yes, as candidate lines in the calibration model (well, POWTS, shoreland frontage). Keep a line only where the regional model finds a stable, correctly signed effect.
12. **Style premiums.** Ranch vs. 2-story vs. split-level premiums are asserted only as [Practice]. They need grouped data by region.
   - **v1.1 default:** style is a variable in the calibration model; premiums are reported by region from the data.
13. **Basement finish rates.** Should walkout basement finish be valued closer to the above-grade rate? This is market-dependent and needs local data.
   - **v1.0 default:** treat walkout finish as its own rate row, above standard basement finish and below GLA, until regional grouped data says otherwise.
14. **AVM role.** Should the bot ingest one or more AVMs as a weighted indicator, or use them only as a QC flag? The recommendation here is QC flag only.
   - **v1.0 default:** QC flag only (R12). Store the AVM values in the output for later accuracy tracking against Homestead's own outcomes.
15. **Teardown threshold.** R14's "lot value ≥ about the as-is house value" is a judgment call. It needs land sales by region to calibrate.
   - **v1.1 default:** screen with the parcel layer's land-to-total assessed ratio, then confirm with vacant-lot sales from the sales spine.

---

## 16. Glossary

| Term | Definition |
|---|---|
| **Absorption rate** | Closed sales per month ÷ active listings (6.6) |
| **Adjusted sale price** | Comp's price after all adjustments; the indication of subject value from that comp |
| **AMC** | Appraisal management company |
| **ANSI Z765-2021** | Measurement standard for single-family GLA required by Fannie Mae since 4/1/2022 [S9] |
| **ARV** | After-repair value: prospective value after a defined scope of work |
| **Arm's-length** | Typically motivated, informed parties, no duress, reasonable exposure [S11][S20] |
| **As-is value** | Market value in current condition |
| **AVM** | Automated valuation model (Zestimate, Redfin Estimate, RVM) |
| **Below-grade area** | Any level partly below grade, finished or not; not GLA [S9b] |
| **Bracketing** | Having comps both superior and inferior to the subject on key features |
| **C1–C6 / Q1–Q6** | UAD condition and quality ratings [S7] |
| **CBS** | "Comp Better, Subtract" direction mnemonic |
| **CDOM / DOM** | Cumulative days on market / days on market |
| **Concession** | Seller-paid items (closing costs, buydowns, non-realty items) that may inflate price [S1] |
| **Contract date** | Date price was agreed; basis for time adjustments [S1] |
| **Contributory value** | What a feature adds to market value (≠ cost) |
| **CU** | Fannie Mae Collateral Underwriter |
| **Effective age** | Age indicated by condition/updates, vs. actual age |
| **Effective date** | Date the value opinion applies to |
| **Elements of comparison** | Characteristics that explain price differences (rights, financing, conditions of sale, expenditures, market conditions, location, physical, economic, use, non-realty) [S6] |
| **eRETR / RETR** | Wisconsin (electronic) Real Estate Transfer Return; moved to DOR My Tax Account in 2026 [S28] |
| **External obsolescence** | Value loss from outside the property (traffic, nuisance, market) |
| **Fee simple** | Absolute ownership, unencumbered by other interests |
| **Flip pair** | Same property's distressed purchase and renovated resale within ~12 months |
| **Functional obsolescence** | Value loss from design/utility defects |
| **GLA** | Gross living area: finished, above-grade area [S9b] |
| **GRM** | Gross rent multiplier: price ÷ gross rent (annual or monthly) [S43] |
| **Gross / net adjustment** | Sum of absolute / signed adjustments |
| **Grouped data analysis** | Comparing medians of sale groups split by a feature [S13] |
| **HBU** | Highest and best use: legally permissible, physically possible, financially feasible, maximally productive [S5] |
| **HPI** | House price index (e.g., FHFA) [S37] |
| **Leased fee** | Owner's interest in a leased property |
| **List-to-sale (sale-to-list) ratio** | Sold price ÷ list price; a negotiating-room and trend indicator (6.6) |
| **Market area** | Region from which most demand comes and where most competition is [S2] |
| **MAO** | Maximum allowable offer |
| **Marginal value** | Value of one more unit (e.g., sf), as opposed to average value |
| **Months of inventory** | Active listings ÷ average monthly closed sales; supply/demand balance (6.6) |
| **MLS** | Multiple listing service |
| **Paired sales** | Two sales differing in one feature, used to isolate its value [S13] |
| **POWTS** | Private onsite wastewater treatment system (septic), Wisconsin term |
| **Reconciliation** | Weighing indications to reach a final value [S1] |
| **REO** | Real estate owned (bank-owned after foreclosure) |
| **RPR** | Realtors Property Resource (NAR member tool) [S35] |
| **Sales spine** | Homestead's statewide table of RETR sales with arm's-length and flip-pair flags (2.10) |
| **Segment key** | Geography (state → region → county → local) + area type + property type + price tier; indexes the rate cache (8.9, 14.5) |
| **SCA** | Sales comparison approach |
| **SCWMLS** | South Central Wisconsin MLS [S21] |
| **Sensitivity analysis** | Testing candidate rates by their effect on adjusted-price dispersion [S13] |
| **Sequential adjustment** | Each adjustment applied to the price resulting from the prior one |
| **Time adjustment** | Market-conditions adjustment from contract date to effective date [S1] |
| **V12 parcel layer** | Wisconsin's free statewide parcel map (2026 release): geometry, assessed values, class, school district; no building data [S47] |
| **UAD 3.6 / URAR** | Updated GSE appraisal dataset and one dynamic report replacing the legacy form numbers (1004, 1004MC, 1007, etc.); broad production 1/26/2026, mandatory 11/2/2026 [S3][S45] |
| **UCDP** | GSE Uniform Collateral Data Portal |
| **Value acceptance** | Fannie Mae's appraisal alternative (formerly appraisal waiver); not a base case for exits (11.9) |
| **USPAP** | Uniform Standards of Professional Appraisal Practice, 2024 edition [S17] |
| **WIREX** | Shared database of participating Wisconsin MLSs [S23] |

---

## 17. Sources

All links were accessed Dec 5, 2026 unless noted. (S19 is intentionally unused.) Secondary sources (vendor blogs and exam-prep sites) are used for explanation only. Where they summarize a primary rule, check the primary source.

**Primary / authoritative**
- **[S1]** Fannie Mae Selling Guide B4-1.3-09, *Adjustments to Comparable Sales* (06/04/2025). https://selling-guide.fanniemae.com/sel/b4-1.3-09/adjustments-comparable-sales
- **[S2]** Fannie Mae Selling Guide B4-1.3-08, *Comparable Sales* (06/04/2025). https://selling-guide.fanniemae.com/sel/b4-1.3-08/comparable-sales
- **[S3]** Freddie Mac, *UAD 3.6 FAQ* (UAD 3.6 mandatory for new submissions on/after 11/2/2026). https://sf.freddiemac.com/faqs/uad-and-forms-redesign
- **[S4]** Fannie Mae / Freddie Mac, UAD 3.6 policy exception timeline (Sept 30, 2026). https://singlefamily.fanniemae.com/media/48191/display
- **[S5]** Fannie Mae, *Appraiser Update* (HBU under UAD 3.6, comp selection, illegal ADU comps, AO-41, AI/MLS data considerations). https://singlefamily.fanniemae.com/originating-underwriting/appraisers/appraiser-update
- **[S7]** GSE UAD 3.6 Condition and Quality Rating Definitions, as reproduced in DataMaster's UAD 3.6 Reference Guide, Appendix 2. https://datamasterusa.com/uad36/f1/appendix-2-condition-and-quality-rating-definitions (summary: https://propertyappraiserpro.com/resources/uad-3-6-condition-quality-ratings)
- **[S8]** Appraisal Inbox, *UAD 3.6: Condition, Quality, and ADDD* (interior/exterior ratings; C6 rule citing Fannie Dec 2025 Appraiser Update). https://www.appraisalinbox.com/blog/uad-3-6-condition-quality-addd/
- **[S9]** FloorFigures, *Fannie Mae's ANSI Z765 requirement* (B4-1.3-05; effective 4/1/2022). https://www.floorfigures.com/guides/fannie-mae-ansi-requirement
- **[S9b]** FloorLens, *ANSI Z765 square footage: what counts as GLA*. https://floorlens.app/blog/ansi-z765-square-footage.html
- **[S10]** Zillow, *Zestimate* page and accuracy table (Dec 5, 2026: on-market 1.83%, off-market 7.01% median error; earlier 2026 readings 1.74–1.77% / 7.20%). https://www.zillow.com/zestimate ; http://zillow.com/howto/DataCoverageZestimateAccuracy.z
- **[S10b]** BluAxis Realty, *How accurate are online home value estimates?* (Zillow vs. Redfin published errors, Oct 2026). https://www.bluaxisrealty.com/blog/how-accurate-are-online-home-value-estimates/
- **[S11]** Wisconsin DOR, *Real Estate Transfer Data* (RETR required; arm's-length is best indicator; historical CSVs; >5 yrs contact county). https://www.revenue.wi.gov/pages/eretr/data-home.aspx
- **[S14]** PennyMac Delegated Announcement 25-07 (Jan 16, 2025), summarizing Fannie Mae time-adjustment requirements effective 3/1/2025. https://corr.pennymac.com/uploads/25-07-pcg-delegated-fannie-mae-appraisal-time-adjustment-requirements.pdf
- **[S16]** Freddie Mac Guide Section 5605.7, *Sales comparison approach* (eff. 11/02/2026). https://guide.freddiemac.com/app/guide/section/5605.7/11-02-2026
- **[S16b]** Freddie Mac Guide Section 5605.5 (C5/C6 deficiency identification). https://guide.freddiemac.com/app/guide/section/5605.5/01-26-2026
- **[S17]** The Appraisal Foundation, *USPAP* (2024 edition, effective 1/1/2024, no end date). https://appraisalfoundation.org/pages/uspap
- **[S20]** Wisconsin Towns Association, *Assessment 101* (Wis. Stat. 70.32; three-tier valuation; arm's-length). https://www.wisctowns.com/documents/Assessment-101.pdf
- **[S21]** SCWMLS, *Membership* (broker membership). https://scwmls.com/membership/
- **[S22]** SCWMLS, *SCWMLS Value* (4,000+ members, 700+ firms). https://scwmls.com/scwmls-value/
- **[S23]** SCWMLS, *WIREX flyer* (07/2024). https://scwmls.com/wirex/wirex_flyer
- **[S26]** Wis. Stat. 77.22 (transfer fee $0.30 per $100). https://docs.legis.wisconsin.gov/statutes/statutes/77/ii/22?view=section
- **[S28]** Wisconsin DOR, *RETR status update* (Feb 24, 2026: MTA public search; 2026 data only via MTA). https://www.revenue.wi.gov/Pages/SLF/Assessor-News/2026-02-24.aspx; and *RETR moving to MTA in 2026* https://www.revenue.wi.gov/Pages/SLF/COTVC-News/2025-09-03.aspx
- **[S29]** AccessDane resources (Dane County Land Information Council). https://accessdane.danecounty.gov/Home/Resources
- **[S30]** City of Madison Assessor, *Property Look-up*. https://www.cityofmadison.com/assessor/property/
- **[S31]** Dane County Register of Deeds, *Parcel Info* (PIN format, links). https://rod.danecounty.gov/parcel-info
- **[S34]** ATTOM, *Q2 2026 U.S. Home Flipping Report* (Oct 1, 2026). https://www.attomdata.com/news/market-trends/flipping/home-flipping-profits-continue-gradual-two-year-decline/
- **[S37]** FHFA, *House Price Index datasets*. https://www.fhfa.gov/house-price-index ; county, ZIP, metro and non-metro series; example metro series via FRED: https://alfred.stlouisfed.org/series?seid=ATNHPIUS31540Q (Madison MSA)
- **[S42b]** 24 CFR 203.37a (FHA time restrictions on resales). https://ecfr.io/Title-24/Section-203.37a
- **[S44]** Wis. Stat. ch. 709 (Real Estate Condition Report; 709.01 exemptions). https://docs.legis.wisconsin.gov/statutes/statutes/709.pdf
- **[S45]** McKissock, *UAD 3.6 implementation timeline and policy changes* (broad production Jan 26, 2026; addenda folded into the URAR) https://www.mckissock.com/blog/appraisal/the-future-is-now-fannie-mae-and-freddie-mac-announce-uad-3-6-implementation-timeline-and-policy-changes/ ; Freddie Mac UAD FAQ (dynamic URAR replaces legacy forms; Rental Information section) https://sf.freddiemac.com/faqs/uad-and-forms-redesign
- **[S46]** ATTOM, *Q1 2026 U.S. Home Flipping Report* (gross ROI 25.4%, first rise in seven quarters). https://www.attomdata.com/news/market-trends/flipping/q1-2026-home-flipping-report/
- **[S47]** Wisconsin State Cartographer's Office / DOA, *V12 Statewide Parcels Schema Documentation* (June 30, 2026; attributes include assessed land/improvement values, ESTFMKVALUE, property class, school district; no building characteristics or sale prices). https://sco.wisc.edu/parcels/data/assets/V12/V12_Wisconsin_Statewide_Parcels_Schema_Documentation.pdf ; downloads https://www.sco.wisc.edu/parcels/data
- **[S48]** PropertyRadar, *API and MCP* (API included on Solo, Team and Business plans; MCP tools for lookup, search, property details incl. comparables and transaction history; data refreshed daily). https://www.propertyradar.com/features-api-mcp-test ; developer docs https://developers.propertyradar.com/api
- **[S48b]** PropertyRadar Help, *Getting comparables* (comps tagged as market sale, short sale, REO or flip). https://help.propertyradar.com/en/articles/1041746-everyone-getting-comparables
- **[S48c]** PropertyRadar Help, *What states and counties does PropertyRadar cover?* (nationwide, county-level chart incl. For Sale Listings). https://help.propertyradar.com/articles/1023138-what-states-and-counties-does-propertyradar-cover
- **[S49]** ATTOM, *MCP Server* (property details, AVMs, comps, sales history). https://www.attomdata.com/solutions/mcp-server/
- **[S50]** RentCast, *API documentation* (140M+ property records, AVMs with comps, sale and rental listings, market statistics). https://developers.rentcast.io
- **[S51]** HouseCanary, *HouseCanary MCP: 149 property tools* (Apr 27, 2026). https://housecanary.com/blog/housecanary-mcp-server
- **[S52]** Example portal-scraper MCPs/actors on Apify (Redfin/Zillow sold comps). https://apify.com/nexgendata/real-estate-mcp-server ; https://apify.com/swerve/redfin-sold-comps
- **[S53]** Wisconsin REALTORS Association, *Wisconsin Market Data* (monthly statewide housing reports). https://www.wra.org/marketdata/

**Secondary / explanatory**
- **[S6]** OpenExamPrep, *Elements of Comparison* (appraiser study guide). https://open-exam-prep.com/study-guides/real-estate-appraiser/sales-comparison-fundamentals/elements-of-comparison
- **[S12]** AppraiserBench, *Deriving a GLA adjustment* (marginal vs. average; below-grade separate; range test). https://appraiserbench.com/guides/gla-adjustment/
- **[S13]** Carat, *Data-driven appraisal adjustments* (paired sales, grouped data, regression, sensitivity). https://carat.homes/blog/data-driven-adjustments-from-past-reports
- **[S15]** ValuedAudit, *Is there a 15%/25% limit on appraisal adjustments?* https://www.valuedaudit.com/blog/appraisal-adjustment-limits-15-25-rule.html ; AppraisersBlogs (Dec 2014 Selling Guide change) https://appraisersblogs.com/appraisal/update-to-fnma-selling-guide-major-change/ ; NAN/AskNAN summary (2014 removal; UAD 3.6 reports net $) via https://www.facebook.com/reel/1643437463834059/
- **[S18]** Blue Ridge Valuation Services, *What USPAP requires for adjustments*. https://blueridgevaluationservices.com/appraisal-adjustment-series/Blog%20Post%20Title%20One-3zaa9-zlxng-67tfc-erskh ; OpenExamPrep USPAP Standard 1 guide https://open-exam-prep.com/study-guides/uspap/ch3/standard-1-approaches-and-reconciliation
- **[S24]** National Mortgage News, *CoreLogic renamed Cotality* (Mar 24, 2025). https://www.nationalmortgagenews.com/news/corelogic-renamed-cotality-four-years-after-going-private
- **[S25]** Deal Run, *Privy pricing and plans (2026)*. https://dealrun.ai/blog/privy-review ; Privy https://www.privy.pro/
- **[S27]** Ava Data / Deal Run, *Non-disclosure states*. https://avadata.ai/learn/real-estate-non-disclosure-states/ ; https://dealrun.ai/blog/non-disclosure-states ; https://estaio.com/guides/non-disclosure-states
- **[S32]** BuyBoxCartel / HeselMedia, *PropStream pricing 2026*. https://www.buyboxcartel.com/compare/propstream-pricing ; https://www.heselmedia.com/blog/propstream-pricing
- **[S33]** DealMachine, *DealMachine vs. PropStream (2026)*. https://www.dealmachine.com/vs-propstream
- **[S35]** Chicago Association of REALTORS®, *Meet RPR* (Oct 2026); RealtyStack RPR review. https://chicagorealtor.com/meet-realtors-property-resource-rpr-one-of-your-most-powerful-member-benefits/ ; https://realtystackhq.com/tools/rpr
- **[S36]** R3 AMC, *Form 1007 Single-Family Comparable Rent Schedule*. https://r3amc.com/form-1007-single-family-comparable-rent-schedule/
- **[S38]** Working RE, R. H. Price, *A spreadsheet solution for estimating GLA adjustments* (trainee "50% of $/sf" anecdote). https://www.workingre.com/a-spreadsheet-solution-for-estimating-gla-adjustments/
- **[S39]** EstatePass, site-size diminishing marginal contribution explainer. https://www.estatepass.ai/appraiser/questions/adjusting-site-size-in-a-market-where-lots-run-800012000-sq-ft-using-a-296f04/
- **[S40]** Journal of Light Construction / Zonda, *2025 Cost vs. Value Report* (survey of real estate professionals' resale-value estimates). https://www.jlconline.com/cost-vs-value/2025-cost-vs-value-report-key-trends/
- **[S41]** Deal Run, *The 70% rule explained* (2026). https://dealrun.ai/blog/70-percent-rule-explained
- **[S41b]** Jaken Finance Group, *70% rule and MAO (2026)* (holding-cost variant). https://jakenfinancegroup.com/blog/70-percent-rule-maximum-allowable-offer-2026/
- **[S42]** YieldStack, *FHA 90-day flip rule*. https://yieldstack.ai/blog/can-your-buyer-use-an-fha-loan-if-you-resell-a-flip-within-90-days
- **[S43]** Galleon, *Gross rent multiplier* (annual vs. monthly GRM). https://www.galleon.io/blog/gross-rent-multiplier

**Recommended books and courses (not fetched; for human reviewers)**
- Appraisal Institute, *The Appraisal of Real Estate* (15th ed.): the standard text on the sales comparison approach, elements of comparison and adjustment techniques.
- Appraisal Institute, *Appraising Residential Properties*. Also the AI courses on quantitative analysis and residential market analysis.
- Fannie Mae, *Selling Guide* Chapter B4-1.3 (full) and the UAD 3.6 *URAR Reference Guide* (Appendix F-1).

---
*End of file. v1.0 (revised from draft v0.9) prepared for DD-20. It contains no seller PII. Illustrative numbers are confined to sections marked ILLUSTRATIVE.*
