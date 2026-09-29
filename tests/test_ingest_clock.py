"""
Point-in-time stamps when the clock moves during `ingest` (ADR 0001 §5; Milestone 4, first commit).

`ingest` takes its cutoff before the SEC requests, and those can take minutes. Files read after them
(manual events, corporate actions, price CSVs) were first seen when they were read, not at the
cutoff. An as-of query between the cutoff and that read must not see them.
"""

import io
from datetime import date, timedelta

from src import cli
from src.compute.moves import compute_move
from src.store import db
from tests.support import CALENDARS, NOW, WATCHLIST, FakeClock, FakeHttp, sid

T = db.utc_iso
LATENCY = 300                          # seconds per SEC request; three CIKs -> the clock moves 15 minutes
SEC_DONE = NOW + timedelta(seconds=3 * LATENCY)
HEADER = 'security_key,trade_date,open,high,low,close,volume,adj_close\n'


def _inputs(tmp_path, *, vendor_as_of=None):
    (tmp_path / 'w.yaml').write_text(WATCHLIST, encoding='utf-8')
    (tmp_path / 'manual.csv').write_text(
        'security_key,url,subject,published_at,event_type\n'
        'IN:NSE:TESTIN,https://nsearchives.example/o.pdf,Outcome of Board Meeting,2026-09-22 16:05,board_outcome\n',
        encoding='utf-8')
    (tmp_path / 'ca.csv').write_text(
        'security_key,action_type,ex_date,new_per_old,cash_amount,currency,url,published_at\n'
        'US:NASDAQ:TDCA,dividend,2026-09-22,,0.26,USD,https://example.com/div,\n', encoding='utf-8')
    prices = tmp_path / 'prices'
    prices.mkdir()
    head = f'# as_of: {vendor_as_of}\n' if vendor_as_of else ''
    (prices / 'tdca.csv').write_text(head + HEADER + 'US:NASDAQ:TDCA,2026-09-21,,,,100,1000,\n'
                                     'US:NASDAQ:TDCA,2026-09-22,,,,108,1000,\n', encoding='utf-8')
    return ['ingest', '--watchlist', str(tmp_path / 'w.yaml'), '--manual-events', str(tmp_path / 'manual.csv'),
            '--corporate-actions', str(tmp_path / 'ca.csv'), '--prices-dir', str(prices)]


def _ingest(tmp_path, argv):
    clock = FakeClock()
    dbp = str(tmp_path / 'm.sqlite3')
    out = io.StringIO()
    code = cli.main(['--db', dbp, *argv], now=NOW, out=out, http_get=FakeHttp(clock=clock, latency=LATENCY),
                    utcnow=clock.now)
    return code, out.getvalue(), db.connect(dbp)


def test_files_read_after_the_sec_fetch_are_stamped_when_read(tmp_path):
    code, _, conn = _ingest(tmp_path, _inputs(tmp_path))
    assert code == 0
    assert conn.execute("SELECT MAX(window_end) FROM coverage_check WHERE source = 'SEC_EDGAR'").fetchone()[0] == T(NOW)

    (imported_at,) = conn.execute('SELECT imported_at FROM price_import').fetchone()
    (action_seen,) = conn.execute('SELECT first_seen_at FROM corporate_action').fetchone()
    (event_seen,) = conn.execute("SELECT e.first_seen_at FROM event e JOIN source_document d USING (doc_id)"
                                 " WHERE d.source = 'MANUAL_NSE'").fetchone()
    for stamp in (imported_at, action_seen, event_seen):
        assert stamp >= T(SEC_DONE)                     # read after the SEC requests, not at the cutoff


def test_a_later_import_is_invisible_to_an_earlier_as_of_query(tmp_path):
    _, _, conn = _ingest(tmp_path, _inputs(tmp_path))
    tdca = sid(conn, 'US:NASDAQ:TDCA')
    between = T(NOW + timedelta(minutes=5))             # after the cutoff, before the file was read

    assert db.price_bars_as_of(conn, tdca, between) == {}
    assert db.corporate_actions_as_of(conn, tdca, between) == []
    assert db.events_as_of(conn, as_of=between, source='MANUAL_NSE') == []
    m = compute_move(conn, tdca, date(2026, 9, 22), as_of=between, calendars=CALENDARS)
    assert m.status == 'stale' and m.move is None

    later = compute_move(conn, tdca, date(2026, 9, 22), as_of=T(SEC_DONE), calendars=CALENDARS)
    assert later.status == 'computed' and round(later.move_pct, 6) == 8.0
    assert 'dividend_ex_date 0.26 USD' in later.flags


def test_vendor_as_of_after_the_file_was_read_is_rejected(tmp_path, capsys):
    after_read = T(SEC_DONE + timedelta(minutes=1))
    code, _, conn = _ingest(tmp_path, _inputs(tmp_path, vendor_as_of=after_read))
    assert code == 2 and 'later than' in capsys.readouterr().err
    assert conn.execute('SELECT COUNT(*) FROM price_import').fetchone()[0] == 0


def test_vendor_as_of_between_cutoff_and_read_is_accepted(tmp_path):
    before_read = T(NOW + timedelta(minutes=10))        # after the cutoff, but before the file was read
    code, _, conn = _ingest(tmp_path, _inputs(tmp_path, vendor_as_of=before_read))
    assert code == 0
    assert conn.execute('SELECT vendor_as_of FROM price_import').fetchone()[0] == before_read
