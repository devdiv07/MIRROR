"""Both parsers read XML fetched from the network, so they must use defusedxml and skip bad filings."""
import pandas as pd
import pytest

from src.parsers import insider_parser, insider_parser_v2

NORMAL = """<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner><rptOwnerName>Jane Example</rptOwnerName></reportingOwner>
  <nonDerivativeTransaction>
    <transactionDate><value>2026-03-02</value></transactionDate>
    <transactionCode>P</transactionCode>
    <transactionShares><value>100</value></transactionShares>
    <transactionPricePerShare><value>50.00</value></transactionPricePerShare>
  </nonDerivativeTransaction>
</ownershipDocument>
"""
ENTITY = NORMAL.replace(
    '<ownershipDocument>',
    '<!DOCTYPE ownershipDocument [<!ENTITY who "Expanded Entity">]>\n<ownershipDocument>', 1,
).replace('Jane Example', '&who;')
MALFORMED = '<ownershipDocument><rptOwnerName>'


@pytest.fixture(params=[insider_parser_v2, insider_parser], ids=lambda p: p.__name__.rsplit('.', 1)[-1])
def parser(request):
    return request.param


def _parse(parser, xml):
    return parser.parse_form4_xml(xml, 'AAPL', '2026-03-03')


def test_normal_xml_is_parsed(parser):
    [row] = _parse(parser, NORMAL)
    assert (row['insider_name'], row['transaction_type'], row['dollar_value']) == ('Jane Example', 'BUY', 5000.0)


@pytest.mark.parametrize('xml', [MALFORMED, ENTITY], ids=['malformed', 'entity-declaration'])
def test_unsafe_or_malformed_xml_yields_no_transactions(parser, xml):
    assert _parse(parser, xml) == []


def test_bad_filings_do_not_stop_the_batch(parser, tmp_path, monkeypatch):
    documents = {'entity.xml': ENTITY, 'malformed.xml': MALFORMED, 'normal.xml': NORMAL}
    filings = tmp_path / 'filings.csv'
    pd.DataFrame([
        {'ticker': 'AAPL', 'filing_date': '2026-03-03', 'accession': '0000000000-26-000001', 'document': name}
        for name in documents
    ]).to_csv(filings, index=False)
    monkeypatch.chdir(tmp_path)  # parse_all_filings writes data/ relative to the working directory
    monkeypatch.setattr(parser, 'fetch_form4_xml', lambda url: documents[url.rsplit('/', 1)[-1]])
    monkeypatch.setattr(parser.time, 'sleep', lambda seconds: None)
    # Only v2 looks up CIKs; its built-in map already has AAPL, so skip the network lookup.
    monkeypatch.setattr(insider_parser_v2, 'resolve_universe', lambda tickers: ({}, []))

    df = parser.parse_all_filings(str(filings))

    assert df['insider_name'].tolist() == ['Jane Example']
