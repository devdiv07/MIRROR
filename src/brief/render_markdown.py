"""
Render a brief as Markdown (ADR 0001 §8, §9; Milestone 4). render(brief) is a pure function of the
assembled Brief (src/brief/assemble.py): the same brief always gives the same text.

Layout (ADR §9): the two times and what is not covered; sources; what changed; unusual-move cards;
the price status of every stock; the five coverage groups. Every number in the text is a price
claim printed by src/compute/moves.py with its import, file hash, import time and calculation
trace beside it (ADR §5.1). Stored times are UTC; the header also shows the owner's clock (IST),
and event times are shown in their exchange's timezone.

Wording rules (ADR §8): a label never states a cause. A documented event "preceded or coincided
with the move" and is a possible contributor; a move without evidence says what was checked, or
that coverage was incomplete. No probability or confidence number appears anywhere.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from src.brief.assemble import Brief, SecurityBrief
from src.compute import moves
from src.compute.timing import TAG_TEXT
from src.explain.evidence import SOURCE_NAMES, Explanation
from src.store import db

OWNER_TZ = ZoneInfo('Asia/Kolkata')        # the owner's clock, as in src/cli.py

GROUPS = {
    'checked_with_events': 'Checked, new disclosures above',
    'checked_no_events': 'Checked, no new disclosures',
    'not_checked': 'Not checked',
    'source_failed': 'Source failed',
    'coverage_incomplete': 'Coverage incomplete',
}
BASIS = {'source_timestamp': 'source timestamp', 'source_date_only': 'date only; counted at the end of that day',
         'user_entered': 'entered by you'}


def local(ts: str | None, tz: ZoneInfo) -> str:
    if ts is None:
        return 'unknown time'
    return db.parse_utc(ts).astimezone(tz).strftime('%Y-%m-%d %H:%M:%S %Z')


def _name(source: str) -> str:
    return SOURCE_NAMES.get(source, source)


def _event_line(e: dict, tz: ZoneInfo, *, tag: str | None = None, show_tag: bool = False) -> str:
    missing = [k for k in ('url', 'published_at', 'published_basis', 'first_seen_at') if not e.get(k)]
    head = f"**{e['event_type']}** \"{e['subject']}\""
    if show_tag:
        head = f"{TAG_TEXT[tag]}: {head}"
    if missing:
        return f"{head} · incomplete record (no {', '.join(missing)}): not shown as evidence · event #{e['event_id']}"
    assumed = ', time zone assumed IST' if e.get('tz_assumed') else ''
    version = f" · version {e['version']}" if e.get('version', 1) > 1 else ''
    return (f"{head} · published {local(e['published_at'], tz)} ({BASIS[e['published_basis']]}{assumed})"
            f" · first seen {e['first_seen_at']} · [source]({e['url']}) · event #{e['event_id']}{version}")


THROUGH_ORIGIN = {
    'given': 'set with --through',
    'sec': 'the cutoff of the last SEC EDGAR check',
    'check': 'the end of the latest check; there is no SEC EDGAR check yet',
    'as_of': 'the knowledge time; no check is recorded yet',
}


def _header(b: Brief) -> list[str]:
    tail = (f"after {b.through} through {b.as_of}: no source was checked for this period. Events MIRROR already"
            f" holds from it are listed as after the coverage window and count toward no coverage state"
            if b.through < b.as_of else 'none: the coverage time equals the knowledge time')
    origin = (f"from the end of brief #{b.previous['brief_id']}" if b.previous
              else 'first brief: the 24 hours before the coverage time')
    return [
        f"# MIRROR brief · {local(b.as_of, OWNER_TZ)}",
        '',
        'This brief has two times. What MIRROR knows is read as of the knowledge time; what was checked'
        ' ends at the coverage time.',
        '',
        '| | |',
        '|---|---|',
        f"| **Knowledge as of** | {local(b.as_of, OWNER_TZ)} ({b.as_of}): records MIRROR had stored by then |",
        f"| **Coverage time** | {local(b.through, OWNER_TZ)} ({b.through}), {THROUGH_ORIGIN[b.through_origin]}:"
        f" the disclosure window ends here. Whether each source was checked up to it is under Coverage |",
        f"| **Disclosure window** | after {b.since} through {b.through} ({origin}) |",
        f"| **Not covered** | {tail} |",
    ]


def _sources(b: Brief) -> list[str]:
    out = ['## Sources', '']
    sec = b.sources.get('SEC_EDGAR')
    if sec is not None:
        last = sec['last']
        if last is None:
            out.append('- **SEC EDGAR:** never fetched by the knowledge time.')
        elif last['status'] == 'failed':
            out.append(f"- **SEC EDGAR: failed** at {last['finished_at']} ({last['error'] or 'no error text'});"
                       f" last success {sec['last_ok'] or 'never'}.")
        else:
            out.append(f"- **SEC EDGAR:** last run {last['status']}, cutoff {last['started_at']}, finished"
                       f" {last['finished_at']}; last success {sec['last_ok'] or 'never'}.")
    nse = b.sources.get('MANUAL_NSE')
    if nse is not None:
        last = nse['last']
        imported = (f"last manual event import {last['finished_at']} ({last['status']})" if last
                    else 'no manual event import yet')
        out.append(f"- **NSE:** manual entry only; India automation is unresolved (ADR 0002). Coverage is what"
                   f" you recorded with `checked NSE`. {imported[0].upper() + imported[1:]}.")
    prices = b.sources.get('PRICES') or []
    if prices:
        upstream = sorted({p['declared_vendor'] if (p['declared_vendor'] != 'unknown' or p['declared_source_url'])
                           else 'unknown' for p in prices})
        out.append(f"- **Prices:** {len(prices)} file(s) imported by the knowledge time, latest"
                   f" {prices[-1]['imported_at']} ({prices[-1]['file_name']}). Upstream: {', '.join(upstream)}.")
    else:
        out.append('- **Prices:** no price file imported by the knowledge time.')
    return out


def _what_changed(b: Brief) -> list[str]:
    out = ['## What changed', '']
    any_events = False
    for s in b.securities:
        tz = ZoneInfo(s.security['timezone'])
        if not (s.window_events or s.late_events or s.tail_events):
            continue
        any_events = True
        out += [f"### {s.security['security_key']} — {s.security['name']}", '']
        out += [f"- {_event_line(e, tz)}" for e in s.window_events]
        if s.late_events:
            out += ['', f"Recorded or revised after brief #{b.previous['brief_id']}, published before this window:", '']
            out += [f"- {_event_line(e, tz)}" for e in s.late_events]
        if s.tail_events:
            out += ['', 'After the coverage window (known, but no source was checked for this period):', '']
            out += [f"- {_event_line(e, tz)}" for e in s.tail_events]
        out.append('')
    if not any_events:
        out += ['No disclosures for any watched stock in the window. The coverage groups below say what was'
                ' checked.', '']
    return out


def _label_text(x: Explanation) -> str:
    checked = '; '.join(f"{_name(c.source)} {c.detail.split(': ')[0]}" for c in x.coverage)
    incomplete = [c for c in x.coverage if c.state not in ('checked_with_events', 'checked_no_events')]
    what = '; '.join({'not_checked': f"{_name(c.source)} was not checked",
                      'source_failed': f"{_name(c.source)} failed",
                      'coverage_incomplete': f"{_name(c.source)} was only partly checked"}[c.state]
                     for c in incomplete) or 'a record in the window is incomplete'
    return {
        'documented_event': 'A documented event preceded or coincided with the move. It is a possible contributor,'
                            ' not a verified cause.',
        'multiple_factors': 'A documented event preceded or coincided with the move, and other factors also apply'
                            ' (see Competing factors). Each is a possible contributor; none is a verified cause.',
        'plausible_association': 'Only an other disclosure preceded or coincided with the move. It is a possible'
                                 ' association, not an explanation.',
        'no_verified_explanation_yet': f"No verified explanation yet. Every required source was checked for this"
                                       f" window ({checked}), and no qualifying official event was found.",
        'no_evidence_coverage_incomplete': f"No explanation found, but {what} for this window. This does not mean"
                                           f" nothing happened.",
    }[x.label]


def _card(s: SecurityBrief) -> list[str]:
    sec, m = s.security, s.move
    tz = ZoneInfo(sec['timezone'])
    x = s.explanation
    title = f"### {sec['security_key']} — {sec['name']} · session {s.session_date}"
    if m.status == 'held':
        return [title + ' · HELD', ''] + [f"- {line}" for line in moves.price_claim_lines(m)] + ['']
    if x is None:                                # no label can be given: say why, show only the facts
        return ([title, '', f"> ⚠ EVIDENCE NOT EVALUATED: {s.note}", '', '**Observed facts**', '']
                + [f"- {line}" for line in moves.price_claim_lines(m)]
                + [f"- {line}" for line in moves.relative_claim_lines(s.relative)] + [''])
    out = [f"{title} · explanation #{x.explanation_id}", '']
    if x.banner:
        out += [f"> {line}" for line in x.banner] + ['']
    pct, origin = s.trigger
    out += [f"**Observed facts** (move trigger {pct:g}%, {'this stock' if origin == 'stock' else 'watchlist default'})",
            '']
    out += [f"- {line}" for line in moves.price_claim_lines(m)]
    out += [f"- {line}" for line in moves.relative_claim_lines(s.relative)]
    w = x.window
    out += ['', f"**Evidence** (searched {local(w.evidence_start, tz)} to {local(w.evidence_end, tz)}: from the"
                f" close before the previous session to this session's close)", '']
    before = x.before
    out += [f"- {_event_line(i.event, tz, tag=i.tag, show_tag=True)}"
            + (' · possible contributor, not a verified cause' if i.role == 'documented' else '')
            for i in before] or ['- Nothing preceded or coincided with the move.']
    out += ['', f"**Evidence label: `{x.label}`.** {_label_text(x)}", '']
    if x.after:
        out += ['**Reported after the move**', '']
        out += [f"- {_event_line(i.event, tz, tag=i.tag, show_tag=True)}" for i in x.after] + ['']
    out += ['**Competing factors**', '']
    out += [f"- {c}" for c in x.competing] or ['- None found.']
    thesis = sec.get('thesis')
    if thesis:
        horizon = f" (horizon {sec['horizon']})" if sec.get('horizon') else ''
        out += ['', f"**Thesis**{horizon}: \"{thesis}\". Whether this move bears on it is your judgement:"
                    f" `python -m src.cli feedback explanation {x.explanation_id} relevant` (or `not_relevant`,"
                    f" `wrong_attribution`)."]
    else:
        out += ['', f"**Thesis:** none saved for this stock. Feedback: `python -m src.cli feedback explanation"
                    f" {x.explanation_id} relevant` (or `not_relevant`, `wrong_attribution`)."]
    out += ['', '**Missing information**', ''] + [f"- {line}" for line in x.missing] + ['']
    return out


def _cards(b: Brief) -> list[str]:
    cards = b.cards
    out = ['## Unusual moves', '']
    if not cards:
        return out + ['No watched stock crossed its move trigger in its latest session.', '']
    for s in cards:
        out += _card(s)
    return out


def _price_line(s: SecurityBrief) -> str:
    key = s.security['security_key']
    if s.move is None:
        return f"- {key}: no move ({s.note})"
    m, (pct, origin) = s.move, s.trigger
    when = f"session {s.session_date}, prices as of {m.price_as_of or 'none'}"
    if m.status == 'computed':
        if s.card and s.explanation is None:
            what = 'card above; evidence not evaluated'
        elif s.card:
            what = f"card above (explanation #{s.explanation.explanation_id})"
        elif pct is None:
            what = 'computed; no move trigger set (see `moves`)'
        else:
            what = (f"computed; below the {pct:g}% trigger ({'this stock' if origin == 'stock' else 'default'}),"
                    f" no card (see `moves`)")
    elif m.status == 'held':
        what = 'held above: check corporate actions'
    else:
        what = moves.price_claim_lines(m)[0]
    return f"- {key}: {when}: {what}"


def _prices(b: Brief) -> list[str]:
    return ['## Prices', ''] + [_price_line(s) for s in b.securities] + ['']


def _coverage(b: Brief) -> list[str]:
    out = [f"## Coverage: disclosure window after {b.since} through {b.through}", '',
           'Each watched stock appears once per required source.', '']
    for state in GROUPS:                      # the ADR §9 order
        rows = [(s, c) for s in b.securities for c in s.coverage if c.state == state]
        out += [f"### {GROUPS[state]} ({len(rows)})", '']
        out += [f"- {s.security['security_key']} — {s.security['name']} · {_name(c.source)} · {c.detail}"
                for s, c in rows] or ['- none']
        out.append('')
    return out


def render(b: Brief) -> str:
    lines = (_header(b) + [''] + _sources(b) + [''] + _what_changed(b) + _cards(b) + _prices(b) + _coverage(b)
             + ['---', '', f"Calculation: {b.calc_version}."])
    return '\n'.join(lines).rstrip('\n') + '\n'
