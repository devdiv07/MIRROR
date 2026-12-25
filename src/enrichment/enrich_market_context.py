"""Transaction-date market context using only data visible at the filing cutoff."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
from numbers import Real
from statistics import mean
from zoneinfo import ZoneInfo

import pandas as pd

from src.core.calendar import CalendarNotCovered, ExchangeCalendar, Session, load_calendars
from src.sources.historical_market_context import (
    CompanyShares, DailyBar, MarketDataProvider, MarketSecurity, normalize_cik,
)


_ADV_SESSIONS = 30
_NO_CONTEXT = (None, None)


def _date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
        return parsed if value == parsed.isoformat() else None
    except ValueError:
        return None


def _utc(value: object) -> datetime | None:
    if isinstance(value, datetime) and not pd.isna(value):
        try:
            if value.utcoffset() is not None:
                return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def _cutoff(trade: date, filing: date, public_at: object,
            eastern: ZoneInfo) -> datetime | None:
    if trade > filing:
        return None
    if pd.isna(public_at) or public_at == '':
        start = datetime.combine(filing, time.min, tzinfo=eastern)
        return start.astimezone(timezone.utc) - timedelta(microseconds=1)
    if not isinstance(public_at, str) or 'T' not in public_at:
        return None
    try:
        actual = _utc(datetime.fromisoformat(public_at))
        if actual is not None and actual.astimezone(eastern).date() >= filing:
            return actual
    except (ValueError, OverflowError):
        pass
    return None


def _prior_sessions(calendar: ExchangeCalendar, day: date) -> list[Session]:
    prior = []
    try:
        for _ in range(_ADV_SESSIONS):
            session = calendar.previous_session(day)
            prior.append(session)
            day = session.day
    except CalendarNotCovered:
        return []
    return list(reversed(prior))


def _number(value: object, *, allow_zero: bool = False) -> float | None:
    if not isinstance(value, Real) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if isfinite(number) and (number > 0 or (allow_zero and number == 0)):
        return number
    return None


def _valid_close(bar: DailyBar | None, security: MarketSecurity,
                 session: Session, cutoff: datetime) -> float | None:
    if (bar is None or getattr(bar, 'session_date', None) != session.day
            or getattr(bar, 'security_id', None) != security.security_id
            or getattr(bar, 'currency', None) != security.currency
            or getattr(bar, 'basis', None) != 'raw'):
        return None
    closed = session.close_utc()
    available = _utc(getattr(bar, 'available_at', None))
    imported = _utc(getattr(bar, 'imported_at', None))
    snapshot = getattr(bar, 'snapshot_at', None)
    snapshot_at = available if snapshot is None else _utc(snapshot)
    if (closed and snapshot_at and available and imported
            and closed <= snapshot_at <= available <= imported <= cutoff):
        return _number(getattr(bar, 'close', None))
    return None


def _share_count(fact: CompanyShares | None, security: MarketSecurity,
                 session: Session, cutoff: datetime) -> float | None:
    if (fact is None or getattr(fact, 'observation_date', None) != session.day
            or getattr(fact, 'security_id', None) != security.security_id
            or getattr(fact, 'issuer_cik', None) != security.issuer_cik
            or getattr(fact, 'whole_company_on_this_line', None) is not True
            or getattr(fact, 'basis', None) != 'raw'):
        return None
    available = _utc(getattr(fact, 'available_at', None))
    seen = _utc(getattr(fact, 'first_seen_at', None))
    if available and seen and available <= seen <= cutoff and available.astimezone(session.tz).date() >= session.day:
        return _number(getattr(fact, 'shares', None))
    return None


def _adv(bars: Mapping[date, DailyBar], security: MarketSecurity,
         prior: list[Session], cutoff: datetime) -> float | None:
    if len(prior) != _ADV_SESSIONS:
        return None
    daily = []
    for session in prior:
        bar = bars.get(session.day)
        close = _valid_close(bar, security, session, cutoff)
        volume = _number(getattr(bar, 'volume', None), allow_zero=True)
        if close is None or volume is None:
            return None
        dollars = close * volume
        if not isfinite(dollars):
            return None
        daily.append(dollars)
    return mean(daily)


def _calculate(provider: MarketDataProvider, security: MarketSecurity, calendar: ExchangeCalendar,
               day: date, cutoff: datetime) -> tuple[float | None, float | None]:
    try:
        session = calendar.session(day)
    except CalendarNotCovered:
        return _NO_CONTEXT
    prior = _prior_sessions(calendar, day)
    close_at = session.close_utc() if session else None
    day_has_closed = close_at is not None and close_at <= cutoff
    days = tuple(s.day for s in prior) + ((day,) if day_has_closed else ())
    if not days:
        return _NO_CONTEXT

    try:
        bars = provider.daily_bars(security, days, cutoff)
    except Exception:
        return _NO_CONTEXT
    if not isinstance(bars, Mapping):
        return _NO_CONTEXT

    adv = _adv(bars, security, prior, cutoff)
    close = _valid_close(bars.get(day), security, session, cutoff) if day_has_closed else None
    if close is None:
        return None, adv
    try:
        fact = provider.company_shares(security, day, cutoff)
    except Exception:
        return None, adv
    shares = _share_count(fact, security, session, cutoff)
    return _number(close * shares) if shares is not None else None, adv


def _row_contexts(df: pd.DataFrame, provider: MarketDataProvider,
                  calendars: Mapping[str, ExchangeCalendar]) -> list[tuple[float | None, float | None]]:
    eastern = ZoneInfo('America/New_York')
    identities = {}
    contexts = {}
    results = []
    for row in df.to_dict('records'):
        day, filing = _date(row.get('date')), _date(row.get('filing_date'))
        symbol, title = row.get('form4_symbol'), row.get('security_title')
        cik = normalize_cik(row.get('issuer_cik'))
        date_source = row.get('transaction_date_source')
        if (not isinstance(date_source, str) or date_source != 'form4_xml' or day is None or filing is None
                or not isinstance(symbol, str) or not symbol.strip()
                or not isinstance(title, str) or not title.strip() or cik is None
                or str(row.get('is_derivative')).lower() == 'true'):
            results.append(_NO_CONTEXT)
            continue

        cutoff = _cutoff(day, filing, row.get('filing_public_at'), eastern)
        if cutoff is None:
            results.append(_NO_CONTEXT)
            continue
        identity_key = (symbol.strip().upper(), cik, title.strip(), day)
        if identity_key not in identities:
            try:
                identities[identity_key] = provider.resolve_security(*identity_key)
            except Exception:
                identities[identity_key] = None
        security = identities[identity_key]
        calendar = calendars.get(getattr(security, 'exchange', None))
        if (calendar is None or getattr(security, 'issuer_cik', None) != cik
                or getattr(security, 'currency', None) != calendar.currency or calendar.currency != 'USD'):
            results.append(_NO_CONTEXT)
            continue

        key = (security.security_id, security.exchange, cik, day, cutoff)
        if key not in contexts:
            contexts[key] = _calculate(provider, security, calendar, day, cutoff)
        results.append(contexts[key])
    return results


def enrich_market_context(transactions_df: pd.DataFrame, *, provider: MarketDataProvider | None = None,
                          calendars: Mapping[str, ExchangeCalendar] | None = None) -> pd.DataFrame:
    """Add market_cap and avg_30d_dollar_volume; each unavailable field is missing.

    A configured provider resolves the dated Form 4 listing and supplies raw
    daily bars and verified transaction-date company share observations.
    The default path performs no lookup. Legacy rows without explicit Form 4
    date provenance are ineligible, including rows with unequal dates.
    """
    df = transactions_df.copy()
    results = [_NO_CONTEXT] * len(df)
    if provider is not None and not df.empty:
        results = _row_contexts(df, provider, load_calendars() if calendars is None else calendars)
    df['market_cap'] = [cap for cap, _ in results]
    df['avg_30d_dollar_volume'] = [adv for _, adv in results]
    cap_rows = df['market_cap'].notna().sum()
    adv_rows = df['avg_30d_dollar_volume'].notna().sum()
    print(f'  Market cap coverage: {cap_rows}/{len(df)}')
    print(f'  ADV coverage: {adv_rows}/{len(df)}')
    if cap_rows < len(df) or adv_rows < len(df):
        print('  Incomplete market context. Missing fields contribute zero points to the research score.')
    return df
