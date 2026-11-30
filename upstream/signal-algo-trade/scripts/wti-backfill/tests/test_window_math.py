"""Unit tests: date-window math for the WTI backfill."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wti_backfill.canonical import expected_session_minutes, iter_days
from wti_backfill.window_math import chunk_window, days_in_range, short_days, trading_week_counts

UTC = dt.timezone.utc


class TestChunkWindow:
    def test_exact_multiple(self):
        start = dt.datetime(2025, 5, 27, tzinfo=UTC)
        end = dt.datetime(2025, 6, 6, tzinfo=UTC)  # exactly 10 days later
        chunks = chunk_window(start, end, chunk_days=10)
        assert len(chunks) == 1
        assert chunks[0] == (start, end)

    def test_remainder_chunk(self):
        start = dt.datetime(2025, 5, 27, tzinfo=UTC)
        end = dt.datetime(2025, 6, 3, tzinfo=UTC)  # 7 days
        chunks = chunk_window(start, end, chunk_days=5)
        assert len(chunks) == 2
        assert chunks[0][1] == chunks[1][0]  # contiguous, no overlap/gap
        assert (chunks[1][1] - chunks[1][0]) == dt.timedelta(days=2)

    def test_full_gap_window_tiles_exactly(self):
        start = dt.datetime(2025, 5, 27, tzinfo=UTC)
        end = dt.datetime(2026, 4, 2, tzinfo=UTC)
        chunks = chunk_window(start, end, chunk_days=10)
        # tiling must be contiguous and cover [start, end)
        assert chunks[0][0] == start
        assert chunks[-1][1] == end
        for (_, b), (c, _) in zip(chunks, chunks[1:]):
            assert b == c
        covered = sum((b - a).total_seconds() for a, b in chunks)
        assert covered == (end - start).total_seconds()

    def test_empty_window(self):
        d = dt.datetime(2025, 6, 1, tzinfo=UTC)
        assert chunk_window(d, d) == []
        assert chunk_window(d, d - dt.timedelta(days=1)) == []


class TestDaysInRange:
    def test_count(self):
        days = days_in_range(dt.datetime(2025, 5, 27, tzinfo=UTC),
                             dt.datetime(2025, 6, 2, tzinfo=UTC))
        assert len(days) == 6
        assert days[0] == dt.date(2025, 5, 27)
        assert days[-1] == dt.date(2025, 6, 1)


class TestExpectedSession:
    def test_saturday_none(self):
        # 2025-11-15 was a Saturday
        assert expected_session_minutes(dt.date(2025, 11, 15)) is None

    def test_weekday_1380(self):
        assert expected_session_minutes(dt.date(2025, 11, 14)) == 1380

    def test_sunday_short(self):
        assert expected_session_minutes(dt.date(2025, 11, 16)) == 120

    def test_iter_days_spans_months(self):
        n = sum(1 for _ in iter_days(dt.datetime(2025, 11, 30, tzinfo=UTC),
                                     dt.datetime(2025, 12, 2, tzinfo=UTC)))
        assert n == 2  # Nov 30 + Dec 1 (UTC day alignment)


class TestShortDays:
    def test_flags_empty_and_short_but_not_complete(self):
        tue = dt.date(2025, 11, 11)   # Tue -> 1380 expected
        wed = dt.date(2025, 11, 12)   # Wed -> 1380 expected
        sat = dt.date(2025, 11, 15)   # closed
        counts = {tue: 1380, wed: 500, sat: 0}
        flagged = short_days(counts)
        assert flagged == [wed]

    def test_never_flags_saturdays(self):
        sat = dt.date(2025, 11, 15)
        assert short_days({sat: 0}) == []

    def test_flags_missing_day_as_zero(self):
        tue = dt.date(2025, 11, 11)
        assert short_days({tue: 0}) == [tue]


class TestWeekCounts:
    def test_five_to_six_days_per_week(self):
        week = {dt.date(2025, 11, d) for d in range(10, 17)}  # Mon 10 .. Sun 16
        counts = trading_week_counts(week)
        assert counts[(2025, 46)] == 7  # all seven calendar dates present
