#!/usr/bin/env python3
"""HSI Futures Poller — snapshot front-month futures & cash HSI to JSONL.

Runs every 15m (including AHT 17:15-03:00 HKT) to capture continuous futures prices.
Appends records to data/processed/hsif_snapshots.jsonl.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

# Add src to path
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from hsi.client import FutuClient
from hsi.config import load_settings
from hsi.journal import hkt_today
from hsi.logging_setup import get_logger

log = get_logger(__name__)

HKT = ZoneInfo("Asia/Hong_Kong")
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "data" / "processed" / "hsif_snapshots.jsonl"


def get_hkt_session(dt: datetime) -> str:
    """Classify HKT datetime into market session."""
    hhmm = dt.strftime("%H:%M")
    weekday = dt.weekday()  # 0=Mon, 4=Fri, 5=Sat, 6=Sun

    if weekday in (5, 6):
        # AHT extends to Saturday 03:00 HKT
        if weekday == 5 and hhmm < "03:00":
            return "aht"
        return "closed"

    if "09:15" <= hhmm < "12:00":
        return "morning"
    elif "12:00" <= hhmm < "13:00":
        return "lunch"
    elif "13:00" <= hhmm < "16:30":
        return "afternoon"
    elif "17:15" <= hhmm <= "23:59" or "00:00" <= hhmm < "03:00":
        return "aht"
    elif "08:30" <= hhmm < "09:15":
        return "pre_open"
    else:
        return "closed"


def resolve_front_month_candidates(today_date) -> list[str]:
    """Generate HSI futures candidate contract codes for next 3 months."""
    cands = []
    for k in range(0, 4):
        total_m = today_date.month - 1 + k
        y = today_date.year + (total_m // 12)
        m = (total_m % 12) + 1
        code = f"HK.HSI{str(y)[-2:]}{m:02d}"
        cands.append(code)
    return cands


def capture_snapshot(client: FutuClient) -> dict | None:
    """Capture current futures + cash market snapshot."""
    today = hkt_today()
    cands = resolve_front_month_candidates(today)
    all_codes = cands + ["HK.800000"]

    ret, snap = client._quote_ctx.get_market_snapshot(all_codes)
    if ret != 0 or snap.empty:
        log.warning("futures_snapshot_failed", ret=ret)
        return None

    # Get cash index
    cash_rows = snap[snap["code"] == "HK.800000"]
    cash_last = None
    cash_prev_close = None
    cash_update_time = None
    if not cash_rows.empty:
        cash_last = float(cash_rows["last_price"].iloc[0])
        cash_prev_close = float(cash_rows["prev_close_price"].iloc[0])
        cash_update_time = str(cash_rows["update_time"].iloc[0])

    # Select valid front-month futures contract:
    # 1. last_price > 100
    # 2. bid > 0 and ask > 0 and ask >= bid
    # 3. spread <= 50 pts (or relaxed to 100 during off-hours/auction)
    best_row = None
    for code in cands:
        fut_rows = snap[snap["code"] == code]
        if fut_rows.empty:
            continue
        row = fut_rows.iloc[0]
        last = float(row.get("last_price", 0.0) or 0.0)
        bid = float(row.get("bid_price", 0.0) or 0.0)
        ask = float(row.get("ask_price", 0.0) or 0.0)
        if last > 100 and bid > 0 and ask > 0 and ask >= bid:
            spread = ask - bid
            if spread <= 60.0:  # reasonable liquid spread
                best_row = row
                break
            elif best_row is None and spread <= 120.0:
                best_row = row

    # Fallback to first row with last > 100 if none passed strict two-sided test
    if best_row is None:
        for code in cands:
            fut_rows = snap[snap["code"] == code]
            if not fut_rows.empty:
                last = float(fut_rows.iloc[0].get("last_price", 0.0) or 0.0)
                if last > 100:
                    best_row = fut_rows.iloc[0]
                    break

    if best_row is None:
        log.warning("no_valid_futures_contract_found", candidates=cands)
        return None

    now_utc = datetime.now(timezone.utc)
    now_hkt = datetime.now(HKT)
    session = get_hkt_session(now_hkt)

    fut_last = float(best_row["last_price"])
    fut_bid = float(best_row.get("bid_price", 0.0) or 0.0)
    fut_ask = float(best_row.get("ask_price", 0.0) or 0.0)
    fut_open = float(best_row.get("open_price", 0.0) or 0.0)
    fut_high = float(best_row.get("high_price", 0.0) or 0.0)
    fut_low = float(best_row.get("low_price", 0.0) or 0.0)
    fut_prev_close = float(best_row.get("prev_close_price", 0.0) or 0.0)
    fut_update_time = str(best_row.get("update_time", ""))

    record = {
        "ts_utc": now_utc.isoformat(),
        "ts_hkt": now_hkt.isoformat(),
        "session": session,
        "code": str(best_row["code"]),
        "last": fut_last,
        "bid": fut_bid,
        "ask": fut_ask,
        "spread": round(fut_ask - fut_bid, 2) if fut_ask >= fut_bid > 0 else None,
        "open": fut_open,
        "high": fut_high,
        "low": fut_low,
        "prev_close": fut_prev_close,
        "update_time": fut_update_time,
        "cash_last": cash_last,
        "cash_prev_close": cash_prev_close,
        "cash_update_time": cash_update_time,
    }
    return record


def poll_and_save(client: FutuClient, out_path: Path = OUTPUT_PATH) -> dict | None:
    """Capture snapshot and append to jsonl."""
    record = capture_snapshot(client)
    if record is None:
        return None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record) + "\n"
    with open(out_path, "a", encoding="utf-8") as f:
        f.write(line)

    log.info(
        "futures_polled",
        code=record["code"],
        last=record["last"],
        bid=record["bid"],
        ask=record["ask"],
        session=record["session"],
        cash_last=record["cash_last"],
    )
    return record


def main():
    parser = argparse.ArgumentParser(description="Poll HSI futures snapshot")
    parser.add_argument("--dry-run", action="store_true", help="Print snapshot without appending to file")
    parser.add_argument("--out", type=str, default=str(OUTPUT_PATH), help="Output JSONL path")
    args = parser.parse_args()

    cfg = load_settings()
    env = cfg["env"]
    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )
    if not client.ping():
        print("Error: Futu OpenD is unreachable", file=sys.stderr)
        sys.exit(1)

    try:
        if args.dry_run:
            rec = capture_snapshot(client)
            if rec:
                print(json.dumps(rec, indent=2))
            else:
                print("Failed to capture snapshot")
        else:
            rec = poll_and_save(client, Path(args.out))
            if rec:
                print(f"Captured: {rec['code']} last={rec['last']} session={rec['session']}")
            else:
                print("Failed to capture snapshot", file=sys.stderr)
                sys.exit(1)
    finally:
        client.close()


if __name__ == "__main__":
    main()
