"""
Tests for Fix 5: same-day SELL cluster discount.
Run from insider_signal_phase1/ directory.
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date

import pandas as pd
import pytest
from src.scoring.cluster import set_transactions_context, score_cluster


def _make_df(rows):
    """Helper: create a DataFrame with the columns the cluster scorer needs."""
    return pd.DataFrame(
        rows, columns=['ticker', 'transaction_type', 'date', 'insider_name', 'filing_date']
    )


# ── Same-day SELL discount tests ──────────────────────────────────────────────

def test_same_day_sell_cluster_discounted():
    """5 insiders all selling on the same date → score < 1.00 (discounted)."""
    same_day_df = _make_df([
        {'ticker': 'JPM', 'transaction_type': 'SELL', 'date': '2026-01-10',
         'insider_name': f'Insider{i}', 'filing_date': '2026-01-12' if i == 0 else '2026-01-11'}
        for i in range(5)
    ])
    set_transactions_context(same_day_df)
    row = same_day_df.iloc[0].to_dict()
    score = score_cluster(row)
    assert score < 1.00, f"Same-day sell cluster of 5 should be < 1.00, got {score}"
    assert abs(score - 0.50) < 1e-9, f"Expected 1.00 * 0.5 = 0.50, got {score}"
    print(f"  PASS: same-day SELL cluster of 5 discounted → score={score}")


def test_same_day_sell_cluster_of_2_not_discounted():
    """Only 2 insiders on same day → threshold not reached, no discount."""
    same_day_df = _make_df([
        {'ticker': 'JPM', 'transaction_type': 'SELL', 'date': '2026-01-10',
         'insider_name': 'InsiderA', 'filing_date': '2026-01-12'},
        {'ticker': 'JPM', 'transaction_type': 'SELL', 'date': '2026-01-10',
         'insider_name': 'InsiderB', 'filing_date': '2026-01-11'},
    ])
    set_transactions_context(same_day_df)
    row = same_day_df.iloc[0].to_dict()
    score = score_cluster(row)
    assert score == 0.40, f"2-insider cluster should score 0.40, got {score}"
    print(f"  PASS: 2-insider same-day SELL not discounted → score={score}")


def test_multi_day_sell_cluster_not_discounted():
    """5 insiders selling across 5 different dates → full score, no discount."""
    multi_day_df = _make_df([
        {'ticker': 'JPM', 'transaction_type': 'SELL', 'date': f'2026-01-{10+i:02d}',
         'insider_name': f'Insider{i}', 'filing_date': '2026-01-16' if i == 0 else '2026-01-15'}
        for i in range(5)
    ])
    set_transactions_context(multi_day_df)
    row = multi_day_df.iloc[0].to_dict()
    score = score_cluster(row)
    assert score == 1.00, f"Multi-day sell cluster of 5 should score 1.00, got {score}"
    print(f"  PASS: multi-day SELL cluster of 5 not discounted → score={score}")


def test_same_day_buy_cluster_not_discounted():
    """5 insiders buying on the same date → BUY clusters are NOT discounted."""
    same_day_df = _make_df([
        {'ticker': 'AAPL', 'transaction_type': 'BUY', 'date': '2026-01-10',
         'insider_name': f'Insider{i}', 'filing_date': '2026-01-12' if i == 0 else '2026-01-11'}
        for i in range(5)
    ])
    set_transactions_context(same_day_df)
    row = same_day_df.iloc[0].to_dict()
    score = score_cluster(row)
    assert score == 1.00, f"Same-day BUY cluster should NOT be discounted, got {score}"
    print(f"  PASS: same-day BUY cluster of 5 not discounted → score={score}")


def test_sell_cluster_3_insiders_same_day_discounted():
    """Exactly 3 insiders on the same day → threshold triggers 0.5x discount."""
    same_day_df = _make_df([
        {'ticker': 'TSLA', 'transaction_type': 'SELL', 'date': '2026-03-01',
         'insider_name': f'Insider{i}', 'filing_date': '2026-03-03' if i == 0 else '2026-03-02'}
        for i in range(3)
    ])
    set_transactions_context(same_day_df)
    row = same_day_df.iloc[0].to_dict()
    score = score_cluster(row)
    # 3 insiders → base=0.65, same_day_count=3 → 0.65 * 0.5 = 0.325
    assert abs(score - 0.325) < 1e-9, f"Expected 0.325, got {score}"
    print(f"  PASS: 3-insider same-day SELL discounted → score={score}")


@pytest.fixture
def scored_buy():
    return dict(ticker='XYZ', transaction_type='BUY', date='2024-03-01',
                filing_date='2024-03-01', insider_name='A')


def test_adr_fixture_excludes_later_disclosures(scored_buy):
    b = dict(scored_buy, date='2024-03-08', filing_date='2024-03-08', insider_name='B')
    c = dict(scored_buy, date='2024-03-10', filing_date='2024-03-10', insider_name='C')
    set_transactions_context(_make_df([scored_buy, b, c]))
    assert score_cluster(scored_buy) == 0.10


def test_earlier_trade_filed_later_is_excluded(scored_buy):
    late = dict(scored_buy, date='2024-02-28', filing_date='2024-03-04', insider_name='B')
    set_transactions_context(_make_df([scored_buy, late]))
    assert score_cluster(scored_buy) == 0.10


@pytest.mark.parametrize('transaction_type', ['BUY', 'SELL'])
def test_future_disclosures_and_row_order_leave_score_unchanged(scored_buy, transaction_type):
    scored = dict(scored_buy, filing_date='2024-03-04', transaction_type=transaction_type)
    earlier = dict(scored, filing_date=date(2024, 3, 2), insider_name='B')
    future = dict(scored, filing_date='2024-03-05', insider_name='C')
    set_transactions_context(_make_df([scored, earlier]))
    before = score_cluster(scored)
    assert before == 0.40
    for rows in ([scored, earlier, future], [future, earlier, scored]):
        set_transactions_context(_make_df(rows))
        assert score_cluster(scored) == before


@pytest.mark.parametrize('bad_date', [None, '', '2024-02-30', 'invalid', pd.NaT])
def test_invalid_scored_filing_date_returns_solo(scored_buy, bad_date):
    earlier = dict(scored_buy, date='2024-02-28', filing_date='2024-02-29', insider_name='B')
    set_transactions_context(_make_df([scored_buy, earlier]))
    assert score_cluster(dict(scored_buy, filing_date=bad_date)) == 0.10


@pytest.mark.parametrize('bad_date', [None, '', '2024-02-30', 'invalid', pd.NaT])
def test_invalid_peer_filing_date_is_excluded(scored_buy, bad_date):
    peer = dict(scored_buy, date='2024-02-28', filing_date=bad_date, insider_name='B')
    set_transactions_context(_make_df([scored_buy, peer]))
    assert score_cluster(scored_buy) == 0.10


def test_missing_filing_date_field_or_column_returns_solo(scored_buy):
    earlier = dict(scored_buy, date='2024-02-28', filing_date='2024-02-29', insider_name='B')
    transactions = _make_df([scored_buy, earlier])
    set_transactions_context(transactions)
    row = {key: value for key, value in scored_buy.items() if key != 'filing_date'}
    assert score_cluster(row) == 0.10
    set_transactions_context(transactions.drop(columns='filing_date'))
    assert score_cluster(scored_buy) == 0.10


def test_same_calendar_day_filings_do_not_join_a_cluster(scored_buy):
    scored = dict(scored_buy, filing_date=pd.Timestamp('2024-03-01 15:00'))
    same_day = dict(scored_buy, insider_name='B')
    set_transactions_context(_make_df([same_day, scored]))
    assert score_cluster(scored) == 0.10


def test_future_filing_cannot_trigger_same_day_sell_discount(scored_buy):
    scored = dict(scored_buy, transaction_type='SELL', filing_date='2024-03-04')
    same_day = dict(scored, filing_date='2024-03-02', insider_name='B')
    other_day = dict(scored, date='2024-02-28', filing_date='2024-03-02', insider_name='C')
    future = dict(scored, filing_date='2024-03-05', insider_name='D')
    set_transactions_context(_make_df([scored, same_day, other_day, future]))
    assert score_cluster(scored) == 0.65


def test_sell_discount_counts_scored_insider_even_without_context_row(scored_buy):
    scored = dict(scored_buy, transaction_type='SELL', filing_date='2024-03-04')
    b = dict(scored, filing_date='2024-03-02', insider_name='B')
    c = dict(scored, filing_date='2024-03-03', insider_name='C')
    set_transactions_context(_make_df([b, c]))
    assert score_cluster(scored) == pytest.approx(0.325)


def test_duplicate_sell_filings_count_each_insider_once(scored_buy):
    scored = dict(scored_buy, transaction_type='SELL', filing_date='2024-03-04')
    same_insider = dict(scored, filing_date='2024-03-02')
    peer = dict(scored, filing_date='2024-03-03', insider_name='B')
    set_transactions_context(_make_df([scored, same_insider, same_insider, peer, peer]))
    assert score_cluster(scored) == 0.40


def test_cluster_preserves_ticker_direction_and_window(scored_buy):
    at_window_edge = dict(scored_buy, date='2024-02-20', filing_date='2024-02-28', insider_name='B')
    outside_window = dict(at_window_edge, date='2024-02-19', insider_name='C')
    other_ticker = dict(at_window_edge, ticker='OTHER', insider_name='D')
    other_direction = dict(at_window_edge, transaction_type='SELL', insider_name='E')
    set_transactions_context(_make_df([
        scored_buy, at_window_edge, outside_window, other_ticker, other_direction,
    ]))
    assert score_cluster(scored_buy) == 0.40


def test_installing_context_does_not_mutate_input(scored_buy):
    transactions = _make_df([scored_buy])
    original = transactions.copy(deep=True)
    set_transactions_context(transactions)
    pd.testing.assert_frame_equal(transactions, original)


def test_replacing_context_discards_previous_disclosures(scored_buy):
    earlier = dict(scored_buy, date='2024-02-28', filing_date='2024-02-29', insider_name='B')
    set_transactions_context(_make_df([scored_buy, earlier]))
    assert score_cluster(scored_buy) == 0.40
    set_transactions_context(_make_df([scored_buy]))
    assert score_cluster(scored_buy) == 0.10


if __name__ == '__main__':
    print("=" * 60)
    print("FIX 5: CLUSTER SAME-DAY SELL DISCOUNT TESTS")
    print("=" * 60)
    tests = [
        test_same_day_sell_cluster_discounted,
        test_same_day_sell_cluster_of_2_not_discounted,
        test_multi_day_sell_cluster_not_discounted,
        test_same_day_buy_cluster_not_discounted,
        test_sell_cluster_3_insiders_same_day_discounted,
    ]
    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"  FAIL: {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"  ERROR: {t.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print()
    print(f"Results: {passed} passed, {failed} failed")
