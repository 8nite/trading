#!/usr/bin/env python3
"""HSI daily P&L summary — sends a Telegram report at end of day.

Run:
  uv run python scripts/daily_pnl.py             # today's P&L
  uv run python scripts/daily_pnl.py --no-telegram  # print, don't send
  uv run python scripts/daily_pnl.py --date 2026-06-08  # specific date
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.client import FutuClient
from hsi.config import load_settings
from hsi.logging_setup import setup_logging, get_logger
from hsi.notify import send
from hsi.pnl import compute_daily_pnl, format_pnl_report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-telegram", action="store_true",
                    help="don't send telegram; print report to stdout only")
    ap.add_argument("--date", type=str, default=None,
                    help="ISO date (YYYY-MM-DD) for backfill; default = today")
    args = ap.parse_args()

    cfg = load_settings()
    setup_logging(cfg["logging"]["level"], cfg["logging"]["log_file"])
    log = get_logger("pnl")
    env = cfg["env"]

    target = date.fromisoformat(args.date) if args.date else date.today()
    log.info("pnl_run_start", target=target.isoformat())

    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )
    if not client.ping():
        log.error("opend_unreachable")
        return 2

    try:
        pnl = compute_daily_pnl(
            client,
            Path(__file__).resolve().parents[1] / "memory" / "trades",
            target_date=target,
        )
    finally:
        client.close()

    report = format_pnl_report(pnl)
    print(report)

    if not args.no_telegram:
        code, err = send(report)
        log.info("pnl_telegram_sent", code=code, err=err[:200])

    log.info("pnl_run_done",
             closed=pnl.total_closed_count,
             open_n=len(pnl.open),
             realized=round(pnl.realized_hkd),
             unrealized=round(pnl.unrealized_hkd),
             net=round(pnl.net_hkd))
    return 0


if __name__ == "__main__":
    sys.exit(main())
