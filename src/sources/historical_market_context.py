"""Read historical market observations for the Phase 2 research pipeline."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit

from src.store import db


@dataclass(frozen=True)
class MarketSecurity:
    security_id: int
    issuer_cik: str
    exchange: str
    currency: str


@dataclass(frozen=True)
class DailyBar:
    security_id: int
    session_date: date
    close: float
    volume: float | None
    available_at: datetime
    imported_at: datetime
    currency: str
    basis: str
    snapshot_at: datetime | None = None


@dataclass(frozen=True)
class CompanyShares:
    security_id: int
    issuer_cik: str
    observation_date: date
    shares: float
    available_at: datetime
    first_seen_at: datetime
    whole_company_on_this_line: bool
    basis: str


class MarketDataProvider(Protocol):
    """Resolve a verified dated class and return observations visible by a UTC cutoff."""

    def resolve_security(self, symbol: str, issuer_cik: str, security_title: str,
                         on: date) -> MarketSecurity | None: ...

    def daily_bars(self, security: MarketSecurity, days: tuple[date, ...],
                   cutoff: datetime) -> Mapping[date, DailyBar]: ...

    def company_shares(self, security: MarketSecurity, on: date,
                       cutoff: datetime) -> CompanyShares | None: ...


def normalize_cik(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value) and int(value):
        return value.zfill(10)
    return None


class SqliteMarketData:
    """Read existing MIRROR price imports and explicitly matched Form 4 share classes.

    The caller attests that the selected imports follow the raw-bar CSV contract
    and that each mapped Form 4 title identifies the named listing. This store
    contains no verified company shares observations.
    """

    def __init__(self, conn: sqlite3.Connection, security_titles: Mapping[str, str]):
        self.conn = conn
        self.security_titles = security_titles

    def check_tables(self) -> None:
        """Raise sqlite3.Error if the queries below cannot run on this archive."""
        self.resolve_security('', '', '', date.min)
        db.price_bars_as_of(self.conn, -1, '')

    def resolve_security(self, symbol: str, issuer_cik: str, security_title: str,
                         on: date) -> MarketSecurity | None:
        rows = self.conn.execute(
            'SELECT s.security_id, s.security_key, s.exchange, s.company_id_type, s.company_id,'
            ' s.currency, s.timezone, p.exchange AS symbol_exchange'
            ' FROM security_symbol AS p JOIN security AS s ON p.security_id = s.security_id'
            ' WHERE p.symbol = ? AND p.valid_from <= ? AND (p.valid_to IS NULL OR p.valid_to > ?)'
            " AND s.market = 'US'",
            (symbol, on.isoformat(), on.isoformat()),
        ).fetchmany(2)
        if len(rows) != 1:
            return None
        record = rows[0]
        if (record['company_id_type'] != 'CIK' or normalize_cik(record['company_id']) != issuer_cik
                or self.security_titles.get(record['security_key']) != security_title
                or record['exchange'] != record['symbol_exchange']
                or record['timezone'] != 'America/New_York'):
            return None
        return MarketSecurity(record['security_id'], issuer_cik, record['exchange'], record['currency'])

    def daily_bars(self, security: MarketSecurity, days: tuple[date, ...],
                   cutoff: datetime) -> dict[date, DailyBar]:
        # imported_at is stored at whole-second precision. An import in the
        # cutoff second might have arrived later within that second.
        through_second = cutoff.replace(microsecond=0) - timedelta(seconds=1)
        observations = db.price_bars_as_of(
            self.conn, security.security_id, db.utc_iso(through_second),
            through=days[-1].isoformat(), since=days[0].isoformat(),
        )
        bars = {}
        for day in days:
            record = observations.get(day.isoformat())
            if record is None:
                continue
            times = _import_times(record)
            if times is None:
                continue
            vendor_as_of, observed_by = times
            bars[day] = DailyBar(
                record['security_id'], day, record['close_raw'], record['volume'],
                observed_by, observed_by, security.currency, 'raw', snapshot_at=vendor_as_of,
            )
        return bars

    def company_shares(self, security: MarketSecurity, on: date,
                       cutoff: datetime) -> CompanyShares | None:
        return None


def _import_times(record: sqlite3.Row) -> tuple[datetime, datetime] | None:
    vendor = record['declared_vendor']
    digest = record['file_sha256']
    if (not record['provenance_ok'] or not isinstance(vendor, str)
            or vendor.strip().casefold() in {'', 'unknown'}
            or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
        return None
    try:
        source = urlsplit(record['declared_source_url'] or '')
        if source.scheme != 'https' or not source.hostname or source.username is not None:
            return None
        vendor_text, import_text = record['vendor_as_of'], record['imported_at']
        vendor_as_of, imported = db.parse_utc(vendor_text), db.parse_utc(import_text)
        if db.utc_iso(vendor_as_of) != vendor_text or db.utc_iso(imported) != import_text:
            return None
        if vendor_as_of <= imported:
            return vendor_as_of, imported + timedelta(seconds=1)
    except (TypeError, ValueError, OverflowError):
        return None
    return None
