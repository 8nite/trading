#!/usr/bin/env python3
"""Verify Futu OpenD connection + paper account health.

Run: uv run python scripts/test_connection.py
Exits 0 on success, non-zero on failure. Prints a compact status block.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow running as a script
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.client import FutuClient
from hsi.config import load_settings
from hsi.logging_setup import setup_logging, get_logger


def main() -> int:
    cfg = load_settings()
    setup_logging("INFO")
    log = get_logger("test")
    env = cfg["env"]

    print("=" * 60)
    print("FUTU OPEND CONNECTION TEST")
    print("=" * 60)
    print(f"Host:     {env['futu_host']}:{env['futu_port']}")
    print(f"Env:      {env['futu_env']}")
    print(f"Password: {'set' if env['futu_trade_pwd'] else 'EMPTY'}")
    print()

    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )

    # 1. Ping
    print("[1/5] Pinging OpenD quote context...")
    if not client.ping():
        print("  ✗ OpenD not reachable. Is OpenD running?")
        return 1
    print("  ✓ OpenD reachable")

    # 2. HSI snapshot
    print("[2/5] Fetching HSI snapshot (HK.800000)...")
    try:
        snap = client.hsi_snapshot()
        if snap.empty:
            print("  ✗ Empty snapshot")
            return 1
        last = snap.iloc[0]
        print(f"  ✓ HSI last: {last.get('last_price', '?')}  "
              f"prev_close: {last.get('prev_close_price', '?')}")
    except Exception as e:
        print(f"  ✗ Snapshot failed: {e}")
        return 1

    # 3. Account info
    print("[3/5] Querying paper account...")
    try:
        info = client.account_info()
        cash = info.get("cash", 0)
        total = info.get("total_assets", 0)
        ccy = info.get("currency", "HKD")
        print(f"  ✓ Cash: {cash:,.2f} {ccy}    Total: {total:,.2f} {ccy}")
    except Exception as e:
        print(f"  ✗ Account query failed: {e}")
        return 1

    # 4. Open positions
    print("[4/5] Listing open positions...")
    try:
        pos = client.positions()
        print(f"  ✓ {len(pos)} open position(s)")
        if not pos.empty:
            print(pos[["code", "qty", "cost_price", "market_val"]].to_string(index=False))
    except Exception as e:
        print(f"  ✗ Positions query failed: {e}")
        return 1

    # 5. HSI options expiries
    print("[5/5] Listing HSI option expiries...")
    try:
        expiries = client.hsi_option_expiries()
        print(f"  ✓ {len(expiries)} expiry dates available")
        print(f"  First 5: {expiries[:5]}")
    except Exception as e:
        print(f"  ✗ Option expiries failed: {e}")
        return 1

    client.close()
    print()
    print("=" * 60)
    print("ALL CHECKS PASSED ✓")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
