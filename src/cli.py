"""
MIRROR command line (Milestones 2-4).

  python -m src.cli ingest   [--watchlist config/watchlist.yaml] [--manual-events data/manual_events.csv]
                             [--sec-since 2026-09-01T00:00:00Z] [--corporate-actions data/corporate_actions.csv]
                             [--prices-dir data/prices]
      Load the watchlist, fetch SEC filings for active US listings, import manual NSE events,
      corporate actions and every price CSV in --prices-dir (an already imported file is a no-op).

  python -m src.cli checked NSE <SYMBOL> --through <time> [--from <time>] [--partial --note "..."]
      Record that you reviewed NSE for SYMBOL up to --through.

  python -m src.cli events [--since <time>] [--as-of <time>]
      Plain-text listing: per active security, the coverage state of each required source for
      the window (since, as-of] and the events visible as of --as-of.

  python -m src.cli moves --date 2026-09-22 [--as-of <time>]
      Per active security: the adjusted move for that session as of --as-of, whether it crosses the
      stock's trigger (its own, else the watchlist default), the market-relative move against its
      benchmark, and every price claim with its trace and upstream source (ADR §5.1, §7).

  python -m src.cli brief [--as-of <time>] [--through <time>] [--since <time>] [--date YYYY-MM-DD]
                          [--out-dir briefs]
      Write the next-morning Markdown brief to --out-dir/<date>.md and record it (ADR §9). It has two
      times: --as-of is the knowledge time (default now): what MIRROR had stored by then. --through
      is the coverage time (default: the cutoff of the last SEC check): the disclosure window ends
      there, and nothing after it is presented as checked. --since defaults to where the previous
      brief's window ended. Each stock's card is for its latest session that ended by --through
      (or --date).

  python -m src.cli compute [same options as brief, without --out-dir]
      Compute and store the explanations a brief would show, and list them, without writing a brief.

  python -m src.cli feedback explanation|event <id> relevant|not_relevant|wrong_attribution [--note "..."]
  python -m src.cli feedback missed <security_key> --url <https link> [--note "..."]
      Append your judgement to the feedback log (never edited). The brief prints the ids.

  python -m src.cli thesis [<security_key>]
      Show the saved thesis and horizon with their logged history. Theses are edited in the watchlist
      file, and `ingest` logs each change.

Times: ISO 8601. Without an offset they are read as Asia/Kolkata (the owner's clock).
All commands take --db (default data/mirror.sqlite3).
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Callable

import requests

from src.brief import assemble, render_markdown
from src.core.calendar import DEFAULT_CONFIG_PATH, load_calendars
from src.core.coverage import security_coverage
from src.core.identity import load_watchlist, parse_watchlist
from src.compute import moves
from src.sources import corporate_actions, manual_events, prices_csv, sec_submissions
from src.store import db

DEFAULT_WATCHLIST = os.path.join('config', 'watchlist.yaml')
DEFAULT_MANUAL_EVENTS = os.path.join('data', 'manual_events.csv')
DEFAULT_CORPORATE_ACTIONS = os.path.join('data', 'corporate_actions.csv')
DEFAULT_PRICES_DIR = os.path.join('data', 'prices')
DEFAULT_BRIEFS_DIR = 'briefs'
FEEDBACK_KINDS = ('relevant', 'not_relevant', 'wrong_attribution')

_LABEL = {
    'checked_with_events': 'Checked, new disclosures below',
    'checked_no_events': 'Checked, no new disclosures',
    'not_checked': 'NOT CHECKED',
    'source_failed': 'SOURCE FAILED',
    'coverage_incomplete': 'COVERAGE INCOMPLETE',
}


def _time(text: str) -> datetime:
    dt, _ = manual_events.parse_local_time(text, 'time')
    return dt


def _active_securities(conn, market: str | None = None):
    sql = ('SELECT s.* FROM security s JOIN watchlist_item w USING (security_id) WHERE w.active = 1'
           + (' AND s.market = ?' if market else '') + ' ORDER BY s.security_key')
    return conn.execute(sql, (market,) if market else ()).fetchall()


def cmd_ingest(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    """`now` is the SEC cutoff, taken before any request. Files are read after the SEC requests, which
    can take minutes, so each import is stamped when it is read (`observed()`), never at the cutoff:
    an as-of query between the two must not see a file MIRROR had not read yet (ADR §5)."""
    def observed() -> datetime:
        return max(utcnow(), now)                       # a clock step backwards never predates the cutoff

    calendars = load_calendars(args.exchanges)
    report = load_watchlist(conn, parse_watchlist(args.watchlist, calendars), now=now)
    changed = {k: v for k, v in report.securities.items() if v != 'unchanged'}
    print(f"watchlist: {len(report.securities)} securities ({len(changed)} changed), "
          f"deactivated: {report.deactivated or 'none'}", file=out)

    us = _active_securities(conn, 'US')
    if us:
        sec = sec_submissions.ingest_sec(conn, us, now=now, get=http_get, utcnow=utcnow,
                                         since=_time(args.sec_since) if args.sec_since else None)
        print(f"SEC EDGAR: run {sec.run_id} {sec.status}; {sec.fetches} CIK fetch(es); "
              f"{sec.records_new} new event version(s)", file=out)
        for key, (status, note) in sorted(sec.checks.items()):
            print(f"  {key}: {status}" + (f" — {note}" if note else ''), file=out)

    if os.path.exists(args.manual_events):
        man = manual_events.import_manual_events(conn, args.manual_events, now=observed())
        new = sum(s != 'unchanged' for s in man.statuses.values())
        print(f"manual NSE events: {man.rows} row(s), {new} new version(s)", file=out)
    else:
        print(f"manual NSE events: {args.manual_events} not found (nothing imported)", file=out)

    if os.path.exists(args.corporate_actions):
        ca = corporate_actions.import_corporate_actions(conn, args.corporate_actions, now=observed(),
                                                        calendars=calendars)
        new = sum(s != 'unchanged' for s in ca.statuses.values())
        print(f"corporate actions: {ca.rows} row(s), {new} new", file=out)
    else:
        print(f"corporate actions: {args.corporate_actions} not found (nothing imported)", file=out)

    paths = sorted(glob.glob(os.path.join(args.prices_dir, '*.csv')))
    for path in paths:
        imp = prices_csv.import_price_file(conn, path, now=observed(), calendars=calendars)
        print(f"prices: {imp.file_name} {imp.status} (import #{imp.import_id}, {imp.rows} bars,"
              f" sha256 {imp.file_sha256[:12]})", file=out)
    if not paths:
        print(f"prices: no *.csv in {args.prices_dir} (nothing imported)", file=out)
    return 0


def cmd_checked(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    if args.exchange != 'NSE':
        print('only NSE is checked manually; SEC checks are recorded by `ingest`', file=sys.stderr)
        return 2
    through = _time(args.through)
    sid = db.security_id_for_symbol(conn, 'NSE', args.symbol.upper(), through.date().isoformat())
    if sid is None:
        print(f"NSE:{args.symbol} is not a known symbol on {through.date()}", file=sys.stderr)
        return 2
    key = conn.execute('SELECT security_key FROM security WHERE security_id = ?', (sid,)).fetchone()[0]
    manual_events.record_manual_check(conn, security_key=key, through=through, now=now,
                                      start=_time(args.from_) if args.from_ else None,
                                      partial=args.partial, note=args.note)
    print(f"recorded {'partial' if args.partial else 'ok'} NSE check for {key} through {db.utc_iso(through)}",
          file=out)
    return 0


def cmd_events(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    as_of = db.utc_iso(_time(args.as_of)) if args.as_of else db.utc_iso(now)
    since = db.utc_iso(_time(args.since)) if args.since else db.utc_iso(db.parse_utc(as_of) - timedelta(days=1))
    print(f"MIRROR events as of {as_of}, window ({since}, {as_of}]", file=out)
    for s in _active_securities(conn):
        print(f"\n{s['security_key']}  {s['name']}", file=out)
        for cov in security_coverage(conn, security_id=s['security_id'], market=s['market'],
                                     window_start=since, window_end=as_of, as_of=as_of):
            print(f"  [{cov.source}] {_LABEL[cov.state]} — {cov.detail}", file=out)
            for e in cov.events:
                flag = ' (time zone assumed IST)' if e['tz_assumed'] else ''
                print(f"    {e['published_at']}{flag}  {e['event_type']}  \"{e['subject']}\"  v{e['version']}"
                      f"  {e['url']}", file=out)
    return 0


def cmd_moves(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    try:
        day = date.fromisoformat(args.date)
    except ValueError:
        raise ValueError(f"--date {args.date!r} is not YYYY-MM-DD") from None
    as_of = db.utc_iso(_time(args.as_of)) if args.as_of else db.utc_iso(now)
    calendars = load_calendars(args.exchanges)
    print(f"MIRROR moves for session {day} as of {as_of} ({moves.CALC_VERSION})", file=out)
    for s in _active_securities(conn):
        trigger, origin = db.effective_trigger(conn, s['security_id'])
        try:
            m = moves.compute_move(conn, s['security_id'], day, as_of=as_of, calendars=calendars)
        except ValueError as e:                              # the session had not closed as of --as-of
            print(f"\n{s['security_key']}  {s['name']}\n  {e}", file=out)
            continue
        card = 'CARD' if moves.triggered(m, trigger) else 'no card'
        why = f"trigger {trigger:g}% ({origin})" if trigger is not None else 'no trigger set'
        print(f"\n{s['security_key']}  {s['name']}  [{m.status}; {card}, {why}]", file=out)
        for line in moves.price_claim_lines(m):
            print(f"  {line}", file=out)
        if m.status == 'computed':
            for line in moves.relative_claim_lines(moves.relative_move(conn, m, as_of=as_of, calendars=calendars)):
                print(f"  {line}", file=out)
    return 0


def _build(args, conn, now: datetime):
    calendars = load_calendars(args.exchanges)
    try:
        day = date.fromisoformat(args.date) if args.date else None
    except ValueError:
        raise ValueError(f"--date {args.date!r} is not YYYY-MM-DD") from None
    b = assemble.build_brief(conn, as_of=db.utc_iso(_time(args.as_of)) if args.as_of else db.utc_iso(now),
                             calendars=calendars, through=db.utc_iso(_time(args.through)) if args.through else None,
                             since=db.utc_iso(_time(args.since)) if args.since else None, session_date=day)
    assemble.record_explanations(conn, b)
    return b


def _card_summary(s) -> str:
    if s.move is None:
        return f"no move ({s.note})"
    if s.explanation is not None:
        return f"session {s.session_date}: card, {s.explanation.label} (explanation #{s.explanation.explanation_id})"
    if s.card and s.move.status == 'computed':
        return f"session {s.session_date}: card, {s.note}"
    return f"session {s.session_date}: {'card, held' if s.card else s.move.status}"


def cmd_compute(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    b = _build(args, conn, now)
    print(f"MIRROR compute: knowledge as of {b.as_of}, coverage through {b.through} ({b.calc_version})", file=out)
    for s in b.securities:
        print(f"  {s.security['security_key']}: {_card_summary(s)}", file=out)
    return 0


def _brief_path(out_dir: str, stem: str, text: str) -> str:
    """<stem>.md, or the first <stem>-N.md that is free or already holds exactly this text."""
    n = 1
    while True:
        path = os.path.join(out_dir, f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
        if not os.path.exists(path):
            return path
        with open(path, encoding='utf-8', newline='') as f:
            if f.read() == text:
                return path
        n += 1


def cmd_brief(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    b = _build(args, conn, now)
    text = render_markdown.render(b)
    os.makedirs(args.out_dir, exist_ok=True)
    stem = db.parse_utc(b.as_of).astimezone(render_markdown.OWNER_TZ).strftime('%Y-%m-%d')
    path = _brief_path(args.out_dir, stem, text)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    with db.transaction(conn):
        brief_id = db.insert_brief(conn, as_of=b.as_of, window_start=b.since, window_end=b.through,
                                   created_at=db.utc_iso(max(utcnow(), now)), path=path,
                                   content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
                                   calc_version=b.calc_version)
    print(f"brief #{brief_id} written to {path}: knowledge as of {b.as_of}, disclosure window"
          f" ({b.since}, {b.through}], {len(b.cards)} card(s)", file=out)
    return 0


def cmd_feedback(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    note = (args.note or '').strip() or None
    if args.target_type == 'missed':
        if args.kind is not None:
            raise ValueError('feedback missed takes no kind; give --url (and --note)')
        url = (args.url or '').strip()
        if not url.startswith('https://'):
            raise ValueError('feedback missed needs --url, an https link to the disclosure MIRROR missed')
        row = conn.execute('SELECT w.item_id FROM watchlist_item w JOIN security s USING (security_id)'
                           ' WHERE s.security_key = ?', (args.target,)).fetchone()
        if row is None:
            raise ValueError(f"{args.target!r} is not a watched security key")
        target_type, target_id, kind, value = 'watchlist_item', row['item_id'], 'missed_event', url
    else:
        if args.kind not in FEEDBACK_KINDS:
            raise ValueError(f"feedback {args.target_type} needs a kind: one of {', '.join(FEEDBACK_KINDS)}")
        if args.url:
            raise ValueError('--url applies only to feedback missed')
        try:
            target_id = int(args.target)
        except ValueError:
            raise ValueError(f"{args.target_type} id {args.target!r} is not a number") from None
        table = {'explanation': ('explanation', 'explanation_id'), 'event': ('event', 'event_id')}[args.target_type]
        if conn.execute(f'SELECT 1 FROM {table[0]} WHERE {table[1]} = ?', (target_id,)).fetchone() is None:
            raise ValueError(f"there is no {args.target_type} #{target_id}")
        target_type, kind, value = args.target_type, args.kind, None
    with db.transaction(conn):
        fid = db.insert_feedback(conn, created_at=db.utc_iso(now), target_type=target_type, target_id=target_id,
                                 kind=kind, note=note, new_value=value)
    print(f"recorded feedback #{fid}: {kind} on {target_type} #{target_id}", file=out)
    return 0


def cmd_thesis(args, conn, now: datetime, out, http_get: Callable, utcnow: Callable) -> int:
    rows = [r for r in _active_securities(conn) if args.security_key in (None, r['security_key'])]
    if args.security_key and not rows:
        raise ValueError(f"{args.security_key!r} is not a watched security key")
    for s in rows:
        item = conn.execute('SELECT * FROM watchlist_item WHERE security_id = ?', (s['security_id'],)).fetchone()
        print(f"\n{s['security_key']}  {s['name']}", file=out)
        print(f"  thesis:  {item['thesis'] or '(none)'}\n  horizon: {item['horizon'] or '(none)'}", file=out)
        for f in conn.execute("SELECT * FROM feedback WHERE target_type = 'watchlist_item' AND target_id = ?"
                              " AND kind = 'thesis_update' ORDER BY feedback_id", (item['item_id'],)):
            old, new = json.loads(f['old_value']), json.loads(f['new_value'])
            print(f"  {f['created_at']} changed from {old['thesis']!r} ({old['horizon']}) to"
                  f" {new['thesis']!r} ({new['horizon']})", file=out)
    print('\nTheses are edited in the watchlist file; `ingest` logs each change.', file=out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='python -m src.cli', description='MIRROR watchlist research tools')
    p.add_argument('--db', default=db.DEFAULT_DB_PATH)
    sub = p.add_subparsers(dest='command', required=True)

    ing = sub.add_parser('ingest', help='load watchlist, fetch SEC, import manual NSE events')
    ing.add_argument('--watchlist', default=DEFAULT_WATCHLIST)
    ing.add_argument('--exchanges', default=DEFAULT_CONFIG_PATH)
    ing.add_argument('--manual-events', default=DEFAULT_MANUAL_EVENTS)
    ing.add_argument('--sec-since', help='backfill SEC from this time instead of resuming')
    ing.add_argument('--corporate-actions', default=DEFAULT_CORPORATE_ACTIONS)
    ing.add_argument('--prices-dir', default=DEFAULT_PRICES_DIR)
    ing.set_defaults(func=cmd_ingest)

    chk = sub.add_parser('checked', help='record a manual NSE review')
    chk.add_argument('exchange')
    chk.add_argument('symbol')
    chk.add_argument('--through', required=True)
    chk.add_argument('--from', dest='from_')
    chk.add_argument('--partial', action='store_true')
    chk.add_argument('--note')
    chk.set_defaults(func=cmd_checked)

    ev = sub.add_parser('events', help='list coverage states and events')
    ev.add_argument('--since')
    ev.add_argument('--as-of')
    ev.set_defaults(func=cmd_events)

    mv = sub.add_parser('moves', help='adjusted moves for one session, with their provenance')
    mv.add_argument('--date', required=True, help='session date, YYYY-MM-DD (each exchange\'s own calendar)')
    mv.add_argument('--as-of')
    mv.add_argument('--exchanges', default=DEFAULT_CONFIG_PATH)
    mv.set_defaults(func=cmd_moves)

    for name, func, help_text in (('brief', cmd_brief, 'write the Markdown brief'),
                                  ('compute', cmd_compute, 'compute and store explanations only')):
        b = sub.add_parser(name, help=help_text)
        b.add_argument('--as-of', help='knowledge time (default now)')
        b.add_argument('--through', help='coverage time: the disclosure window ends here (default: last SEC cutoff)')
        b.add_argument('--since', help='disclosure window start (default: where the previous brief ended)')
        b.add_argument('--date', help='session date for every card, YYYY-MM-DD (default: latest ended session)')
        b.add_argument('--exchanges', default=DEFAULT_CONFIG_PATH)
        if name == 'brief':
            b.add_argument('--out-dir', default=DEFAULT_BRIEFS_DIR)
        b.set_defaults(func=func)

    fb = sub.add_parser('feedback', help='record your judgement on an explanation or event, or a missed event')
    fb.add_argument('target_type', choices=('explanation', 'event', 'missed'))
    fb.add_argument('target', help='explanation or event id; a security key for `missed`')
    fb.add_argument('kind', nargs='?', help=' | '.join(FEEDBACK_KINDS))
    fb.add_argument('--url')
    fb.add_argument('--note')
    fb.set_defaults(func=cmd_feedback)

    th = sub.add_parser('thesis', help='show saved theses and their history')
    th.add_argument('security_key', nargs='?')
    th.set_defaults(func=cmd_thesis)
    return p


def main(argv: list[str] | None = None, *, now: datetime | None = None, out=None,
         http_get: Callable = requests.get, utcnow: Callable[[], datetime] | None = None) -> int:
    """`now` is the command's cutoff; `utcnow` is the clock for arrival times. Tests that pass a
    fixed `now` get a clock frozen at it unless they pass their own."""
    args = build_parser().parse_args(argv)
    if utcnow is None:
        utcnow = (lambda: now) if now else (lambda: datetime.now(timezone.utc))
    now = now or utcnow()
    out = out or sys.stdout
    if args.db != ':memory:':
        os.makedirs(os.path.dirname(args.db) or '.', exist_ok=True)
    conn = db.connect(args.db)
    try:
        return args.func(args, conn, now, out, http_get, utcnow)
    except (manual_events.ManualInputError, db.IdentityConflict, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
