# FOCUS — the one file to follow

**Open this when you sit down. One active outcome, one active task. Everything else waits.**
_Last set: 2026-09-23. It replaces the June 21, 2026 focus ("get one real IC number"); that text is in git history at `e068c91`._

---

## THE ACTIVE OUTCOME

> The owner reads **one next-morning Markdown brief** for a **real 10–20 stock India/US watchlist**. It shows:
> - **filing claims**, each with a source link and a publication time;
> - **price numbers**, each with its import, file hash and calculation trace;
> - a **coverage state** for every stock and source: checked with events found, checked with no events, not checked, source failed, or coverage incomplete;
> - for any stock that crossed its move trigger, an **adjusted daily move** and an **evidence-labelled explanation**.

Why this outcome: [PRODUCT.md](PRODUCT.md). How it is built: [adr/0001-watchlist-event-foundation.md](adr/0001-watchlist-event-foundation.md).

This outcome proves that the pipeline works on real data. It does **not** prove time saved. That is measured afterwards, and only where coverage is measurable (Step 6).

The product **does not wait for an insider IC result**. The insider score is a separate research track (see below). Its output never appears in the brief.

---

## THE SLICE (in order; the first unchecked step is the active task)

Work directly on `main` in small commits. Check CI and the named ADR cases after each milestone (ADR §13).

### Step 0 — make CI green _(done 2026-09-23)_
- [x] Fix the 44 existing pyflakes findings without changing behaviour. Keep the scorer-registration imports (list them in `__all__`; pyflakes ignores `# noqa`). Do not remove or skip the lint step.
- **Done when:** CI on `main` is green **and** its pytest and pip-audit steps actually ran, with their results recorded here.
- **Result:** lint fixes in `589eaed`. The first `pip-audit --strict` run then failed on PYSEC-2026-3740 in `nltk` (via `textblob`; no fixed release). `0f95961` moved `textblob` to `requirements-legacy.txt` (ADR §13, Milestone 0). CI on `63cf01e` ([run 35858038008](https://github.com/devdiv07/MIRROR/actions/runs/35858038008)): pyflakes clean · pytest **31 passed** · pip-audit **"No known vulnerabilities found"**. The weekly *Security Scan* workflow, which GitHub had disabled for inactivity, was re-enabled on 2026-09-23; its manual run [35859075728](https://github.com/devdiv07/MIRROR/actions/runs/35859075728) on `adcd9f2` passed both jobs (pip-audit clean; gitleaks: no leaks).

### Step 1 — put the architecture baseline on `main` _(done 2026-09-23)_
- [x] Commit PRODUCT.md, this focus file, INDEX.md, the ADR and README directly to `main`; close the superseded draft PR.
- **Done when:** the docs are on `main`, the draft PR is closed, and CI is green.
- **Result:** docs in `63cf01e`; draft PR #1 closed as superseded; CI green on that commit.

### Step 2 — store: store, identity, calendar config _(done 2026-09-23)_
- [x] `src/store/schema.sql` + `db.py` (ADR §6, including `price_import` and `coverage_check`), `src/core/identity.py`, `src/core/calendar.py`, `config/watchlist.example.yaml`, `config/exchanges.yaml`, holiday files that cite their primary sources
- **Done when:** loading a 1 NSE + 1 US watchlist twice gives identical rows, symbol-change and calendar tests pass, and CI is green.
- **Result:** `f8cc7e6` (calendar), `5ba71d7` (store + identity), `d3898bc` (ADR §6 amendment; Q4 resolved, Q6 provisional). CI on `d3898bc` ([run 35860281919](https://github.com/devdiv07/MIRROR/actions/runs/35860281919)): pyflakes clean · pytest **77 passed** (31 existing + 46 new) · pip-audit clean. Deviation from the ADR draft: securities are keyed by a MIRROR `security_key` because one CIK can cover several share classes (ADR §6 amendment). Calendar coverage: NSE and Nasdaq 2026 only, NYSE 2026–2028. Before 2027, add NSE's and Nasdaq's 2027 lists from their publications.

### Step 3 — events: event foundation and coverage _(done 2026-09-23)_
- [x] SEC submissions adapter (keeps `acceptanceDateTime`; fixture-tested, no network), manual NSE events, the `checked` CLI command, the coverage states, and a plain-text `events` listing
- **Done when:** ADR cases **C1** (not checked) and **C2** (checked, no events) pass, along with C3–C7 (incl. checked-with-events and a shared-CIK/two-listing fixture), **V1** (event revision read at two times), **B1** (backfill only `ok` when every needed SEC file was fetched), **R1** (as-of guard), A6 (failure state), and the duplicate-ingest tests.
- **Result:** contracts fixed first in `7cf134d` (fifth state `checked_with_events`; event versions with an as-of rule; SEC backfill coverage). `e2e2771` rejects NaN/infinite move triggers. `1917d63` is schema v2 (versioned events/documents). `9493792` adds the SEC adapter, manual NSE events, coverage states and the CLI. `bce14c2` updates the docs. CI on `bce14c2` ([run 35863687190](https://github.com/devdiv07/MIRROR/actions/runs/35863687190)): pyflakes clean · pytest **122 passed** · pip-audit clean. All tests are offline.
- **Hardening (2026-09-24), after review of `d8fa752`:** `09b12c7` requires `SEC_USER_AGENT` (no built-in contact) and applies one rate limit to every SEC request, including backfill files and retries. `f2213f8` records invalid JSON and wrong response shapes as fetch failures. `2258070` stamps `first_seen_at`/`checked_at` when responses arrive, while windows still end at the pre-fetch cutoff. `440c2c0` (schema v3, `coverage_span`) keeps gaps, so an ordinary run retries a partial or failed period, including a partial first run, until it is fetched. `91eac7d` fixes a coverage-boundary defect found live. CI on `440c2c0` ([run 35904227551](https://github.com/devdiv07/MIRROR/actions/runs/35904227551)): pyflakes clean · pytest **158 passed** · pip-audit clean.
- **Live check (2026-09-23 UTC, AAPL, temporary watchlist):** [runs/2026-09-23-sec-live-check.md](runs/2026-09-23-sec-live-check.md). 12/12 filing links returned 200. 3/3 acceptance times matched EDGAR's index pages. A repeat backfill added 0 versions. A 2010 backfill (1,188 events) exposed the boundary defect, and after `91eac7d` an ordinary rerun closed the gap. The owner's own watchlist has not been ingested yet.

### Step 4 — prices: prices, corporate actions, moves _(done 2026-09-24)_
- [x] Price CSV import with `price_import` provenance, corporate actions, `src/compute/moves.py`
- **Done when:** ADR cases **A3** (split/bonus), **A5** (stale price), **P1** (unknown upstream shown as unknown), **P2** (no bare numbers) and the unrecorded-action guard pass.
- **Result:** `04b1f91` (price CSV import: file hash, declared upstream or `unknown`, newest import visible as of T wins), `13e2a7a` (corporate actions, adjusted moves with statuses, guard, volume ratio and price-claim lines), `3722100` (`ingest` imports `data/prices/*.csv` and `data/corporate_actions.csv`; new `moves` command). CI on `3722100` ([run 35905933630](https://github.com/devdiv07/MIRROR/actions/runs/35905933630)): pyflakes clean · pytest **224 passed** · pip-audit clean. A3, A5, P1, P2 and the guard are named tests in `tests/test_moves.py` and `tests/test_price_provenance.py`, and every number is recomputed from stored rows. Choices beyond the ADR text are listed in its Milestone 3 amendment (§13). The benchmark-relative move moves to Step 5 (A4, R2 need it). All inputs are still synthetic: no real price file has been imported yet.

### Step 5 — brief: timing, evidence labels, brief, feedback _(ACTIVE: code and ADR 0002 done; the real-watchlist run remains)_
- [x] Point-in-time imports first: files read by `ingest` after the SEC requests are stamped when read, not at the cutoff, and a price file's `# as_of` may not be later than its import (`87b379c`, with a test that advances the clock during ingestion)
- [x] `timing.py`, `evidence.py`, `render_markdown.py`, the benchmark-relative move (moved from Step 4), and the `compute`, `brief`, `feedback` and `thesis` CLI commands
- [x] **Gate before shipping:** [ADR 0002](adr/0002-india-disclosure-and-price-sourcing.md) (India sourcing, ADR §4.3) is written. Outcome: India automation is **unresolved**. India stays a manual-entry prototype and is excluded from time-saving measurement. Owner actions are listed in its §5.
- [ ] **One manual run on the real watchlist**, saved as `docs/runs/<date>-first-real-brief.md`. Import real price files (declare `# vendor:` / `# source_url:` only when you know them; otherwise the brief shows "unknown"). Record: the count per coverage group, any price-provenance failures, the upstream price sources shown, every explanation that read as misleading and why, and the minutes spent on NSE review and entry. **Do not commit the watchlist, the brief, price files or contact details.** Record counts and findings, not stock names.
- **Done when:** ADR cases **A1**, **A2**, **A4**, **A4b** (unexplained move with incomplete coverage shows the banner), **R2** and A6 (render) pass. A golden brief test passes. One manual run on the real watchlist is recorded in the run notes: counts per coverage group, provenance failures, and the upstream price source shown.
- **Result so far (2026-09-30):** `87b379c` (point-in-time imports), `1383f51` (schema v4, benchmarks, stored default trigger, market-relative move), `413e80f` (timing tags, evidence labels: A1, A2, A4, A4b, R2 at the label level), `016cf20` (brief with separate knowledge and coverage times; `compute`, `brief`, `feedback`, `thesis`; A1, A2, A4, A4b, R2 and A6 as rendered; golden brief). `49100e2` (an evidence window reaching an unconfigured calendar year is stated on the card instead of aborting the brief; found in review). CI on `49100e2` ([run 36615259637](https://github.com/devdiv07/MIRROR/actions/runs/36615259637)): pyflakes clean · pytest **295 passed** · pip-audit clean. Choices beyond the ADR text are in its Milestone 4 "as built" amendment (§13). `thesis set` was not built: theses stay edited in the watchlist file, which `ingest` logs. Every input is still synthetic.

### Step 6 — Pilot _(4+ weeks)_
- [ ] **US:** use the brief daily and record feedback and time spent through the CLI
- [ ] **India:** keep running it as a prototype. It joins the time-saving measurement only after ADR 0002 establishes a route whose coverage is measurable without relying on the owner's own entry.
- **Done when:** the pilot measures in [PRODUCT.md](PRODUCT.md#pilot-and-measurable-feedback) have a week-1 baseline and a week-4 reading. Report them as measured. No time saving is claimed without them.

---

## DO NOT START (until Step 5 is complete)

- Web UI · API · Docker · PostgreSQL · queues · deployment
- Scraping NSE/BSE pages. Polling NSE RSS or buying a feed only after ADR 0002 records permission and cost.
- Choosing or paying for a price or news vendor (ADR open questions Q1/Q2 first)
- LLM-written explanations or any LLM-produced number
- Macro, news, intraday alerts
- Layers 1, 2, 4, 5 of the original vision

## Parked research track — insider signal

This track does not run in parallel with the slice. When it resumes, it starts with the **verified defects** in [ADR §12](adr/0001-watchlist-event-foundation.md#12-separate-track-insider-signal-research-blockers): cluster look-ahead and current market cap on historical trades. Two more, code F counted as SELL (T1) and a direction/penalty sign error (T2), are fixed in code, with no rerun yet. The fixes come in the order T1–T6 listed there. Only then does it move to the reproducible backtester and IC (T7). Existing scores are unvalidated and must not be relabelled as signals.

**Rules:** one active task · small commits on `main` · check CI after every milestone · no new dependencies without a written reason · no claim without evidence.

---

_Lost? [INDEX.md](INDEX.md) maps every doc._
