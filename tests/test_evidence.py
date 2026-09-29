"""
Evidence labels (ADR 0001 §8; Milestone 4): cases A1, A2, A4, A4b and R2 at the label level, plus
the other label paths, the as-of rule and explanation storage. The rendered wording of the same
cases is tested in tests/test_brief_render.py. Offline: SEC responses come from tests/fixtures/sec.
"""

import csv

import pytest

from src.compute.moves import compute_move, relative_move
from src.explain.evidence import CALC_VERSION, explain, record
from src.sources import manual_events
from src.sources.corporate_actions import import_corporate_actions
from src.sources.prices_csv import import_price_file
from src.sources.sec_submissions import ingest_sec
from src.store import db
from tests.support import (
    BRIEF_WATCHLIST, CALENDARS, D, HOUR, NOW, FakeHttp, new_store, no_sleep, price_csv, sid, watched_us,
)

T = db.utc_iso
AS_OF = T(NOW)                                    # 2026-09-23T01:00Z: after both markets closed on D
RESULTS = 'Financial Results for the quarter ended June 30, 2026'
RESULTS_URL = 'https://nsearchives.example/testin-results-q1.pdf'


def _store(tmp_path, prices, *, sec=False, events=(), check=False, key='IN:NSE:TESTIN', events_at=NOW):
    conn = new_store(tmp_path, BRIEF_WATCHLIST)
    path = tmp_path / 'prices.csv'
    path.write_bytes(price_csv(prices))
    import_price_file(conn, str(path), now=NOW, calendars=CALENDARS)
    if sec:
        ingest_sec(conn, watched_us(conn), now=NOW, get=FakeHttp(), sleep=no_sleep, utcnow=lambda: NOW)
    if events:
        m = tmp_path / 'manual.csv'
        with open(m, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['security_key', 'url', 'subject', 'published_at', 'event_type'])
            w.writerows(events)
        manual_events.import_manual_events(conn, str(m), now=events_at)
    if check:
        manual_events.record_manual_check(conn, security_key=key, now=NOW,
                                          start=manual_events.parse_local_time('2026-09-17T00:00:00+05:30', 'x')[0],
                                          through=manual_events.parse_local_time('2026-09-22T15:30:00+05:30', 'x')[0])
    return conn


def _explain(conn, key, as_of=AS_OF):
    s = sid(conn, key)
    m = compute_move(conn, s, D, as_of=as_of, calendars=CALENDARS)
    rel = relative_move(conn, m, as_of=as_of, calendars=CALENDARS)
    return explain(conn, s, m, rel, as_of=as_of, calendars=CALENDARS, trigger=db.effective_trigger(conn, s))


def _results(published='2026-09-22T08:40:00+05:30', key='IN:NSE:TESTIN', url=RESULTS_URL, subject=RESULTS,
             kind='results'):
    return (key, url, subject, published, kind)


# ── The ADR cases ────────────────────────────────────────────────────────────

def test_a1_verified_pre_open_result(tmp_path):                                           # A1
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108), 'IN:BENCH:NIFTY': (1000, 1002)},
                  events=[_results()], check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'documented_event' and exp.complete and exp.banner == []
    [item] = exp.before
    assert (item.tag, item.role) == ('pre_open', 'documented')
    assert item.event['subject'] == RESULTS and item.event['url'] == RESULTS_URL      # verbatim, linked
    assert exp.label_factors == [] and exp.trigger_pct == 5.0


def test_a2_filing_after_the_close_does_not_explain_the_move(tmp_path):                   # A2
    conn = _store(tmp_path, {'US:NASDAQ:TDCA': (100, 111), 'US:BENCH:SPX': (1000, 1003)}, sec=True)
    exp = _explain(conn, 'US:NASDAQ:TDCA')
    assert exp.label == 'no_verified_explanation_yet' and exp.complete and exp.banner == []
    [after] = exp.after
    assert after.tag == 'after_close' and after.role == 'context'
    assert after.event['published_at'] == '2026-09-22T20:30:00Z' and after.event['event_type'] == '8k_item'
    assert exp.before == []


def test_a4_unexplained_move_with_full_coverage(tmp_path):                                # A4
    conn = _store(tmp_path, {'US:NYSE:TQC': (100, 110), 'US:BENCH:SPX': (1000, 1003)}, sec=True)
    exp = _explain(conn, 'US:NYSE:TQC')
    assert exp.label == 'no_verified_explanation_yet' and exp.banner == [] and exp.items == []
    [cov] = exp.coverage
    assert (cov.source, cov.state) == ('SEC_EDGAR', 'checked_no_events')
    assert cov.detail == 'checked through 2026-09-23T01:00:00Z: no new disclosures'
    assert round(exp.relative.pct, 6) == 9.7
    assert exp.competing == ['Benchmark US:BENCH:SPX moved +0.30% in the same session'] and exp.label_factors == []


def test_a4b_unexplained_move_with_incomplete_coverage(tmp_path):                         # A4b
    conn = _store(tmp_path, {'IN:NSE:TESTUN': (100, 110), 'IN:BENCH:NIFTY': (1000, 1002)})
    exp = _explain(conn, 'IN:NSE:TESTUN')
    assert exp.label == 'no_evidence_coverage_incomplete' and not exp.complete
    assert exp.banner == ['⚠ COVERAGE INCOMPLETE: NSE not checked for this window (never checked)']


def test_r2_market_wide_move_is_multiple_factors(tmp_path):                               # R2
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 106), 'IN:BENCH:NIFTY': (1000, 1055)},
                  events=[_results()], check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'multiple_factors' and exp.banner == []
    assert round(exp.relative.pct, 6) == 0.5
    assert exp.label_factors == ['The stock largely moved with its benchmark: the market-relative move (+0.50%)'
                                 ' is below the 5% trigger']


# ── Other label paths ────────────────────────────────────────────────────────

def test_other_disclosure_is_only_a_plausible_association(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)},
                  events=[_results(kind='other_disclosure', subject='Clarification on news item')], check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'plausible_association' and exp.before[0].role == 'context'


def test_documented_event_with_incomplete_coverage_keeps_its_label_and_shows_the_banner(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTUN': (100, 110)}, events=[_results(key='IN:NSE:TESTUN')])
    exp = _explain(conn, 'IN:NSE:TESTUN')
    assert exp.label == 'documented_event' and exp.banner[0].startswith('⚠ COVERAGE INCOMPLETE: NSE not checked')


def test_two_documented_events_are_multiple_factors(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, check=True, events=[
        _results(), _results(url='https://nsearchives.example/board.pdf', subject='Outcome of Board Meeting',
                             kind='board_outcome', published='2026-09-21T16:00:00+05:30')])
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'multiple_factors'
    assert sorted(i.tag for i in exp.before) == ['pre_open', 'pre_open']       # 16:00 IST on D-1 is after its close
    assert '2 documented events preceded or coincided with the move' in exp.label_factors


def test_dividend_ex_date_is_a_competing_factor(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, events=[_results()], check=True)
    ca = tmp_path / 'ca.csv'
    ca.write_text('security_key,action_type,ex_date,new_per_old,cash_amount,currency,url,published_at\n'
                  f'IN:NSE:TESTIN,dividend,{D},,5,INR,https://nsearchives.example/div.pdf,\n', encoding='utf-8')
    import_corporate_actions(conn, str(ca), now=NOW, calendars=CALENDARS)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'multiple_factors'
    assert exp.label_factors == ['Dividend ex-date on the session (5 INR per share); the move is a price return']


def test_disclosure_during_the_session_notes_missing_intraday_prices(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, events=[_results('2026-09-22T11:00:00+05:30')],
                  check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.label == 'documented_event' and exp.before[0].tag == 'during_session'
    assert exp.missing[0].startswith('No intraday prices')


def test_event_before_the_evidence_window_is_not_evidence(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, events=[_results('2026-09-18T15:00:00+05:30')],
                  check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')                      # 09-18 15:00 IST is before close(D-2)
    assert exp.items == [] and exp.label == 'no_verified_explanation_yet'


def test_event_first_seen_after_as_of_is_not_used(tmp_path):                             # as-of (R1 for labels)
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, events=[_results()], check=True,
                  events_at=NOW + HOUR)
    assert _explain(conn, 'IN:NSE:TESTIN').label == 'no_verified_explanation_yet'
    assert _explain(conn, 'IN:NSE:TESTIN', as_of=T(NOW + HOUR)).label == 'documented_event'


def test_incomplete_record_is_not_evidence_and_makes_coverage_incomplete(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)}, check=True)
    s = sid(conn, 'IN:NSE:TESTIN')
    doc, _ = db.upsert_source_document(conn, source='MANUAL_NSE', source_doc_key='no-link', url=None,
                                       content_sha256='x', published_at='2026-09-22T03:10:00Z',
                                       published_basis='user_entered', first_seen_at=AS_OF)
    db.upsert_event_version(conn, security_id=s, source='MANUAL_NSE', source_doc_key='no-link', doc_id=doc,
                            event_type='results', subject=RESULTS, event_time=None,
                            published_at='2026-09-22T03:10:00Z', first_seen_at=AS_OF)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    assert exp.items[0].role == 'context' and exp.items[0].note == 'incomplete record: no url'
    assert exp.label == 'no_evidence_coverage_incomplete'
    assert exp.banner == ['⚠ COVERAGE INCOMPLETE: event #1 is an incomplete record: no url']


def test_only_a_computed_move_is_explained(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108)})
    s = sid(conn, 'IN:NSE:TESTUN')                               # no prices: stale
    m = compute_move(conn, s, D, as_of=AS_OF, calendars=CALENDARS)
    with pytest.raises(ValueError, match="not 'stale'"):
        explain(conn, s, m, relative_move(conn, m, as_of=AS_OF, calendars=CALENDARS), as_of=AS_OF,
                calendars=CALENDARS, trigger=(5.0, 'default'))


# ── Storage ──────────────────────────────────────────────────────────────────

def test_record_stores_the_explanation_once(tmp_path):
    conn = _store(tmp_path, {'IN:NSE:TESTIN': (100, 108), 'IN:BENCH:NIFTY': (1000, 1002)},
                  events=[_results()], check=True)
    exp = _explain(conn, 'IN:NSE:TESTIN')
    first = record(conn, exp)
    assert record(conn, _explain(conn, 'IN:NSE:TESTIN')) == first                   # same inputs: same row
    row = conn.execute('SELECT * FROM explanation').fetchone()
    assert (row['evidence_label'], row['calc_version'], row['as_of']) == ('documented_event', CALC_VERSION, AS_OF)
    assert row['move_pct'] == exp.move.move_pct and row['relative_move_pct'] == exp.relative.pct
    assert [tuple(r) for r in conn.execute('SELECT event_id, timing_tag, role FROM explanation_evidence')] == [
        (1, 'pre_open', 'documented')]

    conn.execute('UPDATE watchlist_item SET move_trigger_pct = 7')                  # a setting changed
    with pytest.raises(db.IdentityConflict, match='already recorded with different content'):
        record(conn, _explain(conn, 'IN:NSE:TESTIN'))
