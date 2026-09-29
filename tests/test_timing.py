"""
Catalyst timing tags (ADR 0001 §5, "Catalyst timing versus a move"; Milestone 4). Offline; the
session times come from config/exchanges.yaml and the holiday files.
"""

from datetime import date

import pytest

from src.compute.timing import TAG_TEXT, move_window, timing_tag
from tests.support import CALENDARS

NSE, NYSE = CALENDARS['NSE'], CALENDARS['NYSE']
D = date(2026, 9, 22)                              # Tuesday; D-1 Monday 09-21; D-2 Friday 09-18


def test_nse_move_and_evidence_windows():
    w = move_window(NSE, D)
    assert (w.session_date, w.prev_session_date) == ('2026-09-22', '2026-09-21')
    assert w.prev_close == '2026-09-21T10:00:00Z'  # 15:30 IST
    assert w.open == '2026-09-22T03:45:00Z'        # 09:15 IST
    assert w.close == w.evidence_end == '2026-09-22T10:00:00Z'
    assert w.evidence_start == '2026-09-18T10:00:00Z'   # close of the session before D-1


@pytest.mark.parametrize('published_at, tag', [
    ('2026-09-18T09:00:00Z', 'before_window'),     # before the evidence window too (evidence.py filters it)
    ('2026-09-21T10:00:00Z', 'before_window'),     # exactly close(D-1)
    ('2026-09-21T10:00:01Z', 'pre_open'),
    ('2026-09-22T03:10:00Z', 'pre_open'),          # 08:40 IST, case A1
    ('2026-09-22T03:44:59Z', 'pre_open'),
    ('2026-09-22T03:45:00Z', 'during_session'),    # exactly open(D)
    ('2026-09-22T10:00:00Z', 'during_session'),    # exactly close(D)
    ('2026-09-22T10:00:01Z', 'after_close'),
    (None, None),
])
def test_tags_at_the_boundaries(published_at, tag):
    assert timing_tag(published_at, move_window(NSE, D)) == tag


def test_us_times_follow_daylight_saving():
    w = move_window(NYSE, date(2026, 11, 2))       # first Monday after DST ends on 2026-11-01
    assert w.prev_close == '2026-10-30T20:00:00Z'  # Friday 16:00 EDT
    assert w.open == '2026-11-02T14:30:00Z'        # Monday 09:30 EST
    assert timing_tag('2026-11-02T14:00:00Z', w) == 'pre_open'
    assert timing_tag('2026-11-02T20:30:00Z', w) == 'during_session'  # 15:30 EST; in EDT it would be after
    assert timing_tag('2026-11-02T21:00:01Z', w) == 'after_close'


def test_early_close_ends_the_window_early():
    w = move_window(NYSE, date(2026, 11, 27))      # day after Thanksgiving, closes 13:00 EST
    assert w.close == '2026-11-27T18:00:00Z' and w.prev_session_date == '2026-11-25'
    assert timing_tag('2026-11-27T18:30:00Z', w) == 'after_close'   # 13:30 EST: after this close


def test_session_with_unpublished_times_leaves_tags_unknown():
    muhurat = move_window(NSE, date(2026, 11, 8))  # special session, timings not yet notified
    assert (muhurat.open, muhurat.close) == (None, None)
    assert muhurat.evidence_end == '2026-11-08T18:30:00Z'            # end of the day in IST
    assert timing_tag('2026-11-08T06:00:00Z', muhurat) is None
    assert timing_tag('2026-11-06T09:00:00Z', muhurat) == 'before_window'

    after = move_window(NSE, date(2026, 11, 9))    # D-1 is the Muhurat session: close(D-1) unknown
    assert after.prev_close is None
    assert timing_tag('2026-11-09T03:00:00Z', after) is None         # pre-open or before? cannot tell
    assert timing_tag('2026-11-09T10:30:00Z', after) == 'after_close'
    assert TAG_TEXT[None].startswith('Timing unknown')


def test_move_window_refuses_a_closed_day():
    with pytest.raises(ValueError, match='closed on 2026-09-19'):
        move_window(NSE, date(2026, 9, 19))
