#!/usr/bin/env python3
"""
MIRROR - Phase 2 Scoring Pipeline
Runs enrichment and scoring on cached transaction data
"""
import argparse
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.enrichment.enrich_ownership import enrich_ownership
from src.enrichment.enrich_market_context import enrich_market_context
from src.enrichment.enrich_tenb51 import enrich_tenb51
from src.sources.historical_market_context import SqliteMarketData
from src.scoring.aggregator import aggregate, direction_signal, explain, load_config
from src.scoring import cluster  # triggers @register_scorer decorators


def main(*, market_provider=None, calendars=None):
    print("=" * 80)
    print("MIRROR - Phase 2 Insider Signal Pipeline")
    print(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 80)

    # Load cached transaction data
    print("\n[1/6] Loading cached transaction data...")
    df = pd.read_csv('data/insider_transactions.csv', dtype={'issuer_cik': 'string'})
    print(f"  Loaded {len(df)} transactions across {df['ticker'].nunique()} tickers")

    # Enrich ownership context
    print("\n[2/6] Enriching ownership fields...")
    df = enrich_ownership(df)
    print("  Added: shares_owned_before, pct_holdings_transacted")

    # Enrich market context (market cap, ADV)
    print("\n[3/6] Enriching market context (market cap, 30d ADV)...")
    if market_provider is None:
        df = enrich_market_context(df)
    else:
        df = enrich_market_context(df, provider=market_provider, calendars=calendars)
    print("  Added: market_cap, avg_30d_dollar_volume")

    # Enrich 10b5-1 plan detection
    print("\n[4/6] Detecting 10b5-1 plan trades...")
    df = enrich_tenb51(df)
    print("  Added: is_10b51_plan")

    # Set up cluster context for batch scoring
    print("\n[5/6] Setting cluster context...")
    cluster.set_transactions_context(df)
    print("  Cluster detector ready")

    # Load config and score
    print("\n[6/6] Scoring transactions...")
    config = load_config('config/scoring.yaml')
    print(f"  Loaded {len(config)} scorers from config")
    enabled = [s for s, c in config.items() if c['enabled']]
    print(f"  Enabled scorers: {', '.join(enabled)}")

    # Apply aggregator to each row
    df['signal_magnitude'] = df.apply(lambda row: aggregate(row, config), axis=1)

    # Apply transaction direction: BUY = +, SELL = -. TAX_WITHHOLD (code F)
    # is not an open-market trade and gets 0.0, not a negated magnitude.
    df['conviction_signal'] = df.apply(
        lambda row: direction_signal(row['transaction_type'], row['signal_magnitude']),
        axis=1
    )
    n_tax = int((df['transaction_type'] == 'TAX_WITHHOLD').sum())

    print(f"\n  Scored {len(df)} transactions ({n_tax} TAX_WITHHOLD rows set to 0.0)")

    # Display top signals
    print("\n" + "=" * 80)
    print("TOP INSIDER SIGNALS (by conviction)")
    print("=" * 80)

    # Sort by abs conviction (descending)
    df['abs_signal'] = df['conviction_signal'].abs()
    df_sorted = df.sort_values('abs_signal', ascending=False)

    # Show top 15 BUYs and SELLs
    buys = df_sorted[df_sorted['conviction_signal'] > 0].head(10)
    sells = df_sorted[df_sorted['conviction_signal'] < 0].head(10)

    print("\n--- TOP BULLISH SIGNALS (Insider Buying) ---")
    for idx, (i, row) in enumerate(buys.iterrows(), 1):
        print(f"\n{idx}. {row['ticker']:6} | {row['insider_name']:30} | {row['title']:40}")
        print(f"   Date: {row['date']:10} | Transaction: {row['transaction_type']:4} | Shares: {row['shares']:15,.0f}")
        print(f"   Dollar Value: ${row['dollar_value']:20,.2f}")
        print(f"   Conviction Signal: +{row['conviction_signal']:.3f}")

        # Show detailed breakdown
        breakdown = explain(row, config)
        print("   Breakdown (magnitude, before direction):")
        for scorer_name, details in breakdown['contributions'].items():
            if details['raw_score'] != 0:
                print(f"      {scorer_name:20} raw={details['raw_score']:6.3f} × weight={details['weight']:6.2f} = {details['contribution']:6.3f}")

    print("\n--- TOP BEARISH SIGNALS (Insider Selling) ---")
    for idx, (i, row) in enumerate(sells.iterrows(), 1):
        print(f"\n{idx}. {row['ticker']:6} | {row['insider_name']:30} | {row['title']:40}")
        print(f"   Date: {row['date']:10} | Transaction: {row['transaction_type']:4} | Shares: {row['shares']:15,.0f}")
        print(f"   Dollar Value: ${row['dollar_value']:20,.2f}")
        print(f"   Conviction Signal: {row['conviction_signal']:.3f}")

        # Show detailed breakdown
        breakdown = explain(row, config)
        print("   Breakdown (magnitude, before direction):")
        for scorer_name, details in breakdown['contributions'].items():
            if details['raw_score'] != 0:
                print(f"      {scorer_name:20} raw={details['raw_score']:6.3f} × weight={details['weight']:6.2f} = {details['contribution']:6.3f}")

    # Save detailed results
    output_file = Path('results/insider_signals_phase2.csv')
    df_output = df[[
        'ticker', 'date', 'filing_date', 'insider_name', 'title',
        'transaction_type', 'shares', 'price', 'dollar_value',
        'pct_holdings_transacted', 'market_cap', 'avg_30d_dollar_volume',
        'is_10b51_plan', 'conviction_signal'
    ]].copy()
    df_output = df_output.sort_values('conviction_signal', key=abs, ascending=False)
    output_file.parent.mkdir(exist_ok=True)
    df_output.to_csv(output_file, index=False)
    print(f"\n[DONE] Detailed results saved to {output_file}")

    # Summary stats
    print("\n" + "=" * 80)
    print("SUMMARY STATISTICS")
    print("=" * 80)
    print(f"Total transactions scored: {len(df)}")
    print(f"Strong bullish signals (>+0.50): {len(df[df['conviction_signal'] > 0.50])}")
    print(f"Moderate bullish signals (0.30-0.50): {len(df[(df['conviction_signal'] > 0.30) & (df['conviction_signal'] <= 0.50)])}")
    print(f"Moderate bearish signals (-0.50 to -0.30): {len(df[(df['conviction_signal'] < -0.30) & (df['conviction_signal'] >= -0.50)])}")
    print(f"Strong bearish signals (<-0.50): {len(df[df['conviction_signal'] < -0.50])}")
    directional = df.loc[df['transaction_type'].isin(['BUY', 'SELL']), 'conviction_signal']
    print(f"TAX_WITHHOLD rows (not scored): {n_tax}")
    print(f"Mean conviction signal (BUY/SELL): {directional.mean():.3f}")
    print(f"Std dev (BUY/SELL): {directional.std():.3f}")

    print("\n" + "=" * 80)
    print(f"Pipeline complete! {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 80)

def _command_line():
    parser = argparse.ArgumentParser(description='Score the cached Form 4 transactions.')
    parser.add_argument('--market-db', type=Path, help='Read-only MIRROR price archive')
    parser.add_argument('--market-class', action='append', default=[], metavar='SECURITY_KEY=FORM4_TITLE',
                        help='Verified listing-to-Form 4 class match. Repeat for each listing.')
    args = parser.parse_args()
    titles = {}
    for item in args.market_class:
        key, _, title = item.partition('=')
        key, title = key.strip(), title.strip()
        if not key or not title or key in titles:
            parser.error('--market-class needs a unique SECURITY_KEY=FORM4_TITLE')
        titles[key] = title
    if args.market_db is None:
        if titles:
            parser.error('--market-class requires --market-db')
        main()
        return
    if not titles:
        parser.error('--market-db requires at least one verified --market-class mapping')

    def reject_archive(error):
        parser.error(f'--market-db {args.market_db} is not a readable MIRROR price archive: {error}')

    try:
        conn = sqlite3.connect(args.market_db.resolve().as_uri() + '?mode=ro', uri=True)
    except sqlite3.Error as error:
        reject_archive(error)
    with closing(conn):
        conn.row_factory = sqlite3.Row
        provider = SqliteMarketData(conn, titles)
        try:
            conn.execute('BEGIN')
            provider.check_tables()
        except sqlite3.Error as error:
            reject_archive(error)
        main(market_provider=provider)


if __name__ == "__main__":
    _command_line()
