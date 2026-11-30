"""2026-region intraday hole inventory (VAL-DATA-021 disclosure addendum).

The live signal-api 2026 WTI feed carries widespread intraday collection-loss
holes that $MERGED inherits verbatim (merge innocence proven byte-for-byte by
the full overlap join in `validate`). This module classifies and enumerates
them. It is DISCLOSURE tooling only: nothing here writes data files.

Classification (mirrors the validator's round-1 audit so numbers reconcile):
  - routine CME maintenance: the missing hour is 21:00 GMT during US daylight
    time (gap starts at 20:59) or 22:00 GMT during standard time (starts
    21:59); 60..75 min including late reopens. NOT a hole.
  - a gap >= HOLE_MIN_MINUTES that is not routine maintenance is a HOLE.
    A longer gap that merely ENDS at a maintenance reopen (e.g. 18:14 -> 22:00)
    counts whole — the swallowed maintenance hour is part of the loss.
  - shorter non-maintenance gaps are MICRO-DROPOUTS (tracked separately,
    e.g. the recurring 23:53->23:55 pattern).

Region definition: from the first day with rows on/after SEAM_DAY to the last
day with rows (the merged series' live tail). Weekday totals count calendar
weekdays in that span; days without any row are listed as absent weekdays.

Minute convention: missing minutes are those STRICTLY BETWEEN two consecutive
present stamps, i.e. gap [a, b) minus minute a == b - a - 1 minutes; window
strings are inclusive of both boundary stamps for readability.
"""
from __future__ import annotations

import datetime as dt

SEAM_DAY = dt.date(2026, 4, 1)

HOLE_MIN_MINUTES = 5          # below this a non-maintenance gap is a micro-dropout
MAINT_MIN, MAINT_MAX = 60, 75 # routine maintenance-hour gap length incl. late reopen

# Missing-minute slots present on >50% of affected-region days (from the M1
# validation round-1 audit): the recurring morning-loss band. Used ONLY as an
# annotation on per-day holes whose start falls inside it.
RECURRING_PATTERN = ("05:59", "12:20")


def day_stamps(stamps: list[dt.datetime]) -> dict[dt.date, list[dt.datetime]]:
    """Group sorted-or-unsorted stamps by date; each bucket ascending."""
    per: dict[dt.date, list[dt.datetime]] = {}
    for t in sorted(stamps):
        per.setdefault(t.date(), []).append(t)
    return per


def _is_routine_maintenance(a: dt.datetime, missed: int) -> bool:
    if not (MAINT_MIN <= missed <= MAINT_MAX):
        return False
    return (a.hour == 20 and a.minute == 59) or (a.hour == 21 and a.minute == 59)


def analyse_day(stamps: list[dt.datetime]) -> dict:
    """Holes + micro-dropouts + row count for one day's ascending stamps."""
    holes: list[tuple[str, str, int]] = []
    micro: list[tuple[str, str, int]] = []
    prev = None
    for t in stamps:
        if prev is not None:
            missed = round((t - prev).total_seconds() / 60) - 1
            if missed > 0:
                entry = (prev.strftime("%H:%M"), t.strftime("%H:%M"), missed)
                if _is_routine_maintenance(prev, missed):
                    pass
                elif missed >= HOLE_MIN_MINUTES:
                    holes.append(entry)
                else:
                    micro.append(entry)
        prev = t
    return {
        "rows": len(stamps),
        "holes": [list(h) for h in holes],
        "micro_gaps": [list(m) for m in micro],
        "missing_minutes": sum(h[2] for h in holes),
    }


def analyse_region_holes(region_dates: list[dt.date], per_day_stamps: dict[dt.date, list[dt.datetime]]) -> dict:
    """Full region roll-up.

    region_dates: dates that define the span (first..last used). Absent
    weekdays are calendar weekdays inside the span with no stamps at all.
    """
    first, last = min(region_dates), max(region_dates)
    calendar_days = (last - first).days + 1

    days_out = []
    absent_weekdays = []
    d = first
    while d <= last:
        stamps = per_day_stamps.get(d, [])
        if not stamps:
            info = {"date": str(d), "dow": d.weekday(), "rows": 0,
                    "holes": [], "micro_gaps": [], "missing_minutes": 0,
                    "affected": False}
            if d.weekday() < 5:
                absent_weekdays.append(str(d))
                info["absent_weekday"] = True
            days_out.append(info)
        else:
            info = analyse_day(stamps)
            info["date"] = str(d)
            info["dow"] = d.weekday()
            info["affected"] = info["missing_minutes"] > 0
            days_out.append(info)
        d += dt.timedelta(days=1)

    weekdays = sum(1 for i in range(calendar_days) if (first + dt.timedelta(days=i)).weekday() < 5)
    weekdays_with_rows = sum(1 for x in days_out if x["rows"] > 0 and x["dow"] < 5)
    weekday_days = [x for x in days_out if x["dow"] < 5]
    affected_weekdays = sum(1 for x in weekday_days if x["affected"])

    micro_gap_count = sum(len(x["micro_gaps"]) for x in days_out)
    micro_minutes = sum(m[2] for x in days_out for m in x["micro_gaps"])
    days_with_micro = sum(1 for x in days_out if x["micro_gaps"])

    return {
        "region": {
            "first_day": str(first),
            "last_day": str(last),
            "calendar_days": calendar_days,
            "weekdays": weekdays,
            "weekdays_with_rows": weekdays_with_rows,
        },
        "totals": {
            "affected_weekdays": affected_weekdays,
            "hole_minutes_on_affected_weekdays": sum(
                x["missing_minutes"] for x in weekday_days if x["affected"]),
            "all_hole_minutes": sum(x["missing_minutes"] for x in days_out),
        },
        "micro_total": {
            "gap_count": micro_gap_count,
            "minutes": micro_minutes,
            "days_with_micro_gaps": days_with_micro,
        },
        "absent_weekdays": absent_weekdays,
        "recurring_pattern_annotation": (
            f"morning band {RECURRING_PATTERN[0]}->{RECURRING_PATTERN[1]} dominates May 2026"),
        "days": days_out,
    }
