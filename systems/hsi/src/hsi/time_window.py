"""Time-of-day trading window + expiry safety for HSI options.

HKEX HSI options have very different liquidity profiles throughout the day:
- 9:15-9:35 HKT:  options open 15min BEFORE underlying. Thin, wide spreads.
- 9:30-10:00 HKT: underlying opens; first 15-30min dominated by noise trading.
- 10:00-11:30 HKT: cleaner trends, better for swing entries.
- 12:00-13:00 HKT: lunch break, market closed.
- 14:00-15:30 HKT: afternoon session, US pre-market influence.
- 15:30-16:00 HKT: closing auction forming, wild moves.
- 16:00 HKT on expiry day: expiring contract month closes (not 16:30).
- 17:15-03:00 HKT: AHT, different liquidity regime, US-driven.

This module gates order placement to the two known-good windows, plus
expiry-day safety rules (skip if DTE < 2, skip after 10:00 on Friday for
weekly options).

"absolute_blocks" (9:15-9:35 pre-open noise, 12:00-13:00 lunch close) cannot
be overridden by --force. The motivation: the 09:15-09:35 window is a known
trap (options trade on stale prices, no underlying to anchor), and lunch is
literal market closure. Letting --force punch through these is a foot-gun.
Other blocks (AHT, closing auction) can still be overridden for manual ops.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

HKT = ZoneInfo("Asia/Hong_Kong")
WEEKEND_DAYS = {5, 6}  # Saturday=5, Sunday=6 (Mon=0)

# Absolute blocks that --force CANNOT override. These are market-structure
# realities (pre-open with no underlying, lunch close), not preferences.
# Format: (start_hhmm, end_hhmm, reason)
ABSOLUTE_BLOCKS: list[tuple[str, str, str]] = [
    ("09:15", "09:35", "options open before underlying; first 20min noise (NON-OVERRIDABLE)"),
    ("12:00", "13:00", "lunch break - HKEX closed (NON-OVERRIDABLE)"),
]


@dataclass
class TimeWindowDecision:
    allowed: bool
    reason: str
    current_hkt: str
    weekday: str
    in_window: bool
    in_block: bool
    next_window: str | None  # human-readable
    in_block_absolute: bool = False  # True if in a non-overridable block


def _parse_hhmm(s: str) -> time:
    """Parse 'HH:MM' string to time object."""
    h, m = s.split(":")
    return time(int(h), int(m))


def _fmt_next(dt: datetime) -> str:
    return dt.strftime("%a %H:%M HKT")


def evaluate_trading_window(
    cfg: dict,
    now: datetime | None = None,
) -> TimeWindowDecision:
    """Decide whether the current HKT time falls in an allowed trading window.

    cfg shape (from settings.yaml → strategy.trading_window):
        {
          "windows": [{"start": "09:35", "end": "11:00"}, ...],
          "block":   [{"start": "09:15", "end": "09:35", "reason": "..."}, ...],
        }

    Rules (first match wins):
      1. Weekend → refused (NON-OVERRIDABLE).
      2. Inside an ABSOLUTE block (pre-open noise, lunch close) → refused
         with `in_block_absolute=True`; --force CANNOT override these.
      3. Inside a regular block window → refused (--force CAN override).
      4. Inside an allowed window → permitted.
      5. Outside both → refused.
    """
    tw = (cfg.get("strategy", {}) or {}).get("trading_window", {}) or {}
    windows = tw.get("windows", []) or []
    blocks = tw.get("block", []) or []

    now = now or datetime.now(HKT)
    now_t = now.time()
    weekday = now.weekday()  # 0=Mon
    weekday_name = now.strftime("%A")

    current_str = now.strftime("%Y-%m-%d %H:%M:%S HKT")

    if weekday in WEEKEND_DAYS:
        return TimeWindowDecision(
            allowed=False,
            reason=f"Weekend ({weekday_name}) — HKEX closed (NON-OVERRIDABLE)",
            current_hkt=current_str,
            weekday=weekday_name,
            in_window=False,
            in_block=False,
            next_window=_next_window_open(now, windows),
            in_block_absolute=True,  # weekend is non-overridable
        )

    # Check ABSOLUTE blocks first (non-overridable). These are market-structure
    # realities: pre-open with no underlying, lunch close.
    for s_str, e_str, reason in ABSOLUTE_BLOCKS:
        try:
            s = _parse_hhmm(s_str)
            e = _parse_hhmm(e_str)
        except ValueError:
            continue
        if s <= now_t < e:
            return TimeWindowDecision(
                allowed=False,
                reason=f"ABSOLUTE block: {reason}",
                current_hkt=current_str,
                weekday=weekday_name,
                in_window=False,
                in_block=True,
                next_window=_next_window_open(now, windows),
                in_block_absolute=True,  # --force cannot override
            )

    # Check regular hard blocks (overridable with --force)
    for blk in blocks:
        try:
            s = _parse_hhmm(blk["start"])
            e = _parse_hhmm(blk["end"])
        except (KeyError, ValueError):
            continue
        if s <= now_t < e:
            block_label = blk.get("reason") or f"{blk['start']}-{blk['end']}"
            return TimeWindowDecision(
                allowed=False,
                reason=f"Hard block: {block_label}",
                current_hkt=current_str,
                weekday=weekday_name,
                in_window=False,
                in_block=True,
                next_window=_next_window_open(now, windows),
                in_block_absolute=False,  # --force CAN override
            )

    # Check allowed windows
    for w in windows:
        try:
            s = _parse_hhmm(w["start"])
            e = _parse_hhmm(w["end"])
        except (KeyError, ValueError):
            continue
        if s <= now_t < e:
            return TimeWindowDecision(
                allowed=True,
                reason=f"In allowed window {w['start']}-{w['end']} HKT",
                current_hkt=current_str,
                weekday=weekday_name,
                in_window=True,
                in_block=False,
                next_window=None,
                in_block_absolute=False,
            )

    # Outside any window
    return TimeWindowDecision(
        allowed=False,
        reason="Outside permitted trading windows",
        current_hkt=current_str,
        weekday=weekday_name,
        in_window=False,
        in_block=False,
        next_window=_next_window_open(now, windows),
        in_block_absolute=False,
    )


def _next_window_open(now: datetime, windows: list[dict]) -> str | None:
    """Find the next allowed window open time (today or next weekday)."""
    if not windows:
        return None
    now_t = now.time()
    # Same day, later window
    for w in windows:
        try:
            s = _parse_hhmm(w["start"])
        except (KeyError, ValueError):
            continue
        if s > now_t:
            return _fmt_next(now.replace(hour=s.hour, minute=s.minute, second=0, microsecond=0))
    # Next weekday morning
    for day_offset in range(1, 8):
        nxt = now + timedelta(days=day_offset)
        if nxt.weekday() in WEEKEND_DAYS:
            continue
        try:
            s = _parse_hhmm(windows[0]["start"])
        except (KeyError, ValueError):
            return None
        nxt_at = nxt.replace(hour=s.hour, minute=s.minute, second=0, microsecond=0)
        return _fmt_next(nxt_at)
    return None


def evaluate_expiry_safety(
    cfg: dict,
    dte: int,
    expiry_date: date,
    is_friday: bool,
    is_afternoon: bool,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Decide whether to allow buying an option with this DTE/expiry.

    Rules (any failure → refused):
      - DTE < min_dte (default 2): too close to expiry, gamma risk.
      - Friday after cutoff (default 10:00): weekly options expire Friday.
      - On expiry day in afternoon: closing auction wild moves.
    """
    es = (cfg.get("strategy", {}) or {}).get("trading_window", {}).get("expiry_safety", {}) or {}
    min_dte = int(es.get("min_dte", 2))
    friday_cutoff = es.get("friday_cutoff", "10:00")
    skip_expiry_pm = bool(es.get("skip_on_expiry_day_afternoon", True))

    now = now or datetime.now(HKT)
    now_t = now.time()
    today = now.date()
    weekday = now.weekday()

    if dte < min_dte:
        return False, f"DTE {dte} < min_dte {min_dte} (gamma risk)"

    if expiry_date == today and skip_expiry_pm and is_afternoon:
        return False, "Option expires today and afternoon; skip closing-auction risk"

    if is_friday and weekday == 4:  # actually Friday
        try:
            cutoff_t = _parse_hhmm(friday_cutoff)
        except ValueError:
            cutoff_t = time(10, 0)
        if now_t >= cutoff_t:
            days_to_friday = 0  # expiry is THIS Friday
            if dte <= days_to_friday:
                return False, f"Friday after {friday_cutoff} HKT, weekly expiry same week"
            # also block same-week expiries (dte 1..4) for safety
            if dte <= 4:
                return False, (
                    f"Friday after {friday_cutoff} HKT, expiry within 4 days "
                    f"(weekly option gamma risk)"
                )

    return True, "OK"


# ---- self-test ----
if __name__ == "__main__":
    import json

    # Minimal config that matches settings.yaml strategy.trading_window
    test_cfg = {
        "strategy": {
            "trading_window": {
                "windows": [
                    {"start": "09:35", "end": "11:00"},
                    {"start": "14:00", "end": "15:30"},
                ],
                "block": [
                    {"start": "09:15", "end": "09:35", "reason": "options open before underlying"},
                    {"start": "12:00", "end": "13:00", "reason": "lunch"},
                    {"start": "15:30", "end": "16:00", "reason": "closing auction"},
                    {"start": "17:15", "end": "23:59", "reason": "AHT"},
                    {"start": "00:00", "end": "03:00", "reason": "AHT early"},
                ],
                "expiry_safety": {
                    "min_dte": 2,
                    "friday_cutoff": "10:00",
                    "skip_on_expiry_day_afternoon": True,
                },
            }
        }
    }

    cases = [
        # (label, datetime, expected_allowed, expected_in_block_absolute)
        ("Friday 09:00 (pre-window)", datetime(2026, 6, 5, 9, 0, tzinfo=HKT), False, False),
        ("Friday 09:15 (block)", datetime(2026, 6, 5, 9, 15, tzinfo=HKT), False, True),
        ("Friday 09:34 (block edge)", datetime(2026, 6, 5, 9, 34, tzinfo=HKT), False, True),
        ("Friday 09:35 (window opens)", datetime(2026, 6, 5, 9, 35, tzinfo=HKT), True, False),
        ("Friday 10:30 (mid-window)", datetime(2026, 6, 5, 10, 30, tzinfo=HKT), True, False),
        ("Friday 11:00 (window edge)", datetime(2026, 6, 5, 11, 0, tzinfo=HKT), False, False),
        ("Friday 12:30 (lunch)", datetime(2026, 6, 5, 12, 30, tzinfo=HKT), False, True),
        ("Friday 14:30 (afternoon)", datetime(2026, 6, 5, 14, 30, tzinfo=HKT), True, False),
        ("Friday 15:30 (window edge)", datetime(2026, 6, 5, 15, 30, tzinfo=HKT), False, False),
        ("Friday 15:45 (closing block)", datetime(2026, 6, 5, 15, 45, tzinfo=HKT), False, False),
        ("Friday 18:00 (AHT)", datetime(2026, 6, 5, 18, 0, tzinfo=HKT), False, False),
        ("Saturday 10:00", datetime(2026, 6, 6, 10, 0, tzinfo=HKT), False, True),
        ("Sunday 14:00", datetime(2026, 6, 7, 14, 0, tzinfo=HKT), False, True),
        ("Monday 01:00 (AHT early)", datetime(2026, 6, 8, 1, 0, tzinfo=HKT), False, False),
        ("Monday 09:50 (morning)", datetime(2026, 6, 8, 9, 50, tzinfo=HKT), True, False),
    ]

    print("=" * 70)
    print("evaluate_trading_window() self-test")
    print("=" * 70)
    passed = 0
    failed = 0
    for label, dt, expected, expected_abs in cases:
        d = evaluate_trading_window(test_cfg, now=dt)
        ok = d.allowed == expected and d.in_block_absolute == expected_abs
        flag = "PASS" if ok else "FAIL"
        if ok:
            passed += 1
        else:
            failed += 1
        abs_marker = " [ABSOLUTE]" if d.in_block_absolute else ""
        print(f"  [{flag}] {label:35s} allowed={d.allowed}{abs_marker} ({d.reason})")
    print()
    print(f"  {passed} passed, {failed} failed")
    print()

    print("=" * 70)
    print("evaluate_expiry_safety() self-test")
    print("=" * 70)
    expiry_cases = [
        # (label, dte, expiry_date, is_friday, is_afternoon, expected_ok, now)
        ("DTE 14 normal",                14, date(2026, 6, 19), False, False, True,  None),
        ("DTE 1 (too close)",            1,  date(2026, 6, 6),  False, False, False, None),
        ("DTE 0 (today)",                0,  date(2026, 6, 5),  False, False, False, None),  # not afternoon
        ("DTE 0 + afternoon expiry day", 0,  date(2026, 6, 5),  False, True,  False, None),
        ("DTE 5 on Friday morning",      5,  date(2026, 6, 5),  True,  False, True,  datetime(2026, 6, 5, 9, 30, tzinfo=HKT)),
        ("DTE 3 on Friday after cutoff", 3,  date(2026, 6, 5),  True,  False, False, datetime(2026, 6, 5, 11, 0, tzinfo=HKT)),
        ("DTE 14 on Friday after cut",   14, date(2026, 6, 19), True,  False, True,  datetime(2026, 6, 5, 11, 0, tzinfo=HKT)),
    ]
    p2, f2 = 0, 0
    for label, dte, ed, fri, aft, exp, now in expiry_cases:
        ok, reason = evaluate_expiry_safety(test_cfg, dte, ed, fri, aft, now=now)
        matched = ok == exp
        flag = "PASS" if matched else "FAIL"
        if matched:
            p2 += 1
        else:
            f2 += 1
        print(f"  [{flag}] {label:35s} ok={ok} ({reason})")
    print()
    print(f"  {p2} passed, {f2} failed")
