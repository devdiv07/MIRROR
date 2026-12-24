"""The insider parsers send SEC the contact from SEC_USER_AGENT, or send nothing. No built-in contact."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import requests

from src.parsers import insider_parser, insider_parser_v2, sec_filings_fetcher, universe
from src.sources.sec_submissions import MissingUserAgent

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = {
    'insider_parser': lambda: insider_parser.fetch_form4_xml('https://example.invalid/form4.xml'),
    'insider_parser_v2': lambda: insider_parser_v2.fetch_form4_xml('https://example.invalid/form4.xml'),
    'sec_filings_fetcher': lambda: sec_filings_fetcher.get_company_filings('XMPL', '0000000001'),
    'universe': lambda: universe.resolve_universe(['XMPL'], refresh=True),
}


class FakeResponse:
    status_code = 200
    text = '<ownershipDocument/>'

    def raise_for_status(self):
        pass

    def json(self):
        recent = {'form': [], 'filingDate': [], 'primaryDocument': [], 'accessionNumber': []}
        return {} if self.url == universe.COMPANY_TICKERS_URL else {'filings': {'recent': recent}}


@pytest.fixture
def sent(monkeypatch, tmp_path):
    """The User-Agent of every request. Nothing reaches the network."""
    agents = []

    def fake_get(url, headers, timeout):
        agents.append(headers['User-Agent'])
        response = FakeResponse()
        response.url = url
        return response

    monkeypatch.setattr(requests, 'get', fake_get)
    monkeypatch.chdir(tmp_path)          # universe caches its download under data/
    return agents


@pytest.mark.parametrize('request_sec', REQUESTS.values(), ids=REQUESTS.keys())
@pytest.mark.parametrize('value', [None, 'MIRROR research tool'], ids=['missing', 'no-email'])
def test_no_request_without_a_contact(request_sec, value, sent, monkeypatch):
    if value is None:
        monkeypatch.delenv('SEC_USER_AGENT')
    else:
        monkeypatch.setenv('SEC_USER_AGENT', value)
    with pytest.raises(MissingUserAgent, match='SEC_USER_AGENT is not set'):
        request_sec()
    assert sent == []


@pytest.mark.parametrize('request_sec', REQUESTS.values(), ids=REQUESTS.keys())
def test_the_declared_contact_is_sent(request_sec, sent, monkeypatch):
    monkeypatch.setenv('SEC_USER_AGENT', 'Test Person test@example.com')
    request_sec()
    assert sent == ['Test Person test@example.com']


def test_import_and_local_parsing_work_without_the_variable():
    code = (
        'from src.parsers import insider_parser, insider_parser_v2, sec_filings_fetcher, universe\n'
        'for parser in (insider_parser, insider_parser_v2):\n'
        "    xml = open('tests/fixtures/form4/tax_withholding_and_sale.xml', encoding='utf-8').read()\n"
        "    assert len(parser.parse_form4_xml(xml, 'XMPL', '2026-03-03')) == 2\n"
    )
    env = {k: v for k, v in os.environ.items() if k != 'SEC_USER_AGENT'}
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
