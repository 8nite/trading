"""Canonical WTI M1 CSV conventions shared by the backfill toolchain.

Format (matches US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv):
    Date,Time,Open,High,Low,Close,Tick volume
    2025.03.02,23:00:00,69.867,70.06,69.845,70.05,65
GMT+0 (no DST), ascending, unique timestamps. LF line endings.
"""
from __future__ import annotations

import datetime as dt

HEADER = "Date,Time,Open,High,Low,Close,Tick volume"

UTC = dt.timezone.utc

# Dukascopy light sweet crude session shape observed in the canonical files:
#   - daily maintenance break: no minutes with GMT hour == 21
#   - Friday close at 20:59, Sunday reopen at 22:00 (weekend gap Fri21 -> Sun22)
MAINTENANCE_HOUR_GMT = 21

# Backfill window: first minute missing from the 2025 file .. last minute before
# the 2026 feed file begins (its own first row is preserved by upsert-only merge).
GAP_START = dt.datetime(2025, 5, 27, 0, 0, tzinfo=UTC)      # first missing minute
GAP_END_EXCLUSIVE = dt.datetime(2026, 4, 2, 0, 0, tzinfo=UTC)  # fetch through Apr 1 inclusive


def parse_ts(date_str: str, time_str: str) -> dt.datetime:
    """Parse 'YYYY.MM.DD' + 'HH:MM:SS' as UTC."""
    return dt.datetime.strptime(f"{date_str} {time_str}", "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)


def format_row(ts: dt.datetime, o, h, l, c, v) -> str:
    """Render one canonical CSV data line."""
    return (
        f"{ts.strftime('%Y.%m.%d')},{ts.strftime('%H:%M:%S')},"
        f"{o},{h},{l},{c},{v}"
    )


def iter_days(start_exclusive_or_inclusive: dt.datetime, end_exclusive: dt.datetime):
    """Yield UTC calendar days covering [start .. end)."""
    d = start_exclusive_or_inclusive.astimezone(UTC).date()
    last = (end_exclusive.astimezone(UTC) - dt.timedelta(microseconds=1)).date()
    while d <= last:
        yield d
        d += dt.timedelta(days=1)


def day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """UTC [start, end) instants of a calendar day."""
    start = dt.datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + dt.timedelta(days=1)


def expected_session_minutes(day: dt.date) -> int | None:
    """Expected minute count for a normal (holiday-free) trading day.

    Returns None for Saturday (market closed). A normal full weekday has the
    22:00->20:59 session (1380 minutes); a normal Sunday opens at 22:00
    (120 minutes).
    """
    wd = day.weekday()  # Mon=0 .. Sun=6
    if wd == 5:  # Saturday
        return None
    if wd == 6:  # Sunday
        return 120  # 22:00..23:59
    return 1380  # 00:00..20:59 + 22:00..23:59
