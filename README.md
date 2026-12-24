# MIRROR

**Intended product:** a personal, source-linked research assistant for a watchlist of India and US stocks. Each morning it says which material company events happened, why a watched stock made a large move (with dated evidence and what is still unknown), and how new facts bear on the owner's saved thesis. It makes no buy/sell calls and no claims of improved returns. → [docs/PRODUCT.md](docs/PRODUCT.md)

> **Status (2026-09-30): the first slice is built and tested on synthetic fixtures, but it has not yet run on a real watchlist.** The design is in [docs/adr/0001-watchlist-event-foundation.md](docs/adr/0001-watchlist-event-foundation.md), and the active task is in [docs/FOCUS.md](docs/FOCUS.md). India is a manual-entry prototype whose coverage is shown explicitly. Whether it can be automated is unresolved ([ADR 0002](docs/adr/0002-india-disclosure-and-price-sourcing.md)).

## What the code does today

| Part | Where | What it is | Status |
|---|---|---|---|
| Insider conviction research pipeline (US) | `src/` | SEC Form 4 fetch → parse → enrich → 7 weighted scorers → `results/insider_signals_phase2.csv` | **Research only. Unvalidated, with verified defects** (cluster look-ahead, current market cap on historical trades). The sign/penalty error and Form 4 code F counted as a sale are fixed in code, but the results file has not been regenerated. See [ADR §12](docs/adr/0001-watchlist-event-foundation.md#12-separate-track-insider-signal-research-blockers). Do not use its scores as signals. |
| Legacy dissonance prototype | `legacy/` | News sentiment + options/price signals + a dissonance score over 10 hard-coded US mega-caps | Prototype. It does **not** use the `src/` insider scores, and `legacy/run_mirror.py` calls `SEC_INSIDER.PY`, which is not in the repository. Its dependencies are in `requirements-legacy.txt` (textblob → nltk, which has an open advisory: PYSEC-2026-3740). |
| Store, identity and calendar | `src/store/`, `src/core/`, `config/exchanges.yaml`, `config/holidays/` | SQLite schema (ADR §6), stable security keys with symbol history, watchlist loading, and NSE/NYSE/Nasdaq sessions and holidays with cited sources | **Built (Milestone 1), tested offline** |
| Events and coverage | `src/sources/`, `src/core/coverage.py`, `src/cli.py` | SEC EDGAR filings (automatic) and NSE disclosures (manual entry), versioned with as-of reads; per-stock coverage states; `ingest` / `checked` / `events` commands | **Built (Milestone 2), tested offline on fixtures** (tests never use the network). Checked once against live SEC data for AAPL: [run note](docs/runs/2026-09-23-sec-live-check.md) |
| Prices and moves | `src/sources/prices_csv.py`, `src/sources/corporate_actions.py`, `src/compute/moves.py` | Price CSV import with file-hash provenance, owner-entered corporate actions, adjusted daily moves with a calculation trace and the stated upstream source ("unknown" when not declared); `moves` command | **Built (Milestone 3), tested offline on synthetic files** |
| Brief | `src/compute/timing.py`, `src/explain/evidence.py`, `src/brief/` | Benchmark-relative moves, timing tags, the five evidence labels, and the Markdown brief with separate knowledge and coverage times; `compute` / `brief` / `feedback` / `thesis` commands | **Built (Milestone 4), tested offline on synthetic fixtures** (including a golden brief). Not yet run on a real watchlist ([FOCUS.md](docs/FOCUS.md) step 5) |

The earlier 5-layer vision and the insider-IC roadmap remain available as dated research direction. See [docs/INDEX.md](docs/INDEX.md).

## Setup and tests

Python 3.13 (the version CI uses).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt     # includes requirements.txt
python -m pytest tests/ -v
```

Last observed local result: **295 passed, 2 warnings** (2026-09-30, Windows 11, Python 3.13.5): 31 insider-research tests and 264 for the watchlist product. CI on `49100e2` ([run 36615259637](https://github.com/devdiv07/MIRROR/actions/runs/36615259637)): pyflakes clean, 295 passed, pip-audit clean. CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs `pyflakes src/ tests/`, then pytest, then `pip-audit --strict`. All three passed on `d3898bc` with 77 tests ([run 35860281919](https://github.com/devdiv07/MIRROR/actions/runs/35860281919)). CI had been red at the pyflakes step from `e068c91` until `63cf01e`. `legacy/` needs `pip install -r requirements-legacy.txt`, which is not audited in CI; see the note in that file.

## Using the watchlist tools (Milestones 2–4)

```bash
cp config/watchlist.example.yaml config/watchlist.yaml     # then list your stocks (git-ignored)
export SEC_USER_AGENT="Your Name your.email@example.com"   # required: SEC asks automated clients to identify themselves
python -m src.cli ingest                                   # load watchlist, fetch SEC, import data/manual_events.csv
python -m src.cli checked NSE <SYMBOL> --from 2026-09-22T09:00 --through 2026-09-23T08:00   # after reviewing NSE
python -m src.cli events --since 2026-09-22T00:00 --as-of 2026-09-23T08:00
python -m src.cli moves --date 2026-09-22                  # adjusted moves, with trace and price source
python -m src.cli brief                                    # writes briefs/<date>.md (git-ignored)
python -m src.cli feedback explanation 3 wrong_attribution --note "..."   # ids are printed in the brief
python -m src.cli thesis                                   # saved theses and their history
```

A brief has two times. **Knowledge as of** (`--as-of`, default now) is what MIRROR had stored. **Coverage time** (`--through`, default the cutoff of the last SEC check) is where the disclosure window ends. Nothing after the coverage time is presented as checked. Run `ingest`, record your NSE checks through at least the coverage time, then run `brief`. The next brief's window starts where this one's ended. Benchmarks for the market-relative move are listed under `benchmarks:` in the watchlist (see `config/watchlist.example.yaml`), and their prices go in the same price files.

Times without an offset are read as India time. `events` shows, for each stock and required source, one of five coverage states (checked with events, checked with none, not checked, source failed, coverage incomplete) and the disclosures visible at `--as-of`. NSE disclosures are entered by hand in `data/manual_events.csv` (columns `security_key,url,subject,published_at,event_type`), because NSE's terms do not permit automated collection (ADR §4.3). Entering an event does not mark the stock as checked. The database is `data/mirror.sqlite3` (git-ignored).

`ingest` refuses to contact SEC unless `SEC_USER_AGENT` is set with a contact email. MIRROR has no built-in contact. It sends at most 2 SEC requests per second (SEC's limit is 10). A period that SEC did not fully serve, such as an older filings file that failed or returned bad JSON, stays "coverage incomplete", and every later `ingest` retries it until it is fetched.

Prices come from your own files in `data/prices/` (git-ignored), in the format described in [src/sources/prices_csv.py](src/sources/prices_csv.py): `security_key,trade_date,open,high,low,close,volume,adj_close`, raw closes, with optional `# vendor:`, `# source_url:` and `# as_of:` lines at the top. Without them the source is shown as **unknown**. Splits, bonuses and dividends go in `data/corporate_actions.csv` (format in [src/sources/corporate_actions.py](src/sources/corporate_actions.py)), each with a link to its notice. A move of 30% or more that looks like an unrecorded split is held as "check corporate actions", not shown as a move.

## Running the insider research pipeline (optional, research only)

`data/*.csv` and `results/*.csv` are git-ignored. A clean clone has no input data, so run the stages in order from the repo root. All three stages need network access: stages 1–2 call SEC EDGAR, and stage 3 calls Yahoo Finance via `yfinance`. Stages 1–2 need `SEC_USER_AGENT` set to a name and contact email, as SEC asks for automated access; without it they stop before the first SEC request.

```bash
python -m src.parsers.sec_filings_fetcher        # → data/insider_filings.csv (universe: config/universe_smallmid.txt)
python -m src.parsers.insider_parser_v2          # → data/insider_transactions.csv
python -m src.pipeline.run_scoring_pipeline      # → results/insider_signals_phase2.csv
```

These commands match the modules' `__main__` entry points, but they were **not re-run** for this README. One caveat: the parser's `__main__` demo section imports modules by pre-reorg paths ([insider_parser_v2.py:392-393](src/parsers/insider_parser_v2.py)) and will likely fail *after* the CSV has been written.

## Documentation

Start at **[docs/INDEX.md](docs/INDEX.md)**. Key entries:

- [docs/FOCUS.md](docs/FOCUS.md): the one active task
- [docs/PRODUCT.md](docs/PRODUCT.md): what MIRROR is for, scope, and pilot measures
- [docs/adr/0001-watchlist-event-foundation.md](docs/adr/0001-watchlist-event-foundation.md): architecture of the first slice, plus the verified insider defects
- [docs/architecture.md](docs/architecture.md): structure of the existing insider and legacy code
- [contributing.md](contributing.md): setup and contribution guide

## License

MIT — see [LICENSE](LICENSE).
