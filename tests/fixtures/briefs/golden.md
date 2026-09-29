# MIRROR brief · 2026-09-23 06:35:00 IST

This brief has two times. What MIRROR knows is read as of the knowledge time; what was checked ends at the coverage time.

| | |
|---|---|
| **Knowledge as of** | 2026-09-23 06:35:00 IST (2026-09-23T01:05:00Z): records MIRROR had stored by then |
| **Coverage time** | 2026-09-23 06:30:00 IST (2026-09-23T01:00:00Z), the cutoff of the last SEC EDGAR check: the disclosure window ends here. Whether each source was checked up to it is under Coverage |
| **Disclosure window** | after 2026-09-22T01:00:00Z through 2026-09-23T01:00:00Z (first brief: the 24 hours before the coverage time) |
| **Not covered** | after 2026-09-23T01:00:00Z through 2026-09-23T01:05:00Z: no source was checked for this period. Events MIRROR already holds from it are listed as after the coverage window and count toward no coverage state |

## Sources

- **SEC EDGAR:** last run ok, cutoff 2026-09-23T01:00:00Z, finished 2026-09-23T01:02:00Z; last success 2026-09-23T01:02:00Z.
- **NSE:** manual entry only; India automation is unresolved (ADR 0002). Coverage is what you recorded with `checked NSE`. Last manual event import 2026-09-23T01:02:00Z (ok).
- **Prices:** 1 file(s) imported by the knowledge time, latest 2026-09-23T01:02:00Z (eod.csv). Upstream: unknown.

## What changed

### IN:NSE:TESTIN — Test India Ltd

- **results** "Financial Results for the quarter ended June 30, 2026" · published 2026-09-22 08:40:00 IST (entered by you) · first seen 2026-09-23T01:02:00Z · [source](https://nsearchives.example/testin-results-q1.pdf) · event #3

After the coverage window (known, but no source was checked for this period):

- **other_disclosure** "Intimation of analyst meet" · published 2026-09-23 06:31:00 IST (entered by you, time zone assumed IST) · first seen 2026-09-23T01:02:00Z · [source](https://nsearchives.example/testin-analyst-meet.pdf) · event #4

### US:NASDAQ:TDCA — Test Dual Class Inc (Class A)

- **8k_item** "8-K" · published 2026-09-22 16:30:00 EDT (source timestamp) · first seen 2026-09-23T01:01:00Z · [source](https://www.sec.gov/Archives/edgar/data/1234/000000123426000031/tdc-20260922.htm) · event #1

### US:NASDAQ:TDCB — Test Dual Class Inc (Class B)

- **8k_item** "8-K" · published 2026-09-22 16:30:00 EDT (source timestamp) · first seen 2026-09-23T01:01:00Z · [source](https://www.sec.gov/Archives/edgar/data/1234/000000123426000031/tdc-20260922.htm) · event #2

## Unusual moves

### IN:NSE:TESTIN — Test India Ltd · session 2026-09-22 · explanation #1

**Observed facts** (move trigger 5%, watchlist default)

- +8.00% adjusted close-to-close (2026-09-21 to 2026-09-22)
- trace: close 108.00 (2026-09-22) vs 100.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- volume 2.00× the median of the prior 20 sessions
- Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)
- +7.80% market-relative vs IN:BENCH:NIFTY (stock minus benchmark; not an abnormal return: no factor model)
- benchmark IN:BENCH:NIFTY: +0.20% adjusted close-to-close (2026-09-21 to 2026-09-22)
- benchmark IN:BENCH:NIFTY: trace: close 1,002.00 (2026-09-22) vs 1,000.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- benchmark IN:BENCH:NIFTY: volume 2.00× the median of the prior 20 sessions
- benchmark IN:BENCH:NIFTY: Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)

**Evidence** (searched 2026-09-18 15:30:00 IST to 2026-09-22 15:30:00 IST: from the close before the previous session to this session's close)

- Disclosed before the session opened: **results** "Financial Results for the quarter ended June 30, 2026" · published 2026-09-22 08:40:00 IST (entered by you) · first seen 2026-09-23T01:02:00Z · [source](https://nsearchives.example/testin-results-q1.pdf) · event #3 · possible contributor, not a verified cause

**Evidence label: `documented_event`.** A documented event preceded or coincided with the move. It is a possible contributor, not a verified cause.

**Reported after the move**

- Reported after the move; it cannot have been available before it: **other_disclosure** "Intimation of analyst meet" · published 2026-09-23 06:31:00 IST (entered by you, time zone assumed IST) · first seen 2026-09-23T01:02:00Z · [source](https://nsearchives.example/testin-analyst-meet.pdf) · event #4

**Competing factors**

- Benchmark IN:BENCH:NIFTY moved +0.20% in the same session

**Thesis** (horizon 2-3 years): "New capacity lifts margins from FY27". Whether this move bears on it is your judgement: `python -m src.cli feedback explanation 1 relevant` (or `not_relevant`, `wrong_attribution`).

**Missing information**

- 1 manually entered event time(s) had no UTC offset; IST was assumed
- NSE is covered only by manual entry (ADR 0002: India automation is unresolved)
- No news source is connected: news is not searched

### IN:NSE:TESTUN — Test Unchecked Ltd · session 2026-09-22 · explanation #2

> ⚠ COVERAGE INCOMPLETE: NSE not checked for this window (never checked)

**Observed facts** (move trigger 5%, watchlist default)

- +10.00% adjusted close-to-close (2026-09-21 to 2026-09-22)
- trace: close 110.00 (2026-09-22) vs 100.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- volume 2.00× the median of the prior 20 sessions
- Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)
- +9.80% market-relative vs IN:BENCH:NIFTY (stock minus benchmark; not an abnormal return: no factor model)
- benchmark IN:BENCH:NIFTY: +0.20% adjusted close-to-close (2026-09-21 to 2026-09-22)
- benchmark IN:BENCH:NIFTY: trace: close 1,002.00 (2026-09-22) vs 1,000.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- benchmark IN:BENCH:NIFTY: volume 2.00× the median of the prior 20 sessions
- benchmark IN:BENCH:NIFTY: Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)

**Evidence** (searched 2026-09-18 15:30:00 IST to 2026-09-22 15:30:00 IST: from the close before the previous session to this session's close)

- Nothing preceded or coincided with the move.

**Evidence label: `no_evidence_coverage_incomplete`.** No explanation found, but NSE was not checked for this window. This does not mean nothing happened.

**Competing factors**

- Benchmark IN:BENCH:NIFTY moved +0.20% in the same session

**Thesis:** none saved for this stock. Feedback: `python -m src.cli feedback explanation 2 relevant` (or `not_relevant`, `wrong_attribution`).

**Missing information**

- NSE is covered only by manual entry (ADR 0002: India automation is unresolved)
- No news source is connected: news is not searched

### US:NASDAQ:TDCA — Test Dual Class Inc (Class A) · session 2026-09-22 · explanation #3

**Observed facts** (move trigger 5%, watchlist default)

- +11.00% adjusted close-to-close (2026-09-21 to 2026-09-22)
- trace: close 111.00 (2026-09-22) vs 100.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- volume 2.00× the median of the prior 20 sessions
- Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)
- +10.70% market-relative vs US:BENCH:SPX (stock minus benchmark; not an abnormal return: no factor model)
- benchmark US:BENCH:SPX: +0.30% adjusted close-to-close (2026-09-21 to 2026-09-22)
- benchmark US:BENCH:SPX: trace: close 1,003.00 (2026-09-22) vs 1,000.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- benchmark US:BENCH:SPX: volume 2.00× the median of the prior 20 sessions
- benchmark US:BENCH:SPX: Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)

**Evidence** (searched 2026-09-18 16:00:00 EDT to 2026-09-22 16:00:00 EDT: from the close before the previous session to this session's close)

- Nothing preceded or coincided with the move.

**Evidence label: `no_verified_explanation_yet`.** No verified explanation yet. Every required source was checked for this window (SEC EDGAR checked through 2026-09-23T01:00:00Z), and no qualifying official event was found.

**Reported after the move**

- Reported after the move; it cannot have been available before it: **8k_item** "8-K" · published 2026-09-22 16:30:00 EDT (source timestamp) · first seen 2026-09-23T01:01:00Z · [source](https://www.sec.gov/Archives/edgar/data/1234/000000123426000031/tdc-20260922.htm) · event #1

**Competing factors**

- Benchmark US:BENCH:SPX moved +0.30% in the same session

**Thesis** (horizon 3-5 years): "Services mix keeps growing". Whether this move bears on it is your judgement: `python -m src.cli feedback explanation 3 relevant` (or `not_relevant`, `wrong_attribution`).

**Missing information**

- No news source is connected: news is not searched

### US:NYSE:TQC — Test Quiet Corp · session 2026-09-22 · explanation #4

**Observed facts** (move trigger 5%, watchlist default)

- +10.00% adjusted close-to-close (2026-09-21 to 2026-09-22)
- trace: close 110.00 (2026-09-22) vs 100.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- volume 2.00× the median of the prior 20 sessions
- Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)
- +9.70% market-relative vs US:BENCH:SPX (stock minus benchmark; not an abnormal return: no factor model)
- benchmark US:BENCH:SPX: +0.30% adjusted close-to-close (2026-09-21 to 2026-09-22)
- benchmark US:BENCH:SPX: trace: close 1,003.00 (2026-09-22) vs 1,000.00 (2026-09-21) ÷ k=1 · import #1 · calc moves/1+c77b02a9
- benchmark US:BENCH:SPX: volume 2.00× the median of the prior 20 sessions
- benchmark US:BENCH:SPX: Upstream price source: unknown (owner-supplied file eod.csv, sha256 5c99b2372304, imported 2026-09-23T01:02:00Z)

**Evidence** (searched 2026-09-18 16:00:00 EDT to 2026-09-22 16:00:00 EDT: from the close before the previous session to this session's close)

- Nothing preceded or coincided with the move.

**Evidence label: `no_verified_explanation_yet`.** No verified explanation yet. Every required source was checked for this window (SEC EDGAR checked through 2026-09-23T01:00:00Z), and no qualifying official event was found.

**Competing factors**

- Benchmark US:BENCH:SPX moved +0.30% in the same session

**Thesis:** none saved for this stock. Feedback: `python -m src.cli feedback explanation 4 relevant` (or `not_relevant`, `wrong_attribution`).

**Missing information**

- No news source is connected: news is not searched

## Prices

- IN:NSE:TESTIN: session 2026-09-22, prices as of 2026-09-22: card above (explanation #1)
- IN:NSE:TESTUN: session 2026-09-22, prices as of 2026-09-22: card above (explanation #2)
- US:NASDAQ:TDCA: session 2026-09-22, prices as of 2026-09-22: card above (explanation #3)
- US:NASDAQ:TDCB: session 2026-09-22, prices as of 2026-09-22: computed; below the 5% trigger (default), no card (see `moves`)
- US:NYSE:TQC: session 2026-09-22, prices as of 2026-09-22: card above (explanation #4)

## Coverage: disclosure window after 2026-09-22T01:00:00Z through 2026-09-23T01:00:00Z

Each watched stock appears once per required source.

### Checked, new disclosures above (3)

- IN:NSE:TESTIN — Test India Ltd · NSE · checked through 2026-09-23T01:00:00Z: 1 new disclosure
- US:NASDAQ:TDCA — Test Dual Class Inc (Class A) · SEC EDGAR · checked through 2026-09-23T01:00:00Z: 1 new disclosure
- US:NASDAQ:TDCB — Test Dual Class Inc (Class B) · SEC EDGAR · checked through 2026-09-23T01:00:00Z: 1 new disclosure

### Checked, no new disclosures (1)

- US:NYSE:TQC — Test Quiet Corp · SEC EDGAR · checked through 2026-09-23T01:00:00Z: no new disclosures

### Not checked (1)

- IN:NSE:TESTUN — Test Unchecked Ltd · NSE · never checked

### Source failed (0)

- none

### Coverage incomplete (0)

- none

---

Calculation: brief/1;evidence/1+cd0bd04a;moves/1+c77b02a9.
