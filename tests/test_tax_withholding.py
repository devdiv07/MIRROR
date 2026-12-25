"""
Form 4 code F (shares withheld to pay tax or an exercise price) is not an
open-market sale. ADR 0001 §12, B4 / T1.

Fixture: tests/fixtures/form4/tax_withholding_and_sale.xml, a synthetic Form 4
with one F row (1,200 shares at $50) and one S row (3,000 shares at $51),
starting from 20,000 shares held.
"""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.enrichment.enrich_ownership import enrich_ownership
from src.parsers import insider_parser, insider_parser_v2
from src.pipeline.run_scoring_pipeline import direction_signal
from src.scoring import cluster
from src.scoring.aggregator import DEFAULT_CONFIG, aggregate
from src.scoring.conviction import score_conviction

FIXTURE = Path(__file__).parent / 'fixtures' / 'form4' / 'tax_withholding_and_sale.xml'
PARSERS = [insider_parser_v2, insider_parser]


def _parse(parser, xml=None):
    xml = FIXTURE.read_text(encoding='utf-8') if xml is None else xml
    rows = parser.parse_form4_xml(xml, 'XMPL', '2026-03-03')
    return {r['transaction_code']: r for r in rows}


def _purchase_xml():
    """The fixture with its S row recoded as an open-market purchase (P) and its F row dropped."""
    xml = FIXTURE.read_text(encoding='utf-8')
    start = xml.index('<nonDerivativeTransaction>')
    end = xml.index('</nonDerivativeTransaction>') + len('</nonDerivativeTransaction>')
    xml = xml[:start] + xml[end:]
    return xml.replace('<transactionCode>S</transactionCode>', '<transactionCode>P</transactionCode>')


@pytest.fixture
def clean_cluster_context():
    yield
    cluster.set_transactions_context(pd.DataFrame())


# ── parsers ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('parser', PARSERS, ids=lambda p: p.__name__.rsplit('.', 1)[-1])
def test_sale_is_sell_with_negative_dollar_value(parser):
    s = _parse(parser)['S']
    assert s['transaction_type'] == 'SELL'
    assert s['dollar_value'] == pytest.approx(-3000 * 51.00)


@pytest.mark.parametrize('parser', PARSERS, ids=lambda p: p.__name__.rsplit('.', 1)[-1])
def test_tax_withholding_is_its_own_type_not_sell(parser):
    rows = _parse(parser)
    assert set(rows) == {'F', 'S'}, 'the F row must still be parsed, not dropped'
    f = rows['F']
    assert f['transaction_type'] == 'TAX_WITHHOLD'
    assert f['transaction_type'] != 'SELL'
    # No cash reached the insider, so the row adds nothing to a net-dollar sum.
    assert f['dollar_value'] == 0.0
    assert f['shares'] == 1200
    assert f['price'] == 50.00


@pytest.mark.parametrize('parser', PARSERS, ids=lambda p: p.__name__.rsplit('.', 1)[-1])
def test_purchase_is_still_buy(parser):
    p = _parse(parser, _purchase_xml())['P']
    assert p['transaction_type'] == 'BUY'
    assert p['dollar_value'] == pytest.approx(3000 * 51.00)


def test_legacy_net_signal_ignores_tax_withholding():
    """insider_parser.net_insider_signal_per_ticker sums dollar_value; a large F alone is neutral."""
    big_f = FIXTURE.read_text(encoding='utf-8').replace('<value>1200</value>', '<value>100000</value>')
    f = _parse(insider_parser, big_f)['F']   # 100,000 shares x $50 = $5M withheld
    f['date'] = date.today().isoformat()     # inside the function's 30-day window
    signal, _ = insider_parser.net_insider_signal_per_ticker(pd.DataFrame([f]))['XMPL']
    assert signal == 0.0


# ── scoring ──────────────────────────────────────────────────────────────────

def _enriched_rows():
    df = enrich_ownership(pd.DataFrame(list(_parse(insider_parser_v2).values())))
    return {r['transaction_code']: r for r in df.to_dict('records')}


def test_tax_withholding_still_reduces_shares_held():
    rows = _enriched_rows()
    assert rows['F']['shares_owned_before_transaction'] == 20000
    assert rows['S']['shares_owned_before_transaction'] == 18800


def test_tax_withholding_gets_no_signal():
    f = _enriched_rows()['F']
    assert score_conviction(f) == 0.0
    # The other scorers are unsigned, so the aggregate magnitude of an F row is
    # still positive. The pipeline must not turn it into a bearish signal.
    magnitude = aggregate(f, DEFAULT_CONFIG)
    assert magnitude > 0
    assert direction_signal('TAX_WITHHOLD', magnitude) == 0.0


def test_direction_signal_keeps_buy_and_sell():
    assert direction_signal('BUY', 0.4) == 0.4
    assert direction_signal('SELL', 0.4) == -0.4
    assert direction_signal('TAX_WITHHOLD', 0.4) == 0.0
    assert direction_signal(None, 0.4) == 0.0


def test_tax_withholding_not_counted_in_sell_cluster(clean_cluster_context):
    """An already disclosed F on the same trade date stays outside the SELL cluster."""
    rows = _parse(insider_parser_v2)
    sale = dict(rows['S'], filing_date='2026-03-04')
    other_withholding = dict(rows['F'], insider_name='Roe Richard')
    cluster.set_transactions_context(pd.DataFrame([sale, other_withholding]))
    assert cluster.score_cluster(sale) == 0.10  # solo, no cluster bonus
    other_sale = dict(other_withholding, transaction_type='SELL')
    cluster.set_transactions_context(pd.DataFrame([sale, other_sale]))
    assert cluster.score_cluster(sale) == 0.40
