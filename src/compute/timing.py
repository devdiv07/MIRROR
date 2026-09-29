"""
Catalyst timing versus a daily move (ADR 0001 §5, "Catalyst timing versus a move"; Milestone 4).

Session D with previous session D-1. The move window is (close(D-1), close(D)] in exchange time:

  before_window   published_at <= close(D-1)
  pre_open        close(D-1) < published_at < open(D)
  during_session  open(D) <= published_at <= close(D)
  after_close     published_at > close(D)

Open and close come from the exchange calendar (config/exchanges.yaml). A special session whose
times are not published has no open or close; a tag that needs an unknown boundary is None
("timing unknown"), and an event with unknown timing is never treated as preceding the move.

The evidence window is where evidence for a move is searched (src/explain/evidence.py): from the
close of the session `prior_sessions` before D-1 through close(D). With prior_sessions = 1, a
disclosure made during session D-1 still counts as "disclosed before the move" for D, and one from
the week before does not. Where a boundary's close is not published, the end of that day in the
exchange timezone stands in for it (the same rule as src/sources/prices_csv.py).

All times are 'YYYY-MM-DDTHH:MM:SSZ' text, so string order is time order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from src.core.calendar import ExchangeCalendar, Session
from src.store import db

TAGS = ('before_window', 'pre_open', 'during_session', 'after_close')
PRE_MOVE = ('before_window', 'pre_open', 'during_session')

TAG_TEXT = {
    'before_window': 'Disclosed before the move',
    'pre_open': 'Disclosed before the session opened',
    'during_session': ('Disclosed during the session; order relative to the price move is unknown'
                       ' without intraday data'),
    'after_close': 'Reported after the move; it cannot have been available before it',
    None: 'Timing unknown: the session times are not published',
}


@dataclass(frozen=True)
class MoveWindow:
    exchange: str
    session_date: str
    prev_session_date: str
    prev_close: str | None          # close(D-1); None if its time is not published
    open: str | None                # open(D)
    close: str | None               # close(D)
    evidence_start: str             # close of the session before D-1 (or the end of its day)
    evidence_end: str               # close(D), or the end of D if its close is not published


def _utc(dt: datetime | None) -> str | None:
    return None if dt is None else db.utc_iso(dt)


def session_end(cal: ExchangeCalendar, session: Session) -> str:
    """The session's close, or the end of its day in exchange time if the close is not published."""
    return _utc(session.close_utc()) or db.utc_iso(
        datetime.combine(session.day + timedelta(days=1), time(0), tzinfo=cal.tz))


def move_window(cal: ExchangeCalendar, day: date, *, prior_sessions: int = 1) -> MoveWindow:
    """The move and evidence windows of session `day`. Raises CalendarNotCovered past the configured
    years, and ValueError if `day` is not a session."""
    session = cal.session(day)
    if session is None:
        raise ValueError(f"{cal.code} was closed on {day} ({cal.closure_reason(day)})")
    prev = cal.previous_session(day)
    start = prev
    for _ in range(prior_sessions):
        start = cal.previous_session(start.day)
    return MoveWindow(cal.code, day.isoformat(), prev.day.isoformat(), _utc(prev.close_utc()),
                      _utc(session.open_utc()), _utc(session.close_utc()), session_end(cal, start), session_end(cal, session))


def timing_tag(published_at: str | None, w: MoveWindow) -> str | None:
    """The ADR §5 tag of a disclosure published at `published_at`, or None if it cannot be decided."""
    if published_at is None:
        return None
    if w.prev_close is not None and published_at <= w.prev_close:
        return 'before_window'
    if w.close is not None and published_at > w.close:
        return 'after_close'
    if w.open is None or w.close is None or w.prev_close is None:
        return None
    return 'pre_open' if published_at < w.open else 'during_session'
