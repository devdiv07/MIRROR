"""
Assemble a brief (ADR 0001 §4.4, §8, §9; Milestone 4). render_markdown.py turns it into text.

A brief has two times, and shows both:

  as_of    the knowledge time T2. Every read is as of T2: event versions first seen, checks
           recorded, price files read and corporate actions entered by T2.
  through  the source-coverage time T0 <= T2. The disclosure window (since, through] ends here,
           and the coverage states are for that window only. Nothing is claimed about (T0, T2]:
           the brief names it as not covered, and events MIRROR already holds from it are listed
           as "after the coverage window" without counting toward any coverage state.

So a filing published before T0 and received at T1 (T0 < T1 <= T2) is in the brief, while the SEC
check behind it still only reaches T0.

Defaults:
  through  the cutoff of the latest SEC EDGAR check recorded by as_of (the last `ingest`), else the
           latest end of any check recorded by as_of, else as_of
  since    the window end of the previous brief (db.previous_brief), else through - 24 hours
  session  per security, the latest session of its exchange that ended by `through`

build_brief() only reads. record_explanations() stores the cards' explanations, so the brief can
cite their ids for `feedback`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from src.compute import moves
from src.compute.moves import Move, RelativeMove
from src.compute.timing import session_end
from src.core.calendar import CalendarNotCovered, ExchangeCalendar
from src.core.coverage import COVERAGE_INCOMPLETE, Coverage, security_coverage
from src.explain import evidence
from src.explain.evidence import Explanation
from src.store import db

BRIEF_VERSION = 'brief/1'
CALC_VERSION = f"{BRIEF_VERSION};{evidence.CALC_VERSION}"
DEFAULT_WINDOW = timedelta(hours=24)
_SESSION_SEARCH_DAYS = 15


@dataclass
class SecurityBrief:
    security: dict                          # security row plus thesis and horizon
    coverage: list[Coverage]                # for the disclosure window (since, through]
    window_events: list[dict]               # published in (since, through]
    late_events: list[dict]                 # published <= since, but first seen after the previous brief
    tail_events: list[dict]                 # published in (through, as_of]: after the coverage window
    trigger: tuple[float | None, str | None]
    session_date: str | None = None
    move: Move | None = None
    relative: RelativeMove | None = None
    explanation: Explanation | None = None
    note: str = ''                          # why there is no session, move or explanation

    @property
    def card(self) -> bool:
        return self.move is not None and moves.triggered(self.move, self.trigger[0])


@dataclass
class Brief:
    as_of: str
    through: str
    since: str
    previous: dict | None
    securities: list[SecurityBrief]
    through_origin: str = 'given'                     # 'given' | 'sec' | 'check' | 'as_of' (default_through)
    sources: dict = field(default_factory=dict)       # facts for the Sources section
    calc_version: str = CALC_VERSION

    @property
    def cards(self) -> list[SecurityBrief]:
        return [s for s in self.securities if s.card]


def default_through(conn, as_of: str) -> tuple[str, str]:
    """The default coverage time and where it came from: 'sec', 'check' or 'as_of'."""
    row = conn.execute("SELECT MAX(window_end) FROM coverage_check WHERE source = 'SEC_EDGAR' AND checked_at <= ?",
                       (as_of,)).fetchone()
    if row[0] is not None:
        return min(row[0], as_of), 'sec'
    row = conn.execute('SELECT MAX(window_end) FROM coverage_check WHERE checked_at <= ?', (as_of,)).fetchone()
    return (min(row[0], as_of), 'check') if row[0] is not None else (as_of, 'as_of')


def latest_closed_session(cal: ExchangeCalendar, at: str) -> date:
    """The latest session of `cal` that ended by `at`. Raises CalendarNotCovered or ValueError."""
    day = db.parse_utc(at).astimezone(cal.tz).date()
    for _ in range(_SESSION_SEARCH_DAYS):
        s = cal.session(day)
        if s is not None and session_end(cal, s) <= at:
            return day
        day -= timedelta(days=1)
    raise ValueError(f"no {cal.code} session ended in the {_SESSION_SEARCH_DAYS} days before {at}")


def _active(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        'SELECT s.*, w.thesis, w.horizon FROM security s JOIN watchlist_item w USING (security_id)'
        ' WHERE w.active = 1 ORDER BY s.security_key')]


def _mark_incomplete_records(cov: list[Coverage], events: list[dict]) -> None:
    """A filing claim without url, published_at, basis or first_seen_at is not complete coverage (ADR §5.1)."""
    for c in cov:
        bad = [e for e in events if e['source'] == c.source and not all(
            e.get(k) for k in ('url', 'published_at', 'published_basis', 'first_seen_at'))]
        if bad:
            c.state = COVERAGE_INCOMPLETE
            c.detail = f"{c.detail}; incomplete record: event #{', #'.join(str(e['event_id']) for e in bad)}"


def _sources(conn, as_of: str, markets: set[str]) -> dict:
    out = {}
    if 'US' in markets:
        runs = conn.execute("SELECT * FROM ingest_run WHERE source = 'SEC_EDGAR' AND finished_at <= ?"
                            ' ORDER BY finished_at DESC, run_id DESC', (as_of,)).fetchall()
        last_ok = next((r for r in runs if r['status'] == 'ok'), None)
        out['SEC_EDGAR'] = {'last': dict(runs[0]) if runs else None,
                            'last_ok': last_ok['finished_at'] if last_ok else None}
    if 'IN' in markets:
        run = conn.execute("SELECT * FROM ingest_run WHERE source = 'MANUAL_NSE' AND finished_at <= ?"
                           ' ORDER BY finished_at DESC, run_id DESC LIMIT 1', (as_of,)).fetchone()
        out['MANUAL_NSE'] = {'last': dict(run) if run else None}
    imports = conn.execute('SELECT * FROM price_import WHERE imported_at <= ? ORDER BY imported_at, import_id',
                           (as_of,)).fetchall()
    out['PRICES'] = [dict(r) for r in imports]
    return out


def build_brief(conn, *, as_of: str, calendars: dict[str, ExchangeCalendar], through: str | None = None,
                since: str | None = None, session_date: date | None = None) -> Brief:
    origin = 'given'
    if through is None:
        through, origin = default_through(conn, as_of)
    if through > as_of:
        raise ValueError(f"the coverage time {through} is after the knowledge time {as_of}")
    previous = db.previous_brief(conn, through, as_of)
    if since is None:
        since = previous['window_end'] if previous else db.utc_iso(db.parse_utc(through) - DEFAULT_WINDOW)
    if since >= through:
        raise ValueError(f"the disclosure window ({since}, {through}] is empty: no source has been checked since"
                         f" the previous brief. Run `ingest` (and `checked NSE ...`) first, or pass --since")

    securities = []
    for s in _active(conn):
        sid = s['security_id']
        cov = security_coverage(conn, security_id=sid, market=s['market'], window_start=since,
                                window_end=through, as_of=as_of)
        window = [dict(e) for e in db.events_as_of(conn, as_of=as_of, security_id=sid, published_after=since,
                                                   published_through=through)]
        _mark_incomplete_records(cov, window)
        late = []
        if previous is not None:
            late = [dict(e) for e in db.events_as_of(conn, as_of=as_of, security_id=sid, published_through=since)
                    if e['first_seen_at'] > previous['as_of']]
        tail = [dict(e) for e in db.events_as_of(conn, as_of=as_of, security_id=sid, published_after=through)]
        sb = SecurityBrief(s, cov, window, late, tail, db.effective_trigger(conn, sid))
        securities.append(sb)

        cal = calendars[s['exchange']]
        try:
            day = session_date or latest_closed_session(cal, through)
            sb.session_date = day.isoformat()
            sb.move = moves.compute_move(conn, sid, day, as_of=as_of, calendars=calendars)
        except (CalendarNotCovered, ValueError) as e:
            sb.note = str(e)
            continue
        if sb.move.status == 'computed':
            sb.relative = moves.relative_move(conn, sb.move, as_of=as_of, calendars=calendars)
            if sb.card:
                try:
                    sb.explanation = evidence.explain(conn, sid, sb.move, sb.relative, as_of=as_of,
                                                      calendars=calendars, trigger=sb.trigger)
                except CalendarNotCovered as e:      # the evidence window reaches an unconfigured year
                    sb.note = f"evidence not evaluated: {e}"

    markets = {s.security['market'] for s in securities}
    return Brief(as_of, through, since, dict(previous) if previous else None, securities, origin,
                 _sources(conn, as_of, markets))


def record_explanations(conn, brief: Brief) -> None:
    for s in brief.securities:
        if s.explanation is not None:
            evidence.record(conn, s.explanation)
