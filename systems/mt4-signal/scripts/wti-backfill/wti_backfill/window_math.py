"""Date-window math for the WTI M1 backfill.

The gap window is [GAP_START .. GAP_END_EXCLUSIVE). Bulk fetches are issued in
bounded day-chunks; per-day coverage is bucketed from the fetched rows so
zero-byte / short days can be re-fetched via the jetta fallback.
"""
from __future__ import annotations

import datetime as dt

from .canonical import UTC, iter_days, day_bounds, expected_session_minutes

# Max calendar days per dukascopy-node bulk call. Small chunks keep any single
# HTTP hiccup cheap to retry and make cache reuse granular.
CHUNK_DAYS = 10


def chunk_window(
    start_inclusive: dt.datetime, end_exclusive: dt.datetime, chunk_days: int = CHUNK_DAYS
) -> list[tuple[dt.datetime, dt.datetime]]:
    """Split [start, end) into consecutive <=chunk_days UTC day chunks.

    Chunks are aligned to midnight UTC. The last chunk may be shorter.
    """
    if end_exclusive <= start_inclusive:
        return []
    chunks = []
    cur = start_inclusive.astimezone(UTC)
    step = dt.timedelta(days=chunk_days)
    while cur < end_exclusive:
        nxt = min(cur + step, end_exclusive)
        chunks.append((cur, nxt))
        cur = nxt
    return chunks


def days_in_range(start_inclusive: dt.datetime, end_exclusive: dt.datetime) -> list[dt.date]:
    """UTC calendar days touched by [start, end)."""
    return list(iter_days(start_inclusive, end_exclusive))


def short_days(rows_by_day: dict[dt.date, int]) -> list[dt.date]:
    """Days whose minute count is below the normal-session expectation.

    Saturdays are never reported (market closed). Sundays are expected at 120
    minutes (22:00 open); weekdays at 1380 (21:00 maintenance hour excluded).
    """
    flagged = []
    for day in sorted(rows_by_day):
        expected = expected_session_minutes(day)
        if expected is None:
            continue
        if rows_by_day.get(day, 0) < expected:
            flagged.append(day)
    return flagged


def trading_week_counts(days: set[dt.date]) -> dict[tuple[int, int], int]:
    """Count present days per ISO week for a 5-6-day-per-week sanity check.

    Returns {(iso_year, iso_week): n_present_days}. Sundays count as present
    days (short session).
    """
    counts: dict[tuple[int, int], int] = {}
    for d in days:
        key = d.isocalendar()[:2]
        counts[key] = counts.get(key, 0) + 1
    return counts


def day_slice(rows_ms: list[int], day: dt.date) -> tuple[int, int] | None:
    """Return (lo_ms, hi_ms) bounds of a UTC day within a sorted ms list, or None."""
    lo, hi = day_bounds(day)
    lo_ms = int(lo.timestamp() * 1000)
    hi_ms = int(hi.timestamp() * 1000)
    import bisect

    i = bisect.bisect_left(rows_ms, lo_ms)
    j = bisect.bisect_left(rows_ms, hi_ms)
    if i >= j:
        return None
    return rows_ms[i], rows_ms[j - 1]
