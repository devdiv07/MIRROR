"""
Security identity and watchlist loading (ADR 0001 §6, Milestone 1).

A watchlist YAML (see config/watchlist.example.yaml) names each security by a
MIRROR-assigned stable `key` that never changes, plus attributes and a symbol
history. load_watchlist() applies it to the store in one transaction:

  - idempotent: loading the same file twice leaves every row identical;
  - symbol changes add a period; they never rename a row or move price/event history,
    because everything else hangs off security_id;
  - a thesis/horizon edit updates the item and is logged in `feedback`;
  - securities dropped from the file are deactivated, not deleted;
  - `benchmarks` are securities with prices but no watchlist item (no filings are fetched, no
    coverage is required); each watched security points at one through `benchmark` or the
    market's `defaults.benchmark`, and the benchmark-relative move uses it (ADR §7);
  - `defaults.move_trigger_pct` is stored as a setting and used where a stock sets none.

Identifier choices (recorded in ADR 0001 §6, Q6):
  - US: CIK is stored as company_id (needed for SEC ingestion) but is not the key,
    because one CIK can cover several listed share classes.
  - India (provisional): no issuer-level identifier is used yet. The NSE symbol lives
    in the symbol history, and the ISIN, if given, is a validated attribute, not the key.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import yaml

from src.core.calendar import ExchangeCalendar
from src.store import db

_KEY_RE = re.compile(r'^[A-Z0-9][A-Z0-9:._-]*$')
_SYMBOL_RE = re.compile(r'^[A-Z0-9][A-Z0-9&._-]*$')
_ISIN_RE = re.compile(r'^[A-Z]{2}[A-Z0-9]{9}[0-9]$')


class WatchlistError(ValueError):
    """The watchlist file is malformed or internally inconsistent."""


@dataclass(frozen=True)
class SymbolPeriod:
    symbol: str
    valid_from: date
    valid_to: date | None = None    # exclusive; None = current


@dataclass(frozen=True)
class SecuritySpec:
    key: str
    market: str
    exchange: str
    name: str
    currency: str
    timezone: str
    symbols: tuple[SymbolPeriod, ...]
    cik: str | None = None
    isin: str | None = None
    thesis: str | None = None
    horizon: str | None = None
    move_trigger_pct: float | None = None
    benchmark: str | None = None    # key of a `benchmarks` entry, after applying defaults.benchmark


@dataclass(frozen=True)
class BenchmarkSpec:
    key: str
    market: str
    exchange: str
    name: str
    currency: str
    timezone: str


@dataclass(frozen=True)
class Watchlist:
    securities: tuple[SecuritySpec, ...]
    default_move_trigger_pct: float | None = None
    benchmarks: tuple[BenchmarkSpec, ...] = ()


@dataclass
class LoadReport:
    securities: dict[str, str] = field(default_factory=dict)      # key -> inserted|updated|unchanged
    symbols: dict[str, list[str]] = field(default_factory=dict)   # key -> per-period status
    items: dict[str, str] = field(default_factory=dict)
    deactivated: list[str] = field(default_factory=list)
    benchmarks: dict[str, str] = field(default_factory=dict)       # benchmark key -> inserted|updated|unchanged
    benchmark_links: dict[str, str] = field(default_factory=dict)  # security key -> updated|unchanged
    settings: dict[str, str] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        statuses = (list(self.securities.values()) + list(self.items.values())
                    + [s for v in self.symbols.values() for s in v] + list(self.benchmarks.values())
                    + list(self.benchmark_links.values()) + list(self.settings.values()))
        return bool(self.deactivated) or any(s != 'unchanged' for s in statuses)


def isin_check_digit_ok(isin: str) -> bool:
    """ISO 6166 check digit: letters become numbers (A=10 ... Z=35), then a Luhn check over all digits."""
    digits = ''.join(str(int(c, 36)) for c in isin)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _as_date(value, where: str) -> date:
    if isinstance(value, datetime):
        raise WatchlistError(f"{where}: expected a date, got a timestamp {value!r}")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as e:
        raise WatchlistError(f"{where}: expected YYYY-MM-DD, got {value!r}") from e


def _optional_text(value, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WatchlistError(f"{where}: expected text")
    value = value.strip()
    return value or None


def _trigger(value, where: str) -> float | None:
    if value is None:
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise WatchlistError(f"{where}: move_trigger_pct must be a finite positive number")
    return float(value)


def _parse_symbols(raw, where: str) -> tuple[SymbolPeriod, ...]:
    if not isinstance(raw, list) or not raw:
        raise WatchlistError(f"{where}: 'symbols' must be a non-empty list")
    periods = []
    for i, p in enumerate(raw):
        w = f"{where}.symbols[{i}]"
        if not isinstance(p, dict) or 'symbol' not in p or 'valid_from' not in p:
            raise WatchlistError(f"{w}: needs 'symbol' and 'valid_from'")
        symbol = str(p['symbol']).strip()
        if not _SYMBOL_RE.match(symbol):
            raise WatchlistError(f"{w}: symbol {symbol!r} must be upper-case letters/digits (& . _ - allowed)")
        vf = _as_date(p['valid_from'], w)
        vt = _as_date(p['valid_to'], w) if p.get('valid_to') is not None else None
        if vt is not None and vt <= vf:
            raise WatchlistError(f"{w}: valid_to must be after valid_from")
        periods.append(SymbolPeriod(symbol, vf, vt))
    periods.sort(key=lambda p: p.valid_from)
    for earlier, later in zip(periods, periods[1:]):
        if earlier.valid_to is None or earlier.valid_to > later.valid_from:
            raise WatchlistError(
                f"{where}: symbol periods {earlier.symbol} (from {earlier.valid_from}) and "
                f"{later.symbol} (from {later.valid_from}) overlap; set valid_to on the earlier one")
    return tuple(periods)


def _key(value, where: str, seen: set[str]) -> str:
    key = str(value or '').strip()
    if not _KEY_RE.match(key):
        raise WatchlistError(f"{where}: key {key!r} must be upper-case, e.g. 'IN:NSE:ABC'")
    if key in seen:
        raise WatchlistError(f"{where}: duplicate key {key!r}")
    seen.add(key)
    return key


def _calendar(value, where: str, calendars: dict[str, ExchangeCalendar]) -> tuple[str, ExchangeCalendar]:
    exchange = str(value or '').strip()
    cal = calendars.get(exchange)
    if cal is None:
        raise WatchlistError(f"{where}: exchange {exchange!r} is not in config/exchanges.yaml "
                             f"({sorted(calendars)})")
    return exchange, cal


def _parse_benchmarks(raw, path: str, calendars: dict[str, ExchangeCalendar],
                      seen: set[str]) -> dict[str, BenchmarkSpec]:
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise WatchlistError(f"{path}: 'benchmarks' must be a list")
    out = {}
    for i, b in enumerate(raw):
        where = f"{path}: benchmarks[{i}]"
        if not isinstance(b, dict):
            raise WatchlistError(f"{where}: expected a mapping")
        key = _key(b.get('key'), where, seen)
        where = f"{path}: benchmark {key}"
        exchange, cal = _calendar(b.get('exchange'), where, calendars)
        name = _optional_text(b.get('name'), where)
        if not name:
            raise WatchlistError(f"{where}: 'name' is required")
        out[key] = BenchmarkSpec(key, cal.market, exchange, name, cal.currency, cal.tz.key)
    return out


def _benchmark_ref(value, where: str, market: str, benchmarks: dict[str, BenchmarkSpec]) -> str | None:
    key = _optional_text(value, where)
    if key is None:
        return None
    if key not in benchmarks:
        raise WatchlistError(f"{where}: benchmark {key!r} is not listed under 'benchmarks'")
    if benchmarks[key].market != market:
        raise WatchlistError(f"{where}: benchmark {key!r} is in market {benchmarks[key].market}, not {market}")
    return key


def parse_watchlist(path: str, calendars: dict[str, ExchangeCalendar]) -> Watchlist:
    """Read and validate a watchlist YAML. Market, currency and timezone come from the exchange config."""
    with open(path, encoding='utf-8') as f:
        cfg = yaml.safe_load(f)
    if not isinstance(cfg, dict) or cfg.get('version') != 1:
        raise WatchlistError(f"{path}: expected a mapping with 'version: 1'")
    defaults = cfg.get('defaults') or {}
    default_trigger = _trigger(defaults.get('move_trigger_pct'), f"{path}: defaults")
    raw = cfg.get('securities')
    if not isinstance(raw, list) or not raw:
        raise WatchlistError(f"{path}: 'securities' must be a non-empty list")

    seen: set[str] = set()
    benchmarks = _parse_benchmarks(cfg.get('benchmarks'), path, calendars, seen)
    default_benchmarks = defaults.get('benchmark') or {}
    if not isinstance(default_benchmarks, dict):
        raise WatchlistError(f"{path}: defaults.benchmark must map a market (IN, US) to a benchmark key")
    for market, ref in default_benchmarks.items():
        if market not in ('IN', 'US'):
            raise WatchlistError(f"{path}: defaults.benchmark: market {market!r} must be IN or US")
        _benchmark_ref(ref, f"{path}: defaults.benchmark.{market}", market, benchmarks)

    specs = []
    for i, s in enumerate(raw):
        where = f"{path}: securities[{i}]"
        if not isinstance(s, dict):
            raise WatchlistError(f"{where}: expected a mapping")
        key = _key(s.get('key'), where, seen)
        where = f"{path}: {key}"

        exchange, cal = _calendar(s.get('exchange'), where, calendars)
        name = _optional_text(s.get('name'), where)
        if not name:
            raise WatchlistError(f"{where}: 'name' is required")

        cik = s.get('cik')
        if cal.market == 'US':
            if cik is None or not re.fullmatch(r'\d{1,10}', str(cik).strip()):
                raise WatchlistError(f"{where}: US securities need 'cik' (up to 10 digits, from SEC)")
            cik = str(cik).strip().zfill(10)
        elif cik is not None:
            raise WatchlistError(f"{where}: 'cik' only applies to US securities")

        isin = _optional_text(s.get('isin'), where)
        if isin is not None:
            isin = isin.upper()
            if not _ISIN_RE.match(isin) or not isin_check_digit_ok(isin):
                raise WatchlistError(f"{where}: isin {isin!r} is not a valid ISIN (format or check digit)")
            if cal.market == 'IN' and not isin.startswith('IN'):
                raise WatchlistError(f"{where}: an NSE equity ISIN should start with 'IN'")

        specs.append(SecuritySpec(
            key=key, market=cal.market, exchange=exchange, name=name,
            currency=cal.currency, timezone=cal.tz.key,
            symbols=_parse_symbols(s.get('symbols'), where),
            cik=cik, isin=isin,
            thesis=_optional_text(s.get('thesis'), where),
            horizon=_optional_text(s.get('horizon'), where),
            move_trigger_pct=_trigger(s.get('move_trigger_pct'), where),
            benchmark=(_benchmark_ref(s.get('benchmark'), where, cal.market, benchmarks)
                       or default_benchmarks.get(cal.market)),
        ))
    return Watchlist(tuple(specs), default_trigger, tuple(benchmarks.values()))


def _utc_stamp(now: datetime | None) -> str:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now must be timezone-aware')
    return now.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def load_watchlist(conn, watchlist: Watchlist, now: datetime | None = None) -> LoadReport:
    """Apply a parsed watchlist to the store atomically. Raises db.IdentityConflict on history conflicts."""
    stamp = _utc_stamp(now)
    report = LoadReport()
    with db.transaction(conn):
        benchmark_ids = {}
        for b in watchlist.benchmarks:
            benchmark_ids[b.key], report.benchmarks[b.key] = db.upsert_security(
                conn, security_key=b.key, market=b.market, exchange=b.exchange, name=b.name,
                currency=b.currency, timezone=b.timezone, now=stamp)
        kept: set[int] = set()
        for spec in watchlist.securities:
            sid, status = db.upsert_security(
                conn, security_key=spec.key, market=spec.market, exchange=spec.exchange,
                name=spec.name, currency=spec.currency, timezone=spec.timezone,
                company_id_type='CIK' if spec.cik else None, company_id=spec.cik,
                isin=spec.isin, now=stamp)
            report.securities[spec.key] = status
            report.symbols[spec.key] = [
                db.upsert_symbol_period(conn, security_id=sid, exchange=spec.exchange,
                                        symbol=p.symbol, valid_from=p.valid_from, valid_to=p.valid_to)
                for p in spec.symbols
            ]
            report.items[spec.key] = db.upsert_watchlist_item(
                conn, security_id=sid, thesis=spec.thesis, horizon=spec.horizon,
                move_trigger_pct=spec.move_trigger_pct, now=stamp)
            report.benchmark_links[spec.key] = db.set_benchmark(
                conn, sid, benchmark_ids.get(spec.benchmark), stamp)
            kept.add(sid)
        db.check_symbol_invariants(conn)
        report.deactivated = db.deactivate_items_except(conn, kept, stamp)
        report.settings['default_move_trigger_pct'] = db.set_setting(
            conn, 'default_move_trigger_pct', watchlist.default_move_trigger_pct, stamp)
    return report
