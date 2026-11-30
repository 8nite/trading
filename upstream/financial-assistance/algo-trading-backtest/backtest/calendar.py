"""Explicit US-equity session rows for deterministic replay.

The live Alpaca calendar returns rows with an actual close.  Backtests keep
the same shape instead of passing bare date strings, which is important for
half-days such as the Friday after Thanksgiving and Christmas Eve.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable

FULL_CLOSE = time(16, 0)
HALF_CLOSE = time(13, 0)


def _date_value(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _is_half_day(day: date) -> bool:
    # The US equity calendar's recurring early closes used by the replay
    # window.  Dates are explicit here so no timezone/date-library fallback
    # can silently turn an early close into 16:00 ET.
    if day.month == 11 and day.weekday() == 4:
        # Fourth Friday in November, the day after Thanksgiving.
        return 22 <= day.day <= 28
    if (day.month == 12 and day.day == 24 and day.weekday() < 5
            and date(day.year, 12, 25).weekday() < 5):
        return True
    if (day.month == 7 and day.day == 3 and day.weekday() < 5
            and date(day.year, 7, 4).weekday() == 5):
        return True
    return False


def _easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday using the integer Meeus algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f, g = divmod((b + 8) // 25, 4)
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed_fixed_holiday(day: date, month: int, day_of_month: int) -> bool:
    """Whether a fixed-date holiday is observed on ``day``."""
    for year in (day.year - 1, day.year, day.year + 1):
        holiday = date(year, month, day_of_month)
        if holiday.weekday() < 5 and day == holiday:
            return True
        if holiday.weekday() == 6 and day == holiday + timedelta(days=1):
            return True
        # July 4 falling on Saturday is the NYSE's recurring July 3
        # early-close case, not a full closure; _is_half_day handles it.
        if (holiday.weekday() == 5 and not (month == 7 and day_of_month == 4)
                and day == holiday - timedelta(days=1)):
            return True
    return False


def _is_us_equity_holiday(day: date) -> bool:
    """Return recurring NYSE full-closure dates needed by replay windows."""
    if _observed_fixed_holiday(day, 1, 1):
        return True
    if day == _easter_sunday(day.year) - timedelta(days=2):
        return True  # Good Friday
    if _observed_fixed_holiday(day, 6, 19) and day.year >= 2022:
        return True  # Juneteenth
    if _observed_fixed_holiday(day, 7, 4):
        return True
    if _observed_fixed_holiday(day, 12, 25):
        return True
    # Third Monday in January/February.
    if day.weekday() == 0 and 15 <= day.day <= 21 and day.month in (1, 2):
        return True
    # Last Monday in May.
    if day.weekday() == 0 and day.month == 5 and day.day >= 25:
        return True
    # First Monday in September.
    if day.weekday() == 0 and day.month == 9 and day.day <= 7:
        return True
    # Fourth Thursday in November.
    if day.weekday() == 3 and 22 <= day.day <= 28 and day.month == 11:
        return True
    return False


def explicit_session_rows(values: Iterable[date | datetime | str]) -> list[dict]:
    """Return sorted ``{"date": YYYY-MM-DD, "close": time}`` rows."""
    rows = []
    for value in values:
        day = _date_value(value)
        if day.weekday() >= 5 or _is_us_equity_holiday(day):
            continue
        rows.append({
            "date": day.isoformat(),
            "close": HALF_CLOSE if _is_half_day(day) else FULL_CLOSE,
        })
    return sorted(rows, key=lambda row: row["date"])
