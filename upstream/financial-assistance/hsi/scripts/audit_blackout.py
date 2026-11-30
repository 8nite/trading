#!/usr/bin/env python3
"""Audit economic event blackout budget for HSI options.

Simulates the entire 2026 trading year across permitted trading windows:
  Morning:   09:35 - 11:00 HKT (85 min)
  Afternoon: 14:00 - 15:30 HKT (90 min)
  Total:     175 min per trading day

Verifies that hard blackout percentage is strictly within the <= 15% budget.
"""
from __future__ import annotations

import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.economic_calendar import (
    check_event_gate,
    is_hk_trading_day,
    get_hsi_expiry_date,
    HKT,
)


def run_audit(year: int = 2026, max_budget_pct: float = 0.15) -> bool:
    print(f"=== Economic Calendar Blackout Audit for {year} ===")
    
    start_date = date(year, 1, 1)
    end_date = date(year, 12, 31)

    total_trading_days = 0
    total_trading_minutes = 0
    blocked_minutes = 0
    reduced_minutes = 0

    blocked_events_count: dict[str, int] = {}
    reduced_events_count: dict[str, int] = {}

    cur_date = start_date
    while cur_date <= end_date:
        if is_hk_trading_day(cur_date):
            total_trading_days += 1
            
            # Check morning window: 09:35 to 11:00 (step 5 min)
            m_slots = []
            t = datetime.combine(cur_date, time(9, 35), tzinfo=HKT)
            m_end = datetime.combine(cur_date, time(11, 0), tzinfo=HKT)
            while t <= m_end:
                m_slots.append(t)
                t += timedelta(minutes=5)

            # Check afternoon window: 14:00 to 15:30 (step 5 min)
            a_slots = []
            t = datetime.combine(cur_date, time(14, 0), tzinfo=HKT)
            a_end = datetime.combine(cur_date, time(15, 30), tzinfo=HKT)
            while t <= a_end:
                a_slots.append(t)
                t += timedelta(minutes=5)

            for slot in m_slots + a_slots:
                total_trading_minutes += 5
                res = check_event_gate(now=slot)
                if res.blocked:
                    blocked_minutes += 5
                    for ev in res.active_events:
                        blocked_events_count[ev.name] = blocked_events_count.get(ev.name, 0) + 5
                elif res.size_multiplier < 1.0:
                    reduced_minutes += 5
                    for ev in res.active_events:
                        reduced_events_count[ev.name] = reduced_events_count.get(ev.name, 0) + 5

        cur_date += timedelta(days=1)

    blocked_pct = blocked_minutes / total_trading_minutes if total_trading_minutes > 0 else 0.0
    reduced_pct = reduced_minutes / total_trading_minutes if total_trading_minutes > 0 else 0.0

    print(f"Total Trading Days:      {total_trading_days}")
    print(f"Total Trading Minutes:   {total_trading_minutes:,} min ({total_trading_minutes / 60:.1f} hours)")
    print(f"Blocked Minutes:         {blocked_minutes:,} min ({blocked_pct * 100:.2f}%)")
    print(f"Size-Reduced Minutes:    {reduced_minutes:,} min ({reduced_pct * 100:.2f}%)")
    print()

    if blocked_events_count:
        print("Blocked Events Breakdown:")
        for ev_name, mins in sorted(blocked_events_count.items(), key=lambda x: -x[1]):
            print(f"  - {ev_name:45s}: {mins:4d} min ({mins/total_trading_minutes*100:.2f}%)")
        print()

    if reduced_events_count:
        print("Size-Reduced Events Breakdown:")
        for ev_name, mins in sorted(reduced_events_count.items(), key=lambda x: -x[1]):
            print(f"  - {ev_name:45s}: {mins:4d} min ({mins/total_trading_minutes*100:.2f}%)")
        print()

    print(f"Target Budget: <= {max_budget_pct * 100:.1f}%")
    if blocked_pct <= max_budget_pct:
        print(f"Result: PASS ({blocked_pct * 100:.2f}% <= {max_budget_pct * 100:.1f}%)")
        return True
    else:
        print(f"Result: FAIL ({blocked_pct * 100:.2f}% > {max_budget_pct * 100:.1f}%)")
        return False


if __name__ == "__main__":
    ok = run_audit(2026)
    sys.exit(0 if ok else 1)
