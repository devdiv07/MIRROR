"""Offline T4 regression tests using synthetic transactions and market observations."""

import ast
import shutil
import socket
import sqlite3
import sys
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import yfinance
from curl_cffi import requests as curl_requests

from src.core.calendar import load_calendars
from src.enrichment.enrich_market_context import enrich_market_context
from src.parsers.insider_parser_v2 import parse_form4_xml
from src.pipeline import run_scoring_pipeline as pipeline
from src.sources.prices_csv import import_price_file
from src.store import db


ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 11, 27)
FILING = '2026-12-01'
CUT = datetime(2026, 12, 1, 4, 59, 59, 999999, tzinfo=timezone.utc)
CIK = '0000009999'
COLUMNS = ['market_cap', 'avg_30d_dollar_volume']


class UnexpectedNetwork(BaseException):
    """Escapes provider error handling if a regression attempts real network I/O."""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*args, **kwargs):
        raise UnexpectedNetwork('market-context regressions must be offline')

    monkeypatch.setattr(socket, 'getaddrinfo', no_network)
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    monkeypatch.setattr(socket.socket, 'connect_ex', no_network)
    monkeypatch.setattr(curl_requests.Session, 'request', no_network)


@dataclass(frozen=True)
class Security:
    security_id: int = 7
    issuer_cik: str = CIK
    exchange: str = 'NYSE'
    currency: str = 'USD'


@dataclass(frozen=True)
class Bar:
    security_id: int
    session_date: date
    close: float
    volume: float | None
    available_at: datetime
    imported_at: datetime
    currency: str = 'USD'
    basis: str = 'raw'
    snapshot_at: datetime | None = None


@dataclass(frozen=True)
class Shares:
    security_id: int
    issuer_cik: str
    observation_date: date
    shares: float
    available_at: datetime
    first_seen_at: datetime
    whole_company_on_this_line: bool = True
    basis: str = 'raw'


class FakeMarket:
    def __init__(self):
        self.calendar = load_calendars(str(ROOT / 'config/exchanges.yaml'))['NYSE']
        self.security = Security()
        self.bars = {}
        self.shares = {}
        self.lookups = []
        self.requests = []
        self.fail_prices = False
        self.fail_shares = False

    def add_window(self, day, close=10.0, volume=100.0, shares=200.0):
        prior = []
        for session in self.calendar.sessions_between(day - timedelta(days=55), day):
            if session.day == day:
                continue
            prior.append(session)
        sessions = list(prior[-30:])
        session = self.calendar.session(day)
        if session is not None:
            sessions.append(session)
            close_at = session.close_utc()
            self.shares[day] = Shares(7, CIK, day, shares, close_at, close_at)
        for session in sessions:
            close_at = session.close_utc()
            self.bars[session.day] = Bar(7, session.day, close, volume, close_at, close_at)
        return tuple(s.day for s in prior[-30:])

    def resolve_security(self, symbol, issuer_cik, security_title, on):
        self.lookups.append((symbol, issuer_cik, security_title, on))
        return self.security

    def daily_bars(self, security, days, cutoff):
        self.requests.append((security.security_id, tuple(days), cutoff))
        if self.fail_prices:
            raise OSError('synthetic price failure')
        # Deliberately return even out-of-window or late records. The consumer
        # still has to enforce the requested dates and cutoff on each record.
        return self.bars

    def company_shares(self, security, on, cutoff):
        if self.fail_shares:
            raise OSError('synthetic shares failure')
        return self.shares.get(on)


@pytest.fixture
def market():
    return FakeMarket()


def row(day=DAY, filing=FILING, **overrides):
    return {
        'ticker': 'UNUSED', 'date': day.isoformat(), 'filing_date': filing,
        'transaction_date_source': 'form4_xml', 'issuer_cik': CIK,
        'form4_symbol': 'XMPL', 'security_title': 'Common Stock', **overrides,
    }


def enrich(market, *rows):
    return enrich_market_context(
        pd.DataFrame(rows or (row(),)), provider=market, calendars={'NYSE': market.calendar},
    )


def values(df, index=0):
    return tuple(None if pd.isna(df.iloc[index][column]) else df.iloc[index][column] for column in COLUMNS)


def test_original_broadcasting_defect_without_provider(monkeypatch, capsys):
    calls = []

    class CurrentTicker:
        def __init__(self, symbol):
            calls.append(symbol)

        info = {'marketCap': 1_000_000_000}

        def history(self, **kwargs):
            calls.append(kwargs)
            return pd.DataFrame({'Close': [100.0], 'Volume': [100_000]},
                                index=pd.to_datetime(['2026-12-22']))

    monkeypatch.setattr(yfinance, 'Ticker', CurrentTicker)
    out = enrich_market_context(pd.DataFrame([
        row(date(2026, 4, 1), '2026-04-02'), row(date(2026, 8, 3), '2026-08-04'),
    ]))
    assert [values(out, 0), values(out, 1)] == [(None, None), (None, None)]
    assert not calls
    printed = capsys.readouterr().out
    assert 'Market cap coverage: 0/2' in printed and 'ADV coverage: 0/2' in printed


def test_same_symbol_dates_use_exactly_30_prior_sessions_and_dated_identity(market):
    older, newer = date(2026, 8, 3), DAY
    earlier = market.add_window(older, close=12, volume=100, shares=300)
    later = market.add_window(newer, close=20, volume=100, shares=400)
    extra_day = market.calendar.previous_session(later[0]).day
    market.bars[extra_day] = replace(market.bars[later[0]], session_date=extra_day, close=1e8)
    market.bars[newer] = replace(market.bars[newer], volume=1e8)
    out = enrich(market, row(older, '2026-08-04'), row(newer))
    assert [values(out, 0), values(out, 1)] == [(3600, 1200), (8000, 2000)]
    assert market.lookups == [('XMPL', CIK, 'Common Stock', older), ('XMPL', CIK, 'Common Stock', newer)]
    assert market.requests[0][1] == (*earlier, older)
    assert market.requests[1][1] == (*later, newer)
    assert date(2026, 11, 26) not in later


def test_future_additions_cannot_change_earlier_context(market):
    prior = market.add_window(DAY)
    original = enrich(market)
    tomorrow = date(2026, 11, 30)
    market.bars[tomorrow] = replace(market.bars[DAY], session_date=tomorrow, close=1e8)
    market.shares[tomorrow] = replace(market.shares[DAY], observation_date=tomorrow, shares=1e8)
    assert values(enrich(market)) == values(original) == (2000, 1000)
    # A provider cannot disguise a future observation as a requested day.
    market.bars[prior[-1]] = market.bars[tomorrow]
    assert values(enrich(market)) == (2000, None)


@pytest.mark.parametrize('day,filing,expected', [
    (date(2026, 3, 6), '2026-03-07', datetime(2026, 3, 7, 4, 59, 59, 999999, tzinfo=timezone.utc)),
    (date(2026, 3, 9), '2026-03-10', datetime(2026, 3, 10, 3, 59, 59, 999999, tzinfo=timezone.utc)),
])
def test_date_only_cutoff_is_eastern_exclusive_across_dst(market, day, filing, expected):
    market.add_window(day)
    market.shares[day] = replace(market.shares[day], available_at=expected, first_seen_at=expected)
    assert values(enrich(market, row(day, filing))) == (2000, 1000)
    assert market.requests[-1][2] == expected
    market.shares[day] = replace(market.shares[day], first_seen_at=expected + timedelta(microseconds=1))
    assert values(enrich(market, row(day, filing))) == (None, 1000)


def test_exact_filing_cutoff_and_early_close_isolation(market):
    market.add_window(DAY)
    assert market.calendar.session(DAY).close_utc().hour == 18
    first = row(filing=DAY.isoformat(), filing_public_at='2026-11-27T12:59:59-05:00')
    second = row(filing=DAY.isoformat(), filing_public_at='2026-11-27T18:00:00Z')
    out = enrich(market, first, second, second)
    assert [values(out, i) for i in range(3)] == [(None, 1000), (2000, 1000), (2000, 1000)]
    assert len(market.requests) == 2


@pytest.mark.parametrize('day', [date(2026, 11, 26), date(2026, 11, 28)])
def test_holiday_and_weekend_have_only_prior_adv(market, day):
    previous = market.add_window(day)
    assert values(enrich(market, row(day))) == (None, 1000)
    assert market.requests[-1][1] == previous and all(d < day for d in previous)


@pytest.mark.parametrize('day', [date(2025, 12, 30), date(2026, 1, 8)])
def test_unknown_calendar_or_incomplete_calendar_history(market, day):
    if day.year == 2026:
        session = market.calendar.session(day)
        close = session.close_utc()
        market.bars[day] = Bar(7, day, 10, 100, close, close)
        market.shares[day] = Shares(7, CIK, day, 200, close, close)
    cap = 2000 if day.year == 2026 else None
    assert values(enrich(market, row(day, '2026-01-09'))) == (cap, None)


@pytest.mark.parametrize('fields', [
    {'transaction_date_source': ''}, {'transaction_date_source': 'filing_date'},
    {'date': '2026-11-27T14:00:00'}, {'filing_date': '2026-11-26'}, {'filing_date': ''},
    {'filing_public_at': '2026-12-01T15:00:00'}, {'filing_public_at': '2026-11-26T14:00:00Z'},
    {'issuer_cik': 'bad'}, {'form4_symbol': ''}, {'security_title': ' '}, {'is_derivative': True},
])
def test_rejects_unverified_or_impossible_transaction(market, fields):
    market.add_window(DAY)
    assert values(enrich(market, row(**fields))) == (None, None)
    assert not market.lookups


@pytest.mark.parametrize('security', [None, Security(issuer_cik='0000004321'), Security(currency='CAD')])
def test_requires_eligible_dated_security(market, security):
    market.add_window(DAY)
    market.security = security
    assert values(enrich(market)) == (None, None)
    assert not market.requests


@pytest.mark.parametrize('field,bad', [
    ('close', None), ('close', 0), ('close', float('inf')), ('close', 'broken'),
    ('volume', None), ('volume', -1), ('volume', float('nan')), ('volume', float('inf')),
    ('currency', 'EUR'), ('basis', 'adjusted'), ('security_id', 99),
    ('available_at', None), ('available_at', '2026-11-27T10:00:00'),
    ('available_at', datetime(2026, 11, 25, 15, tzinfo=timezone.utc)),
    ('available_at', CUT + timedelta(microseconds=1)),
    ('imported_at', CUT + timedelta(microseconds=1)),
])
def test_bad_or_late_prior_bar_leaves_cap_independently(market, field, bad):
    last = market.add_window(DAY)[-1]
    market.bars[last] = replace(market.bars[last], **{field: bad})
    assert values(enrich(market)) == (2000, None)


def test_verified_zero_volume_is_included_and_missing_trade_bar_only_affects_cap(market):
    prior = market.add_window(DAY)
    market.bars[prior[-1]] = replace(market.bars[prior[-1]], volume=0)
    del market.bars[DAY]
    assert values(enrich(market)) == (None, pytest.approx(1000 * 29 / 30))


@pytest.mark.parametrize('field,bad', [
    ('observation_date', date(2026, 11, 25)), ('observation_date', date(2026, 11, 30)),
    ('basis', 'split_adjusted'), ('whole_company_on_this_line', False), ('security_id', 99),
    ('issuer_cik', '0000004321'), ('shares', None), ('shares', 0), ('shares', float('inf')),
    ('shares', float('nan')), ('shares', 'broken'), ('available_at', None),
    ('available_at', datetime(2026, 11, 26, 15, tzinfo=timezone.utc)),
    ('available_at', CUT + timedelta(microseconds=1)),
    ('first_seen_at', CUT + timedelta(microseconds=1)),
])
def test_unverified_company_share_facts_are_missing(market, field, bad):
    market.add_window(DAY)
    market.shares[DAY] = replace(market.shares[DAY], **{field: bad})
    assert values(enrich(market)) == (None, 1000)


def test_provider_errors_are_independent(market):
    market.add_window(DAY)
    market.fail_shares = True
    assert values(enrich(market)) == (None, 1000)
    market.fail_prices = True
    assert values(enrich(market)) == (None, None)


def test_form4_csv_roundtrip_through_normal_pipeline(tmp_path, monkeypatch, capsys, market):
    xml = (ROOT / 'tests/fixtures/form4/tax_withholding_and_sale.xml').read_text(encoding='utf-8')
    xml = xml.replace('2026-03-02</value>', DAY.isoformat() + '</value>', 1)
    xml = xml.replace('<transactionDate><value>2026-03-02</value></transactionDate>', '', 1)
    expected = parse_form4_xml(xml, 'XMPL', FILING)
    assert [r.get('transaction_date_source') for r in expected] == ['form4_xml', 'filing_date']
    assert [r.get('issuer_cik') for r in expected] == [CIK, CIK]
    assert [r.get('form4_symbol') for r in expected] == ['XMPL', 'XMPL']
    assert [r.get('security_title') for r in expected] == ['Common Stock', 'Common Stock']
    for name in ('config', 'data', 'results'):
        (tmp_path / name).mkdir()
    shutil.copy(ROOT / 'config/scoring.yaml', tmp_path / 'config/scoring.yaml')
    pd.DataFrame(expected).to_csv(tmp_path / 'data/insider_transactions.csv', index=False)
    market.add_window(DAY)
    monkeypatch.chdir(tmp_path)
    pipeline.main(market_provider=market, calendars={'NYSE': market.calendar})
    out = pd.read_csv(tmp_path / 'results/insider_signals_phase2.csv').set_index('transaction_type')
    assert list(out.reset_index().columns) == [
        'transaction_type', 'ticker', 'date', 'filing_date', 'insider_name', 'title', 'shares', 'price',
        'dollar_value', 'pct_holdings_transacted', 'market_cap', 'avg_30d_dollar_volume',
        'is_10b51_plan', 'conviction_signal',
    ]
    assert out.loc['TAX_WITHHOLD', 'market_cap'] == 2000
    assert pd.isna(out.loc['SELL', 'market_cap']) and pd.isna(out.loc['SELL', 'avg_30d_dollar_volume'])
    report = capsys.readouterr().out
    assert 'Market cap coverage: 1/2' in report and 'ADV coverage: 1/2' in report
    assert 'Incomplete market context' in report


def test_stale_report_has_no_canonical_writer():
    tree = ast.parse((ROOT / 'scripts/_post_fix_report.py').read_text(encoding='utf-8'))
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == 'to_csv' for node in ast.walk(tree))


@pytest.fixture
def price_store(tmp_path, market):
    from src.sources.historical_market_context import SqliteMarketData

    conn = db.connect(str(tmp_path / 'archive.sqlite3'))
    key = 'US:NYSE:XMPL'
    sid, _ = db.upsert_security(
        conn, security_key=key, market='US', exchange='NYSE', name='Example',
        currency='USD', timezone='America/New_York', company_id_type='CIK',
        company_id=CIK, now='2026-01-01T04:00:00Z',
    )
    db.upsert_symbol_period(conn, security_id=sid, exchange='NYSE', symbol='XMPL',
                            valid_from='2026-01-01', valid_to='2026-12-15')
    db.upsert_symbol_period(conn, security_id=sid, exchange='NYSE', symbol='NEW',
                            valid_from='2026-12-15', valid_to=None)
    days = market.add_window(DAY)

    def add_snapshot(name, at, *, as_of='2026-11-27T18:00:00Z', vendor='Fixture',
                     source_url='https://example.test/prices', day_prices=None):
        path = tmp_path / f'{name}.csv'
        metadata = {
            'vendor': vendor, 'source_url': source_url, 'as_of': as_of,
        }
        header = ''.join(f'# {k}: {v}\n' for k, v in metadata.items() if v is not None)
        lines = ''.join(f'{key},{day},{close},100,999\n'
                        for day, close in (day_prices or dict.fromkeys(days, 10)).items())
        path.write_text(header + 'security_key,trade_date,close,volume,adj_close\n' + lines,
                        encoding='utf-8')
        return import_price_file(conn, str(path), now=datetime.fromisoformat(at),
                                 calendars={'NYSE': market.calendar})

    try:
        yield SqliteMarketData(conn, {key: 'Common Stock'}), conn, sid, days, add_snapshot
    finally:
        conn.close()


def test_sqlite_uses_dated_mapping_and_excludes_late_imports(market, price_store):
    provider, _, sid, days, add = price_store
    add('old', '2026-11-30T20:00:00Z')
    common = {'calendars': {'NYSE': market.calendar}, 'provider': provider}
    rows = pd.DataFrame([row(), row(filing='2026-12-02')])
    before = enrich_market_context(rows, **common)
    assert values(before) == (None, 1000)
    add('future-revision', '2026-12-01T05:00:00Z', day_prices={days[-1]: 40})
    after = enrich_market_context(rows, **common)
    assert values(after) == values(before)
    assert values(after, 1) == (None, 1100)
    assert provider.resolve_security('XMPL', CIK, 'Common Stock', DAY).security_id == sid
    assert provider.resolve_security('XMPL', CIK, 'Common Stock', date(2026, 12, 15)) is None
    assert provider.resolve_security('NEW', CIK, 'Common Stock', date(2026, 12, 15)).security_id == sid
    assert provider.resolve_security('XMPL', CIK, 'Class Z', DAY) is None


def test_sqlite_timestamp_resolution_and_unavailable_archive(market, price_store):
    provider, _, _, _, add = price_store
    common = {'calendars': {'NYSE': market.calendar}, 'provider': provider}
    add('same-second', '2026-12-01T05:00:00.500Z')
    rows = pd.DataFrame([
        row(filing_public_at='2026-12-01T05:00:00.600Z'),
        row(filing_public_at='2026-12-01T05:00:01Z'),
        row(filing_public_at='2026-11-30T20:00:00Z', filing='2026-11-30'),
    ])
    out = enrich_market_context(rows, **common)
    assert [values(out, i) for i in range(3)] == [(None, None), (None, 1000), (None, None)]


@pytest.mark.parametrize('declaration', [
    {'vendor': None}, {'vendor': 'UNKNOWN'}, {'source_url': None}, {'as_of': None},
    {'as_of': '2026-09-01T20:00:00Z'},
])
def test_sqlite_provenance_ok_does_not_make_an_import_eligible(market, price_store, declaration):
    provider, conn, sid, days, add = price_store
    add('bad-metadata', '2026-11-30T20:00:00Z', **declaration)
    records = db.price_bars_as_of(conn, sid, '2026-12-01T04:59:59Z')
    assert records[days[-1].isoformat()]['provenance_ok']
    assert values(enrich_market_context(
        pd.DataFrame([row()]), provider=provider, calendars={'NYSE': market.calendar},
    )) == (None, None)


def test_sqlite_rejects_ambiguous_dated_symbol_and_malformed_import(market, price_store):
    provider, conn, _, _, add = price_store
    result = add('bad-clock', '2026-11-30T20:00:00Z')
    conn.execute('UPDATE price_import SET imported_at = ? WHERE import_id = ?',
                 ('2026-11-30 20:00:00', result.import_id))
    assert values(enrich_market_context(
        pd.DataFrame([row()]), provider=provider, calendars={'NYSE': market.calendar},
    )) == (None, None)
    other, _ = db.upsert_security(
        conn, security_key='US:NASDAQ:XMPL', market='US', exchange='NASDAQ', name='Another line',
        currency='USD', timezone='America/New_York', company_id_type='CIK',
        company_id=CIK, now='2026-01-01T04:00:00Z',
    )
    db.upsert_symbol_period(conn, security_id=other, exchange='NASDAQ', symbol='XMPL',
                            valid_from='2026-01-01', valid_to=None)
    assert provider.resolve_security('XMPL', CIK, 'Common Stock', DAY) is None


def test_pipeline_command_reads_verified_archive_without_mutating_it(tmp_path, monkeypatch, price_store, capsys):
    _, conn, _, _, add = price_store
    add('archived', '2026-11-30T20:00:00Z')
    before = [tuple(imported) for imported in conn.execute('SELECT * FROM price_import')]
    xml = (ROOT / 'tests/fixtures/form4/tax_withholding_and_sale.xml').read_text(encoding='utf-8')
    xml = xml.replace('<transactionDate><value>2026-03-02', f'<transactionDate><value>{DAY}')
    rows = parse_form4_xml(xml, 'XMPL', FILING)
    shutil.copytree(ROOT / 'config', tmp_path / 'config')
    (tmp_path / 'data').mkdir()
    pd.DataFrame(rows).to_csv(tmp_path / 'data/insider_transactions.csv', index=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', [
        'run_scoring_pipeline', '--market-db', 'archive.sqlite3',
        '--market-class', 'US:NYSE:XMPL=Common Stock',
    ])
    pipeline._command_line()
    output = pd.read_csv(tmp_path / 'results/insider_signals_phase2.csv')
    assert output['avg_30d_dollar_volume'].tolist() == [1000.0, 1000.0]
    assert output['market_cap'].isna().all()
    assert 'Market cap coverage: 0/2' in capsys.readouterr().out
    assert [tuple(imported) for imported in conn.execute('SELECT * FROM price_import')] == before


@pytest.mark.parametrize('archive', ['missing', 'not_sqlite', 'no_tables', 'some_tables'])
def test_pipeline_command_rejects_unusable_archive_before_writing(tmp_path, monkeypatch, capsys, archive):
    path = tmp_path / 'archive.sqlite3'
    if archive == 'not_sqlite':
        path.write_text('# Not a database\n' * 100, encoding='utf-8')
    elif archive != 'missing':
        conn = db.connect(str(path)) if archive == 'some_tables' else sqlite3.connect(path)
        conn.execute('DROP TABLE price_bar' if archive == 'some_tables' else 'CREATE TABLE other (x)')
        conn.commit()
        conn.close()
    xml = (ROOT / 'tests/fixtures/form4/tax_withholding_and_sale.xml').read_text(encoding='utf-8')
    shutil.copytree(ROOT / 'config', tmp_path / 'config')
    (tmp_path / 'data').mkdir()
    pd.DataFrame(parse_form4_xml(xml, 'XMPL', FILING)).to_csv(
        tmp_path / 'data/insider_transactions.csv', index=False)
    results = tmp_path / 'results/insider_signals_phase2.csv'
    results.parent.mkdir()
    results.write_bytes(b'existing results\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', [
        'run_scoring_pipeline', '--market-db', path.name,
        '--market-class', 'US:NYSE:XMPL=Common Stock',
    ])
    exit_code = 0
    try:
        pipeline._command_line()
    except SystemExit as stopped:
        exit_code = stopped.code
    assert results.read_bytes() == b'existing results\n'
    assert exit_code == 2
    captured = capsys.readouterr()
    assert '--market-db archive.sqlite3 is not a readable MIRROR price archive' in captured.err
    assert 'Scoring transactions' not in captured.out
    assert path.exists() == (archive != 'missing')
