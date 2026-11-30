"""Tests for the 2026-region intraday hole inventory (VAL-DATA-021 disclosure).

Synthetic fixtures only — fast and offline. The classifier must:
  - treat routine CME maintenance-boundary gaps (missing hour starts 20:59 GMT
    in US DST / 21:59 GMT in standard time, 60-75 min long) as NOT holes;
  - count every other >=5-minute gap as a hole (including long gaps that
    merely END at the maintenance reopen — the maintenance hour swallowed by
    a bigger hole is part of the hole);
  - track sub-5-minute non-maintenance gaps separately as micro-dropouts;
  - define the region as [first day with rows on/after 2026-04-01 ..
    last day with rows], reporting calendar days and weekdays both with and
    without rows.
"""
from __future__ import annotations

import datetime as dt

import pytest

from wti_backfill.holes_2026 import (
    HOLE_MIN_MINUTES,
    analyse_region_holes,
    day_stamps,
)

UTC = dt.timezone.utc


def T(day: str, hh: int, mm: int) -> dt.datetime:
    y, mo, d = map(int, day.split("-"))
    return dt.datetime(y, mo, d, hh, mm, tzinfo=UTC)


def mk(day: str, minutes: list[tuple[int, int]]) -> list[dt.datetime]:
    """Stamps for one day from (hour, minute) pairs."""
    return [T(day, h, m) for h, m in minutes]


def session(day: str, start=("00", "00"), end=(23, 59)) -> list[dt.datetime]:
    """Full 1440-minute day except a routine 21:00-GMT maintenance hour."""
    h0, m0 = int(start[0]), int(start[1])
    out = []
    t = T(day, h0, m0)
    last = T(day, end[0], end[1])
    while t <= last:
        if not (t.hour == 21):  # routine missing 21:00 GMT hour (EDT era)
            out.append(t)
        t += dt.timedelta(minutes=1)
    return out


def test_hole_min_constant():
    assert HOLE_MIN_MINUTES == 5


def test_maintenance_only_day_is_not_affected():
    stamps = session("2026-07-01")
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 7, 1): stamps})
    assert res["days"][0]["affected"] is False
    assert res["days"][0]["missing_minutes"] == 0
    assert res["totals"]["affected_weekdays"] == 0


def test_recurring_morning_hole_detected():
    # 05:59 -> 12:20 hole (May-2026 pattern): missing minutes strictly between.
    stamps = [t for t in session("2026-05-06")
              if not (T("2026-05-06", 5, 59) < t < T("2026-05-06", 12, 20))]
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 5, 6): stamps})
    day = res["days"][0]
    assert day["affected"] is True
    assert day["holes"] == [["05:59", "12:20", 380]]
    assert day["missing_minutes"] == 380


def test_gap_swallowing_maintenance_counts_whole():
    # 18:14 -> 22:00 hole contains the 21:00 maintenance hour; counted whole.
    lo, hi = T("2026-05-25", 18, 14), T("2026-05-25", 22, 0)
    stamps = [t for t in session("2026-05-25") if not (lo < t < hi)]
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 5, 25): stamps})
    day = res["days"][0]
    assert day["holes"] == [["18:14", "22:00", 225]]
    assert day["missing_minutes"] == 225
    assert day["affected"] is True


def test_micro_dropout_only_day_census_not_affected():
    # Single 2-minute dropout 23:53 -> 23:55 (strictly-missing 23:54).
    stamps = [t for t in session("2026-06-29") if t != T("2026-06-29", 23, 54)]
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 6, 29): stamps})
    day = res["days"][0]
    assert day["affected"] is False          # < HOLE_MIN_MINUTES
    assert day["micro_gaps"] == [["23:53", "23:55", 1]]
    assert res["micro_total"]["gap_count"] == 1
    assert res["micro_total"]["minutes"] == 1


def test_est_winter_boundary_also_routine():
    # Standard-time morning: missing hour is 22:00 GMT, boundary starts 21:59.
    stamps = []
    t = T("2026-01-05", 0, 0)
    last = T("2026-01-05", 23, 59)
    while t <= last:
        if not (t.hour == 22):
            stamps.append(t)
        t += dt.timedelta(minutes=1)
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 1, 5): stamps})
    assert res["days"][0]["affected"] is False


def test_region_definition_and_absent_weekdays():
    # Two days only: one full weekday, one Saturday (never a weekday), plus an
    # absent Friday (rows nowhere) must be reported.
    d1 = session("2026-04-01")                       # Wednesday
    sat = mk("2026-04-04", [(23, 0)])                # Saturday open stub
    per_day = {dt.date(2026, 4, 1): d1, dt.date(2026, 4, 4): sat}
    res = analyse_region_holes(sorted(per_day), per_day)
    assert res["region"]["calendar_days"] == 4       # Apr 1..Apr 4
    assert res["region"]["weekdays"] == 3            # Wed,Thu,Fri calendar weekdays
    assert res["region"]["weekdays_with_rows"] == 1
    assert res["absent_weekdays"] == ["2026-04-02", "2026-04-03"]


def test_day_stamps_splits_and_sorts():
    a = [T("2026-04-01", 23, 59), T("2026-04-01", 0, 0), T("2026-04-02", 0, 1)]
    per = day_stamps(a)
    assert list(per) == [dt.date(2026, 4, 1), dt.date(2026, 4, 2)]
    assert per[dt.date(2026, 4, 1)] == [T("2026-04-01", 0, 0), T("2026-04-01", 23, 59)]


@pytest.mark.parametrize("start,end,expected", [
    ((5, 59), (11, 20), 320),   # 2026-07-08 outage: strictly-between count
])
def test_strict_minute_convention(start, end, expected):
    day = "2026-07-08"
    lo, hi = T(day, *start), T(day, *end)
    stamps = [t for t in session(day) if not (lo < t < hi)]
    res = analyse_region_holes([t.date() for t in stamps], {dt.date(2026, 7, 8): stamps})
    day_res = res["days"][0]
    assert day_res["holes"][0][2] == expected
