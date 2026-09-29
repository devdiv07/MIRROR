# ADR 0002 — India disclosure and price sourcing

| | |
|---|---|
| **Status** | Proposed (awaiting owner review). Outcome: **India automation unresolved** |
| **Date** | 2026-09-30 |
| **Decides** | [ADR 0001 §4.3](0001-watchlist-event-foundation.md#43-india-source-investigation-time-bounded-decides-india-automation) (India source investigation) and open question Q1; records the state of Q2 and Q6 |
| **Gate** | FOCUS Step 5 cannot be marked done until this ADR exists, even if its answer is "unresolved" ([FOCUS.md](../FOCUS.md)) |

Evidence labels are the same as in ADR 0001: **[src]** primary source, **[run]** observed output, **[inf]** this ADR's inference, **[unv]** unverified.

## 1. Question

May MIRROR collect Indian exchange disclosures (announcements, results, corporate actions) automatically for the owner's personal, non-redistributed brief? If so, by which route and at what cost? Until that is answered, India cannot count toward any time-saving measurement, because its coverage depends on the owner's own entry (ADR 0001 §4.3, §9).

Having the data available does not settle whether MIRROR may use it. Only published terms that cover this use, or a written answer from the publisher, can settle permission.

## 2. Evidence as of 2026-09-30

| # | ADR 0001 §4.3 question | What is established | Status |
|---|---|---|---|
| 1 | Does NSE permit a personal, non-redistributing program to poll its RSS feeds and store item metadata and links? | NSE's website terms prohibit "any systematic or automated data collection activities (including scraping, data mining, data extraction and data harvesting)" **[src]** ([terms of use](https://www.nseindia.com/static/nse-terms-of-use), read 2026-09-23 for ADR 0001). The RSS page invites users to subscribe in a feed reader or "any online aggregator of your choice" **[src]** ([RSS feeds](https://www.nseindia.com/static/rss-feed), read 2026-09-23). Neither text addresses a custom program that polls the feeds and stores items. No written answer from NSE is recorded in this repository. A re-read of the terms page on 2026-09-30 timed out **[run]**, so the 2026-09-23 reading stands unconfirmed for this week. | **Unresolved** |
| 2 | Is an individual, non-redistributing subscriber eligible for NSE's end-of-day corporate-announcement product, and what may MIRROR store and display under it? | NSE lists the product: delivered by SFTP after 20:00 IST, advertised domestic fee ₹500,000 per year (page updated 11 June 2026) **[src]** ([corporate data subscription](https://www.nseindia.com/static/market-data/corporate-data-subscription)). NSE's Data Usage and Sharing Policy puts use under a signed "Relevant Agreement" chosen by order form, and defines Market Data to include corporate data **[src]** ([policy PDF](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/NSE_DataUsageandSharingPolicy.pdf) §6.1–6.2, definition (e)). Individual eligibility, the agreement's terms on storage and personal display, and whether results and corporate actions are included are not published **[unv]**. Delivery after 20:00 IST would fit a next-morning brief **[inf]**. | **Unresolved** |
| 3 | What do BSE's announcement feeds and terms offer? | Not read. On 2026-09-30 an automated fetch of BSE's disclaimer page and its market-data-products page returned **HTTP 403** **[run]**. MIRROR did not try to get around the block. A search-engine summary of the disclaimer says reproduction and redistribution are prohibited, and that BSE sells corporate-announcement data products **[unv]**: that is a summary, not the page itself. | **Unresolved**: the owner must read BSE's terms in a browser |
| 4 | Do broker or third-party APIs the owner already has carry exchange announcements under terms that permit this use? | This repository does not record which accounts the owner holds **[unv]**. | **Unresolved**: owner input needed |
| 5 | What does each option cost relative to the time manual entry takes? | The only priced route is NSE's ₹500,000/year product (row 2). The cost of manual entry has not been measured, because the prototype has not yet run on the owner's real watchlist (FOCUS Step 5, last item). | **Unresolved**: measured during the prototype and the Step 6 pilot |

## 3. Decision

1. **India automation stays unresolved.** MIRROR does not fetch NSE or BSE pages, poll RSS feeds, or download attachments or archives. Scraping remains excluded while the current website terms stand (ADR 0001 §4.3, "Allowed outcomes").
2. **India continues as a manual-entry prototype.** Events come from `data/manual_events.csv`. Coverage exists only where the owner records it with `python -m src.cli checked NSE <SYMBOL> --through <time>`. Otherwise the stock is *Not checked*, and a card with no evidence is labelled `no_evidence_coverage_incomplete` with the banner. This is already built (Milestones 2 and 4).
3. **India is excluded from time-saving measurement** in the Step 6 pilot. It is still used, and the time spent on manual entry is recorded as a cost (PRODUCT.md).
4. **The brief says so.** The Sources section of every brief says NSE is "manual entry only; India automation is unresolved (ADR 0002)". Every India card lists "NSE is covered only by manual entry" under missing information. Both are in the golden brief test (`tests/fixtures/briefs/golden.md`).
5. **India prices (ADR 0001 Q2) are unresolved too.** Prices come from owner-supplied files. A file's upstream source is shown when it is declared and "unknown" otherwise (ADR 0001 §5.1). Whether NSE's daily price archives may be downloaded by hand and parsed for personal use is **[unv]**. No price vendor is chosen here (FOCUS: "do not start").
6. **The India identifier (Q6) stays provisional:** MIRROR `security_key` plus NSE symbol history, with the ISIN as a validated attribute (ADR 0001 §6 amendment). No new evidence bears on it.

## 4. What would reopen this

Any one of these starts a new adapter milestone with its own ADR amendment and tests.

- **A written answer from NSE** allowing a personal program to poll the RSS feeds and store item metadata and links. The adapter would write `coverage_check` rows the same way the SEC adapter does. Coverage would then be measurable without the owner's entry, and India could join the time-saving measurement.
- **A signed NSE data agreement**, or a broker or vendor agreement, whose terms permit storing the data and showing it to the owner, at a cost the owner accepts against the measured manual-entry time.
- **BSE's published terms**, read by the owner, permitting such use.

A route whose terms forbid storage, or one that only reproduces the website, does not qualify.

## 5. Owner actions (not code)

These are the owner's to do. Nothing here has been sent.

1. **Ask NSE in writing** (its market-data or data-and-analytics contact) two questions: (a) may a personal, non-redistributing program poll the public RSS feeds (`Online_announcements.xml`, `Financial_Results.xml`, `Corporate_action.xml`) and store each item's title, link, description and publication time for the subscriber's own daily notes? (b) is an individual eligible for the end-of-day corporate-announcement subscription, and does its agreement permit storing the data and displaying it to that individual only? Keep the reply. Record it here with its date.
2. **Read BSE's disclaimer and data-product terms** in a browser and record what they say about automated access and personal use.
3. **List any broker or data APIs you already hold**, with a link to the terms that cover exchange announcements.
4. **Time manual entry** during the real-watchlist run and the pilot: minutes per day spent reviewing NSE and entering events and checks.

## 6. Consequences

- Step 5's sourcing gate is met with the outcome "unresolved". Step 5 still needs its real-watchlist run before it is done (FOCUS).
- The US pilot can start after Step 5, because SEC coverage is measured automatically. India runs beside it as a prototype and does not count toward time saved.
- The event model, coverage states and brief do not change if a permitted India route is found later. Only a new source adapter and its coverage rule are added.
