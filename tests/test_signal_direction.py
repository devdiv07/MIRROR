"""
Sign handling of the insider score. ADR 0001 §12, B1 / T2.

    magnitude = clip(Q - P, 0, 1)     Q: scorers with weight >= 0, P: penalties (weight < 0)
    signal    = +magnitude for BUY, -magnitude for SELL, 0.0 for anything else

The case rows are the ones in the ADR's Appendix A. The expected numbers follow from the formula
and the weights in config/scoring.yaml. They do not show that the score predicts anything.
"""
import itertools
import math
import shutil
import warnings
from pathlib import Path

import pandas as pd
import pytest

from src.pipeline import run_scoring_pipeline as pipeline
from src.pipeline.run_scoring_pipeline import direction_signal
from src.scoring import aggregator, cluster
from src.scoring.aggregator import aggregate, explain, load_config
from src.scoring.registry import SCORER_REGISTRY

CONFIG_PATH = Path(__file__).parent.parent / 'config' / 'scoring.yaml'
CONFIG = load_config(str(CONFIG_PATH))

BASE = dict(ticker='XYZ', date='2024-03-01', insider_name='A', title='Chief Executive Officer',
            market_cap=1e9, avg_30d_dollar_volume=1e7, is_company=False)
SMALL = dict(title='', market_cap=1e12, avg_30d_dollar_volume=1e10)
NAN = float('nan')
FLAGS = [True, False, None, NAN]
PCTS = [0.0, 0.01, 0.05, 0.25, 0.5, 0.75, 1.0]


@pytest.fixture(autouse=True)
def solo_cluster():
    """No cluster context, so cluster_score is its 0.10 baseline."""
    cluster.set_transactions_context(pd.DataFrame())
    yield
    cluster.set_transactions_context(pd.DataFrame())


def _row(kind, pct, dollars=5e6, plan=False, routine=False, **extra):
    return {**BASE, 'transaction_type': kind, 'pct_holdings_transacted': pct,
            'dollar_value': -dollars if kind == 'SELL' else dollars,
            'is_10b51_plan': plan, 'is_routine_insider': routine, **extra}


def _signal(row, config=CONFIG):
    """The expression in run_scoring_pipeline.main()."""
    return direction_signal(row['transaction_type'], aggregate(row, config))


def _with(**overrides):
    return {**CONFIG, **overrides}


# ── Appendix A ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('row, expected', [
    (_row('SELL', 0.50, plan=True, routine=True), -0.015),
    (_row('SELL', 0.50), -0.570),
    (_row('SELL', 1.00), -0.720),
    (_row('SELL', 0.05), -0.435),
    (_row('SELL', 0.01, dollars=1e3, plan=True, routine=True, **SMALL), 0.0),
    (_row('BUY', 0.50, plan=True, routine=True), 0.015),
], ids=['sell-50-plan-routine', 'sell-50', 'sell-100', 'sell-5', 'sell-tiny-plan-routine',
        'buy-50-plan-routine'])
def test_appendix_a_cases(row, expected):
    assert _signal(row) == pytest.approx(expected)


# ── properties ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('kind, sign', [('BUY', 1), ('SELL', -1)])
def test_larger_fraction_is_never_a_weaker_signal(kind, sign):
    for plan, routine in itertools.product(FLAGS, FLAGS):
        strength = [sign * _signal(_row(kind, p, plan=plan, routine=routine)) for p in PCTS]
        assert strength == sorted(strength), (plan, routine)
    # With no penalty there is no floor to hit, so the order is strict.
    strength = [sign * _signal(_row(kind, p)) for p in PCTS]
    assert all(a < b for a, b in zip(strength, strength[1:]))


@pytest.mark.parametrize('config', [CONFIG, _with(tenb_penalty={'weight': -1.0, 'enabled': True})],
                         ids=['default', 'heavy-penalty'])
@pytest.mark.parametrize('kind, sign', [('BUY', 1), ('SELL', -1)])
def test_penalties_never_flip_the_sign_or_add_strength(kind, sign, config):
    for pct, plan, routine, context in itertools.product(PCTS + [None, NAN], FLAGS, FLAGS, [{}, SMALL]):
        dollars = 1e3 if context else 5e6
        strength = sign * _signal(_row(kind, pct, dollars, plan, routine, **context), config)
        clean = sign * _signal(_row(kind, pct, dollars, **context), config)
        assert 0.0 <= strength <= clean, (pct, plan, routine, context)


def test_buy_and_sell_with_the_same_features_mirror_each_other():
    for pct, plan, routine in itertools.product(PCTS + [None, NAN], FLAGS, FLAGS):
        buy = _signal(_row('BUY', pct, plan=plan, routine=routine))
        assert _signal(_row('SELL', pct, plan=plan, routine=routine)) == -buy, (pct, plan, routine)


# ── rows that carry no signal ───────────────────────────────────────────────

@pytest.mark.parametrize('row', [
    _row('SELL', 0.5, is_company=True),
    _row('TAX_WITHHOLD', 0.5),
    _row(None, 0.5),
    {'transaction_type': 'SELL'},                     # nothing known: penalties outweigh the baseline
], ids=['entity', 'tax-withhold', 'no-type', 'all-missing'])
def test_zero_signal_rows(row):
    signal = _signal(row)
    assert signal == 0.0
    assert math.copysign(1.0, signal) == 1.0, 'negative zero would print as -0.000'


# ── custom configs and disabled scorers ─────────────────────────────────────

def test_disabled_penalty_does_not_shrink():
    config = _with(tenb_penalty={'weight': -0.25, 'enabled': False})
    assert _signal(_row('SELL', 0.5, plan=True), config) == _signal(_row('SELL', 0.5), config)


def test_disabled_conviction_leaves_direction_but_ignores_pct():
    config = _with(conviction_score={'weight': 0.30, 'enabled': False})
    small, large = (_signal(_row('SELL', p), config) for p in (0.05, 1.0))
    assert small == large == pytest.approx(-0.42)


# ── explain() ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('row', [
    _row('SELL', 0.5), _row('BUY', 0.5), _row('TAX_WITHHOLD', 0.5), _row('SELL', 0.5, is_company=True),
    _row('SELL', 0.01, dollars=1e3, plan=True, routine=True, **SMALL),
], ids=['sell', 'buy', 'tax-withhold', 'entity', 'floored'])
def test_explain_reports_the_pipeline_signal_and_its_magnitude(row):
    result = explain(row, CONFIG)
    assert result['final_signal'] == _signal(row)
    assert result['signal_magnitude'] == aggregate(row, CONFIG)
    total = sum(c['contribution'] for c in result['contributions'].values())
    assert result['signal_magnitude'] == pytest.approx(max(0.0, min(1.0, total)))


# ── scorer contract: [0, 1], see contributing.md ────────────────────────────

def test_registered_scorers_stay_in_range():
    for kind, pct, plan, routine in itertools.product(
            ['BUY', 'SELL', 'TAX_WITHHOLD', None], PCTS + [1.5, None, NAN], FLAGS, FLAGS):
        row = _row(kind, pct, plan=plan, routine=routine)
        for name, scorer in SCORER_REGISTRY.items():
            assert 0.0 <= scorer['fn'](row) <= 1.0, (name, row)


@pytest.fixture
def add_scorer(monkeypatch):
    monkeypatch.setattr(aggregator, '_warned_scorers', set(), raising=False)

    def add(name, value):
        monkeypatch.setitem(SCORER_REGISTRY, name, {'fn': lambda _row: value, 'weight': 0.10, 'enabled': True})
        return {name: {'weight': 0.10, 'enabled': True}}
    return add


@pytest.mark.parametrize('value, used', [(-0.5, 0.0), (5.0, 1.0), (math.inf, 1.0), (NAN, 0.0)],
                         ids=['negative', 'above-one', 'infinite', 'nan'])
def test_bad_scorer_value_is_contained_and_reported(add_scorer, value, used):
    config = _with(**add_scorer('bad_score', value))
    row = _row('SELL', 0.5)
    with pytest.warns(UserWarning, match='bad_score'):
        magnitude = aggregate(row, config)
    assert magnitude == pytest.approx(aggregate(row, CONFIG) + 0.10 * used)
    assert explain(row, config)['contributions']['bad_score']['raw_score'] == used


def test_bad_scorer_warns_once_per_name_not_per_row(add_scorer):
    config = _with(**add_scorer('bad_a', NAN), **add_scorer('bad_b', -1.0))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        for pct in PCTS:
            aggregate(_row('SELL', pct), config)
            explain(_row('BUY', pct), config)
    messages = [str(w.message) for w in caught]
    assert [sum(name in m for m in messages) for name in ('bad_a', 'bad_b')] == [1, 1]


def test_good_scorers_do_not_warn(add_scorer):
    config = _with(**add_scorer('edge_low', 0.0), **add_scorer('edge_high', 1.0))
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        aggregate(_row('SELL', 0.5), config)


# ── the pipeline itself ─────────────────────────────────────────────────────

def test_pipeline_output_file(tmp_path, monkeypatch):
    """main() on three cached rows, offline: direction is applied once in the file it writes."""
    for folder in ('data', 'results', 'config'):
        (tmp_path / folder).mkdir()
    shutil.copy(CONFIG_PATH, tmp_path / 'config' / 'scoring.yaml')
    common = dict(ticker='XYZ', date='2024-03-01', filing_date='2024-03-04', title='Chief Executive Officer',
                  price=50.0, shares_owned_prior_to_transaction=None, is_derivative=False,
                  is_company=False, is_10b51_raw=0, footnotes='')
    pd.DataFrame([
        dict(common, insider_name='A', transaction_type='SELL', shares=100000, dollar_value=-5e6,
             shares_owned_after_transaction=0),            # 100% of holdings
        dict(common, insider_name='B', transaction_type='SELL', shares=100000, dollar_value=-5e6,
             shares_owned_after_transaction=1900000),      # 5% of holdings
        dict(common, insider_name='C', transaction_type='TAX_WITHHOLD', shares=100000, dollar_value=0.0,
             shares_owned_after_transaction=100000),
    ]).to_csv(tmp_path / 'data' / 'insider_transactions.csv', index=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pipeline, 'enrich_market_context',
                        lambda df: df.assign(market_cap=1e9, avg_30d_dollar_volume=1e7))

    pipeline.main()

    out = pd.read_csv(tmp_path / 'results' / 'insider_signals_phase2.csv').set_index('insider_name')
    signal = out['conviction_signal']
    assert signal['A'] < signal['B'] < 0
    assert signal['C'] == 0.0
