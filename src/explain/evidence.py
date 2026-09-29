"""
Evidence labels for an unusual move (ADR 0001 §8; Milestone 4).

explain(conn, security_id, move, relative, as_of=..., calendars=..., trigger=...) -> Explanation.
It is deterministic and reads only what was visible at `as_of`: event versions with
first_seen_at <= as_of and checks with checked_at <= as_of. record() stores the result.

Where evidence is searched: the evidence window of session D (src/compute/timing.py), from the
close of the session before D-1 through close(D). Coverage is evaluated for that window for each
source the market requires (ADR §4.4). It is complete only when every one is checked_with_events
or checked_no_events, and no event in the window is an incomplete record (ADR §5.1).

Each visible event of the security published after the window starts gets a timing tag and a role:
  documented  a material type (results, board_outcome, corporate_action, 8k_item), tagged
              before_window, pre_open or during_session, with a complete filing-claim record
              (url, published_at, published_basis, first_seen_at; ADR §5.1)
  context     everything else: other_disclosure and insider_form4, events reported after the
              close, events whose timing is unknown, and incomplete records

Exactly one label (ADR §8):
  multiple_factors                 a documented event, plus a competing factor: the stock largely
                                   moved with its benchmark (|market-relative| < trigger), a dividend
                                   ex-date, or two or more documented events
  documented_event                 a documented event and no competing factor
  plausible_association            no documented event, but an other_disclosure preceded or
                                   coincided with the move
  no_verified_explanation_yet      none of these, and coverage is complete
  no_evidence_coverage_incomplete  none of these, and coverage is not complete

A label never states a cause. A documented event "preceded or coincided with the move": it is a
possible contributor, not a verified cause. Whenever coverage is incomplete the card opens with a
banner, whatever the label. No label carries a probability.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from src.compute import moves
from src.compute.moves import Move, RelativeMove
from src.compute.timing import PRE_MOVE, MoveWindow, move_window, timing_tag
from src.core.calendar import ExchangeCalendar
from src.core.coverage import CHECKED_NO_EVENTS, CHECKED_WITH_EVENTS, Coverage, security_coverage
from src.store import db

EVIDENCE_VERSION = 'evidence/1'
PARAMS = {
    'prior_sessions': 1,
    'material_types': ['8k_item', 'board_outcome', 'corporate_action', 'results'],
    'association_types': ['other_disclosure'],
}
CALC_VERSION = f"{EVIDENCE_VERSION}+{db.sha256_json(PARAMS)[:8]};{moves.CALC_VERSION}"

LABELS = ('documented_event', 'multiple_factors', 'plausible_association', 'no_verified_explanation_yet',
          'no_evidence_coverage_incomplete')
SOURCE_NAMES = {'SEC_EDGAR': 'SEC EDGAR', 'MANUAL_NSE': 'NSE'}


@dataclass
class EvidenceItem:
    event: dict
    tag: str | None
    role: str                       # 'documented' | 'context'
    note: str = ''                  # e.g. 'incomplete record: no url'


@dataclass
class Explanation:
    security_id: int
    security_key: str
    market: str
    session_date: str
    as_of: str
    move: Move
    relative: RelativeMove
    trigger_pct: float | None
    trigger_origin: str | None
    window: MoveWindow
    coverage: list[Coverage]
    complete: bool
    label: str
    items: list[EvidenceItem]
    competing: list[str]            # every competing factor (ADR §8.4)
    label_factors: list[str]        # the competing factors that made the label multiple_factors
    missing: list[str]
    calc_version: str = CALC_VERSION
    explanation_id: int | None = None

    @property
    def before(self) -> list[EvidenceItem]:
        """Evidence that preceded or coincided with the move, and events of unknown timing."""
        return [i for i in self.items if i.tag != 'after_close']

    @property
    def after(self) -> list[EvidenceItem]:
        return [i for i in self.items if i.tag == 'after_close']

    @property
    def banner(self) -> list[str]:
        """One line per incomplete source; empty when coverage is complete."""
        lines = []
        for c in self.coverage:
            if c.state in (CHECKED_WITH_EVENTS, CHECKED_NO_EVENTS):
                continue
            name = SOURCE_NAMES.get(c.source, c.source)
            what = {'not_checked': f"{name} not checked for this window ({c.detail})",
                    'source_failed': f"{name} {c.detail}",
                    'coverage_incomplete': f"{name} {c.detail}"}[c.state]
            lines.append(f"⚠ COVERAGE INCOMPLETE: {what}")
        for i in self.items:
            if i.note:
                lines.append(f"⚠ COVERAGE INCOMPLETE: event #{i.event['event_id']} is an {i.note}")
        return lines


def _missing_fields(e: dict) -> list[str]:
    need = {'url': e.get('url'), 'published_at': e.get('published_at'),
            'published_basis': e.get('published_basis'), 'first_seen_at': e.get('first_seen_at')}
    return [k for k, v in need.items() if not v]


def explain(conn, security_id: int, move: Move, relative: RelativeMove, *, as_of: str,
            calendars: dict[str, ExchangeCalendar], trigger: tuple[float | None, str | None]) -> Explanation:
    """Label one move. `move` must be 'computed' (a held or missing move is not explained)."""
    if move.status != 'computed':
        raise ValueError(f"only a computed move is explained, not {move.status!r}")
    sec = conn.execute('SELECT security_key, market, exchange FROM security WHERE security_id = ?',
                       (security_id,)).fetchone()
    cal = calendars[sec['exchange']]
    w = move_window(cal, date.fromisoformat(move.session_date),
                    prior_sessions=PARAMS['prior_sessions'])
    end = min(w.evidence_end, as_of)
    coverage = security_coverage(conn, security_id=security_id, market=sec['market'],
                                 window_start=w.evidence_start, window_end=end, as_of=as_of)
    complete = all(c.state in (CHECKED_WITH_EVENTS, CHECKED_NO_EVENTS) for c in coverage)

    items = []
    for row in db.events_as_of(conn, as_of=as_of, security_id=security_id, published_after=w.evidence_start):
        e = dict(row)
        tag = timing_tag(e['published_at'], w)
        missing = _missing_fields(e)
        documented = (tag in PRE_MOVE and e['event_type'] in PARAMS['material_types'] and not missing)
        note = f"incomplete record: no {', '.join(missing)}" if missing else ''
        items.append(EvidenceItem(e, tag, 'documented' if documented else 'context', note))
    if any(i.note for i in items):
        complete = False                 # an incomplete record makes the window incomplete (ADR §5.1)
    documented = [i for i in items if i.role == 'documented']
    associated = [i for i in items if i.tag in PRE_MOVE and not i.note
                  and i.event['event_type'] in PARAMS['association_types']]

    pct, origin = trigger
    competing, label_factors = [], []
    if relative.value is not None:
        competing.append(f"Benchmark {relative.benchmark_key} moved {relative.benchmark.move_pct:+.2f}%"
                         f" in the same session")
        if pct is not None and abs(relative.pct) < pct <= abs(move.move_pct):
            text = (f"The stock largely moved with its benchmark: the market-relative move"
                    f" ({relative.pct:+.2f}%) is below the {pct:g}% trigger")
            competing.append(text)
            label_factors.append(text)
    for flag in move.flags:
        if flag.startswith('dividend_ex_date'):
            amount = flag[len('dividend_ex_date '):]
            text = f"Dividend ex-date on the session ({amount} per share); the move is a price return"
            competing.append(text)
            label_factors.append(text)
        elif flag == 'rights_ex_date':
            competing.append('Rights ex-date on the session')
        elif flag == 'adjustment_mismatch':
            competing.append("adjustment_mismatch: MIRROR's adjusted move and the vendor's adjusted close"
                             f" differ by more than {moves.PARAMS['adjustment_mismatch_pp']} percentage points")
    if len(documented) >= 2:
        text = f"{len(documented)} documented events preceded or coincided with the move"
        competing.append(text)
        label_factors.append(text)

    if documented:
        label = 'multiple_factors' if label_factors else 'documented_event'
    elif associated:
        label = 'plausible_association'
    elif complete:
        label = 'no_verified_explanation_yet'
    else:
        label = 'no_evidence_coverage_incomplete'

    missing = []
    if any(i.tag == 'during_session' for i in items):
        missing.append('No intraday prices: whether a disclosure made during the session came before or'
                       ' after the price moved is unknown')
    if any(i.tag is None for i in items) or None in (w.prev_close, w.open, w.close):
        missing.append('Session times are not published for this window: some timing tags are unknown')
    if relative.value is None:
        missing.append(f"Market-relative move not available: {relative.note}")
    if move.volume_ratio is None:
        missing.append(f"Volume ratio not available: {(move.volume_note or 'unknown').replace('_', ' ')}")
    assumed = sum(1 for i in items if i.event.get('tz_assumed'))
    if assumed:
        missing.append(f"{assumed} manually entered event time(s) had no UTC offset; IST was assumed")
    if sec['market'] == 'IN':
        missing.append('NSE is covered only by manual entry (ADR 0002: India automation is unresolved)')
    missing.append('No news source is connected: news is not searched')

    return Explanation(security_id, sec['security_key'], sec['market'], move.session_date, as_of, move, relative,
                       pct, origin, w, coverage, complete, label, items, competing, label_factors, missing)


def record(conn, exp: Explanation) -> int:
    """Store the explanation and its evidence rows (idempotent for the same as_of and calc_version)."""
    coverage = [{'source': c.source, 'state': c.state, 'window_start': c.window_start,
                 'window_end': c.window_end, 'detail': c.detail} for c in exp.coverage]
    flags = {'flags': exp.move.flags, 'competing': exp.competing, 'trigger_pct': exp.trigger_pct,
             'trigger_origin': exp.trigger_origin, 'benchmark': exp.relative.benchmark_key}
    evidence = [(i.event['event_id'], i.tag, i.role) for i in exp.items if i.tag is not None]
    with db.transaction(conn):
        exp.explanation_id, _ = db.upsert_explanation(
            conn, security_id=exp.security_id, session_date=exp.session_date, as_of=exp.as_of,
            calc_version=exp.calc_version, evidence=evidence, move_pct=exp.move.move_pct,
            relative_move_pct=exp.relative.pct, volume_ratio=exp.move.volume_ratio, evidence_label=exp.label,
            coverage_json=json.dumps(coverage, sort_keys=True), missing_json=json.dumps(exp.missing),
            flags_json=json.dumps(flags, sort_keys=True))
    return exp.explanation_id
