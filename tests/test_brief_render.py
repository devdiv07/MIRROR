"""
The Markdown brief (ADR 0001 §8, §9; Milestone 4), run end to end through the CLI on offline
fixtures: the two brief times, cases A1, A2, A4, A4b, R2 and A6 as rendered, the wording rules, the
brief chain, feedback and thesis commands, and a golden file of a full brief.

Scenario (all synthetic): the clock starts at the SEC cutoff T0 = 2026-09-23T01:00Z. Each SEC
request takes 60 s, so the TDC filing's response arrives at T1 = 01:01Z. Files are read at 01:02Z,
the NSE check through T0 is recorded at 01:03Z, and the brief is written at T2 = 01:05Z.

To regenerate the golden file after an intended change: MIRROR_UPDATE_GOLDEN=1 pytest tests/test_brief_render.py
and review the diff before committing it.
"""

import csv
import io
import os
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from src import cli
from src.brief import assemble, render_markdown
from src.sources import sec_submissions
from src.sources.prices_csv import import_price_file
from src.store import db
from tests.support import (
    BRIEF_WATCHLIST, CALENDARS, NOW, ROOT, FakeClock, FakeHttp, new_store, no_sleep, price_csv,
)

T = db.utc_iso
GOLDEN = ROOT / 'tests' / 'fixtures' / 'briefs' / 'golden.md'
T0 = NOW                                              # SEC cutoff: the coverage time
T1 = NOW + timedelta(seconds=60)                      # the TDC filing's response arrives
T2 = NOW + timedelta(minutes=5)                       # the brief: the knowledge time

PRICES = {'IN:NSE:TESTIN': (100, 108),                # A1: results pre-open, NSE checked
          'IN:NSE:TESTUN': (100, 110),                # A4b: no NSE check
          'US:NASDAQ:TDCA': (100, 111),               # A2: 8-K after the close
          'US:NASDAQ:TDCB': (100, 101),               # below the trigger
          'US:NYSE:TQC': (100, 110),                  # A4: nothing found, SEC checked
          'IN:BENCH:NIFTY': (1000, 1002),
          'US:BENCH:SPX': (1000, 1003)}
EVENTS = [
    ('IN:NSE:TESTIN', 'https://nsearchives.example/testin-results-q1.pdf',
     'Financial Results for the quarter ended June 30, 2026', '2026-09-22T08:40:00+05:30', 'results'),
    ('IN:NSE:TESTIN', 'https://nsearchives.example/testin-analyst-meet.pdf',
     'Intimation of analyst meet', '2026-09-23 06:31', 'other_disclosure'),     # after T0; IST assumed
]


@pytest.fixture(autouse=True)
def no_real_sec_waits(monkeypatch):
    """The fake clock models request time; skip the SEC client's real rate-limit and retry sleeps."""
    real = sec_submissions.ingest_sec
    monkeypatch.setattr(sec_submissions, 'ingest_sec', lambda *a, **k: real(*a, **dict(k, sleep=no_sleep)))


CAUSAL = re.compile(r'\b(caused|causes|causing|because|due to|driven by|led to|triggered by|thanks to)\b', re.I)


class Run:
    def __init__(self, tmp_path, *, sec_routes=None, prices=PRICES, events=EVENTS, nse_check=True):
        self.tmp, self.db = tmp_path, str(tmp_path / 'mirror.sqlite3')
        (tmp_path / 'w.yaml').write_text(BRIEF_WATCHLIST, encoding='utf-8')
        (tmp_path / 'prices').mkdir()
        (tmp_path / 'prices' / 'eod.csv').write_bytes(price_csv(prices))
        with open(tmp_path / 'manual.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f, lineterminator='\n')
            w.writerow(['security_key', 'url', 'subject', 'published_at', 'event_type'])
            w.writerows(events)
        clock = FakeClock(T0)
        clock.t = 0.0
        http = FakeHttp(sec_routes, clock=clock, latency=60)
        self.run('ingest', '--watchlist', str(tmp_path / 'w.yaml'), '--manual-events', str(tmp_path / 'manual.csv'),
                 '--prices-dir', str(tmp_path / 'prices'), now=T0, utcnow=clock.now, http_get=http)
        if nse_check:
            self.run('checked', 'NSE', 'TSTIN', '--from', '2026-09-17T00:00:00+05:30',
                     '--through', '2026-09-23T06:30:00+05:30', now=NOW + timedelta(minutes=3))

    def run(self, *argv, now, utcnow=None, http_get=None):
        out = io.StringIO()
        code = cli.main(['--db', self.db, *argv], now=now, out=out, utcnow=utcnow, http_get=http_get or FakeHttp())
        self.out = out.getvalue()
        assert code == 0, self.out
        return self.out

    def brief(self, *argv, now=T2):
        text = self.run('brief', '--out-dir', str(self.tmp / 'briefs'), *argv, now=now)
        path = re.search(r'written to (\S+):', text).group(1)
        return Path(path).read_text(encoding='utf-8')


def _card(text, key):
    part = text.split('## Unusual moves')[1].split('## Prices')[0]
    return part.split(f'### {key} — ')[1].split('\n### ')[0]


def _group(text, title):
    return text.split(f'### {title} (')[1].split('\n### ')[0].split('\n---')[0]


# ── the golden brief ─────────────────────────────────────────────────────────

def test_golden_brief(tmp_path):
    text = Run(tmp_path).brief()
    if os.environ.get('MIRROR_UPDATE_GOLDEN') == '1':
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_bytes(text.encode('utf-8'))
    assert text == GOLDEN.read_text(encoding='utf-8')


# ── two times: knowledge (T2) and source coverage (T0) ───────────────────────

def test_brief_shows_both_times_and_never_claims_the_tail(tmp_path):
    text = Run(tmp_path).brief()
    assert f'| **Knowledge as of** | 2026-09-23 06:35:00 IST ({T(T2)})' in text
    assert (f'| **Coverage time** | 2026-09-23 06:30:00 IST ({T(T0)}), the cutoff of the last SEC EDGAR check:'
            ' the disclosure window ends here.') in text
    assert f'| **Not covered** | after {T(T0)} through {T(T2)}: no source was checked for this period' in text
    # The filing was received at T1, after the coverage time, and is known at T2 ...
    tdca = text.split('## What changed')[1].split('### US:NASDAQ:TDCA')[1].split('###')[0]
    assert f'first seen {T(T1)}' in tdca and 'published 2026-09-22 16:30:00 EDT' in tdca
    # ... while the SEC check behind it reaches only T0.
    assert f'US:NASDAQ:TDCA — Test Dual Class Inc (Class A) · SEC EDGAR · checked through {T(T0)}: 1 new' in text
    # An event published after T0 is known but counts toward no coverage state.
    testin = text.split('## What changed')[1].split('### IN:NSE:TESTIN')[1].split('### ')[0]
    tail = testin.split('After the coverage window')[1]
    assert '"Intimation of analyst meet"' in tail and 'time zone assumed IST' in tail


def test_coverage_through_the_knowledge_time_is_incomplete_for_the_tail(tmp_path):
    text = Run(tmp_path).brief('--through', T(T2))
    assert '| **Not covered** | none' in text and 'set with --through' in text
    incomplete = _group(text, 'Coverage incomplete')
    for key in ('US:NASDAQ:TDCA', 'US:NASDAQ:TDCB', 'US:NYSE:TQC', 'IN:NSE:TESTIN'):
        assert key in incomplete                                    # checked only through T0, not to T2
    assert '- none' in _group(text, 'Checked, no new disclosures')


def test_before_the_response_arrived_the_filing_is_unknown(tmp_path):
    r = Run(tmp_path)
    text = r.brief('--as-of', T(NOW + timedelta(seconds=30)), now=T2)
    assert '8k_item' not in text                                   # received at T1, after this as-of
    assert 'No watched stock crossed its move trigger' in text     # prices were read at 01:02Z
    assert 'US:NYSE:TQC: session 2026-09-22, prices as of none: stale: no price data' in text
    assert '- none' in _group(text, 'Checked, new disclosures above')
    assert '**SEC EDGAR:** never fetched by the knowledge time.' in text
    assert 'US:NASDAQ:TDCA — Test Dual Class Inc (Class A) · SEC EDGAR · never checked' in _group(text, 'Not checked')


# ── the ADR cases as rendered ────────────────────────────────────────────────

def test_a1_card(tmp_path):                                                              # A1
    card = _card(Run(tmp_path).brief(), 'IN:NSE:TESTIN')
    assert '**Evidence label: `documented_event`.** A documented event preceded or coincided with the move.' in card
    assert ('- Disclosed before the session opened: **results** "Financial Results for the quarter ended June 30,'
            ' 2026" · published 2026-09-22 08:40:00 IST (entered by you)') in card
    assert '[source](https://nsearchives.example/testin-results-q1.pdf)' in card
    assert '⚠' not in card


def test_a2_card(tmp_path):                                                              # A2
    card = _card(Run(tmp_path).brief(), 'US:NASDAQ:TDCA')
    assert '**Evidence label: `no_verified_explanation_yet`.**' in card
    after = card.split('**Reported after the move**')[1].split('**Competing factors**')[0]
    assert '- Reported after the move; it cannot have been available before it: **8k_item** "8-K"' in after
    assert '- Nothing preceded or coincided with the move.' in card and '⚠' not in card


def test_a4_card(tmp_path):                                                              # A4
    card = _card(Run(tmp_path).brief(), 'US:NYSE:TQC')
    assert ('**Evidence label: `no_verified_explanation_yet`.** No verified explanation yet. Every required source'
            f' was checked for this window (SEC EDGAR checked through {T(T0)}), and no qualifying official event'
            ' was found.') in card
    assert '+9.70% market-relative vs US:BENCH:SPX' in card and '⚠' not in card


def test_a4b_card_opens_with_the_banner(tmp_path):                                       # A4b
    card = _card(Run(tmp_path).brief(), 'IN:NSE:TESTUN')
    first = card.split('\n\n')[1]
    assert first.startswith('> ⚠ COVERAGE INCOMPLETE: NSE not checked')
    assert '`no_evidence_coverage_incomplete`' in card and 'no_verified_explanation_yet' not in card
    assert 'No explanation found, but NSE was not checked for this window. This does not mean nothing happened.' in card


def test_r2_card(tmp_path):                                                              # R2
    prices = dict(PRICES, **{'IN:NSE:TESTIN': (100, 106), 'IN:BENCH:NIFTY': (1000, 1055)})
    card = _card(Run(tmp_path, prices=prices).brief(), 'IN:NSE:TESTIN')
    assert '**Evidence label: `multiple_factors`.**' in card
    assert ('- The stock largely moved with its benchmark: the market-relative move (+0.50%) is below the 5% trigger'
            in card)


def test_a6_source_outage_renders(tmp_path):                                             # A6 (render)
    outage = {url: [503] for url in (FakeHttp().routes)}
    r = Run(tmp_path, sec_routes=outage)             # 3 attempts x 60 s per CIK: the run ends at 01:06Z
    text = r.brief('--through', T(T0), now=T0 + timedelta(minutes=10))
    assert re.search(r'- \*\*SEC EDGAR: failed\*\* at 2026-09-23T01:06:00Z \(.*HTTP 503 after 3 attempts.*\);'
                     r' last success never\.', text)
    failed = _group(text, 'Source failed')
    for key in ('US:NASDAQ:TDCA', 'US:NASDAQ:TDCB', 'US:NYSE:TQC'):
        assert f'- {key} — ' in failed
    card = _card(text, 'US:NYSE:TQC')
    assert card.split('\n\n')[1].startswith('> ⚠ COVERAGE INCOMPLETE: SEC EDGAR failed at')
    assert '`no_evidence_coverage_incomplete`' in card


# ── wording and provenance rules ─────────────────────────────────────────────

def test_no_causal_wording_and_no_probabilities(tmp_path):
    text = Run(tmp_path).brief()
    assert not CAUSAL.search(text)
    assert not re.search(r'\b(probability|likely|confidence|chance)\b', text, re.I)


def test_every_percentage_has_its_trace_and_upstream_beside_it(tmp_path):
    text = Run(tmp_path).brief()
    for key in ('IN:NSE:TESTIN', 'IN:NSE:TESTUN', 'US:NASDAQ:TDCA', 'US:NYSE:TQC'):
        facts = _card(text, key).split('**Observed facts**')[1].split('**Evidence**')[0]
        assert re.search(r'- trace: close [\d,.]+ \(2026-09-22\) vs [\d,.]+ \(2026-09-21\) ÷ k=1 · import #1', facts)
        assert '- Upstream price source: unknown (owner-supplied file eod.csv, sha256 ' in facts
        assert 'benchmark ' in facts and ': trace: close 1,00' in facts
    outside = text.split('## Unusual moves')[0] + text.split('## Prices')[1]
    assert not re.search(r'[+-]\d+\.\d+%', outside)                   # no bare number outside the cards


def test_every_watched_stock_is_in_exactly_one_group(tmp_path):
    text = Run(tmp_path).brief()
    coverage = text.split('## Coverage')[1]
    for key in ('IN:NSE:TESTIN', 'IN:NSE:TESTUN', 'US:NASDAQ:TDCA', 'US:NASDAQ:TDCB', 'US:NYSE:TQC'):
        assert coverage.count(f'- {key} — ') == 1
    assert 'BENCH' not in coverage                                   # benchmarks are not watched


# ── the brief chain, compute, feedback and thesis ────────────────────────────

def test_next_brief_starts_where_the_previous_ended_and_rerun_keeps_the_window(tmp_path):
    r = Run(tmp_path)
    r.brief()
    assert 'brief #1 written to' in r.out and '2026-09-23.md' in r.out
    r.brief(now=T2 + timedelta(minutes=1))                          # same coverage time: a rerun
    assert 'brief #2' in r.out and f'window ({T(T0 - timedelta(hours=24))}, {T(T0)}]' in r.out
    conn = db.connect(r.db)
    assert [tuple(x) for x in conn.execute('SELECT window_start, window_end FROM brief')] == [
        (T(T0 - timedelta(hours=24)), T(T0))] * 2
    later = T0 + timedelta(hours=24)
    r.run('ingest', '--watchlist', str(tmp_path / 'w.yaml'), '--manual-events', 'none.csv',
          '--prices-dir', str(tmp_path / 'prices'), now=later)
    text = r.brief(now=later + timedelta(minutes=5))
    assert f'| **Disclosure window** | after {T(T0)} through {T(later)} (from the end of brief #2) |' in text
    assert os.path.exists(tmp_path / 'briefs' / '2026-09-24.md')


def test_empty_window_is_refused(tmp_path, capsys):
    r = Run(tmp_path)
    r.brief()
    code = cli.main(['--db', r.db, 'brief', '--out-dir', str(tmp_path / 'b'), '--since', T(T0)], now=T2,
                    out=io.StringIO())
    assert code == 2 and 'is empty' in capsys.readouterr().err


def test_compute_stores_explanations_without_a_brief(tmp_path):
    r = Run(tmp_path)
    text = r.run('compute', now=T2)
    assert 'IN:NSE:TESTIN: session 2026-09-22: card, documented_event (explanation #' in text
    assert 'US:NASDAQ:TDCB: session 2026-09-22: computed' in text
    conn = db.connect(r.db)
    assert conn.execute('SELECT COUNT(*) FROM explanation').fetchone()[0] == 4
    assert conn.execute('SELECT COUNT(*) FROM brief').fetchone()[0] == 0


def test_feedback_is_appended(tmp_path, capsys):
    r = Run(tmp_path)
    r.brief()
    assert 'recorded feedback #1: wrong_attribution on explanation #1' in r.run(
        'feedback', 'explanation', '1', 'wrong_attribution', '--note', 'the 8-K was routine', now=T2)
    assert 'recorded feedback #2: missed_event on watchlist_item #2' in r.run(
        'feedback', 'missed', 'IN:NSE:TESTUN', '--url', 'https://nsearchives.example/testun-order.pdf', now=T2)
    conn = db.connect(r.db)
    rows = [tuple(x) for x in conn.execute('SELECT target_type, target_id, kind, note, new_value FROM feedback')]
    assert rows == [('explanation', 1, 'wrong_attribution', 'the 8-K was routine', None),
                    ('watchlist_item', 2, 'missed_event', None, 'https://nsearchives.example/testun-order.pdf')]
    for argv, message in ((['explanation', '99', 'relevant'], 'no explanation #99'),
                          (['event', '1'], 'needs a kind'),
                          (['missed', 'IN:NSE:TESTUN', '--url', 'http://x'], 'https link'),
                          (['missed', 'US:BENCH:SPX', '--url', 'https://x.example'], 'not a watched security')):
        assert cli.main(['--db', r.db, 'feedback', *argv], now=T2, out=io.StringIO()) == 2
        assert message in capsys.readouterr().err


def test_thesis_shows_the_text_and_its_history(tmp_path):
    r = Run(tmp_path)
    (tmp_path / 'w.yaml').write_text(BRIEF_WATCHLIST.replace('New capacity lifts margins from FY27',
                                                             'Margins recover in FY28'), encoding='utf-8')
    r.run('ingest', '--watchlist', str(tmp_path / 'w.yaml'), '--manual-events', 'none.csv',
          '--prices-dir', str(tmp_path / 'prices'), now=T2)
    text = r.run('thesis', 'IN:NSE:TESTIN', now=T2)
    assert 'thesis:  Margins recover in FY28' in text
    assert (f"{T(T2)} changed from 'New capacity lifts margins from FY27' (2-3 years) to"
            " 'Margins recover in FY28' (2-3 years)") in text


@pytest.mark.parametrize('argv, message', [
    (['--through', '2026-09-24T00:00:00Z'], 'after the knowledge time'),
    (['--date', '22-09-2026'], 'not YYYY-MM-DD'),
])
def test_bad_brief_options(tmp_path, capsys, argv, message):
    r = Run(tmp_path)
    assert cli.main(['--db', r.db, 'brief', '--out-dir', str(tmp_path / 'b'), *argv], now=T2,
                    out=io.StringIO()) == 2
    assert message in capsys.readouterr().err


def test_uncovered_calendar_year_in_the_evidence_window_is_stated_not_fatal(tmp_path):
    conn = new_store(tmp_path, BRIEF_WATCHLIST)
    p = tmp_path / 'jan.csv'
    p.write_bytes(b'security_key,trade_date,open,high,low,close,volume,adj_close\n'
                  b'US:NYSE:TQC,2026-01-02,,,,100,1000,\nUS:NYSE:TQC,2026-01-05,,,,110,1000,\n')
    import_price_file(conn, str(p), now=NOW, calendars=CALENDARS)
    b = assemble.build_brief(conn, as_of=T(NOW), calendars=CALENDARS, through=T(NOW),
                             session_date=date(2026, 1, 5))     # the evidence window starts in 2025
    tqc = next(s for s in b.securities if s.security['security_key'] == 'US:NYSE:TQC')
    assert tqc.card and tqc.explanation is None and '2025' in tqc.note
    card = _card(render_markdown.render(b), 'US:NYSE:TQC')
    assert card.split('\n\n')[1].startswith('> ⚠ EVIDENCE NOT EVALUATED: ')
    assert '+10.00% adjusted close-to-close (2026-01-02 to 2026-01-05)' in card and 'Evidence label' not in card
