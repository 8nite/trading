#!/usr/bin/env python3
"""Fetch HSI history + option chain snapshot. Idempotent.

Run: uv run python scripts/fetch_data.py [--days 365]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from datetime import date

import pandas as pd

from hsi.client import FutuClient
from hsi.config import load_settings
from hsi.logging_setup import setup_logging, get_logger
from hsi.market_data import fetch_hsi_history, fetch_options_snapshot
from hsi.strategy import pick_target_expiries


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None,
                    help="days of HSI history to fetch (default: config data.history_days, "
                         "or 60). Use a large value e.g. 1825 for a one-time backfill.")
    args = ap.parse_args()

    cfg = load_settings()
    setup_logging(cfg["logging"]["level"], cfg["logging"]["log_file"])
    log = get_logger("fetch_data")
    env = cfg["env"]

    if args.days is None:
        args.days = cfg.get("data", {}).get("history_days", 60)
    log.info("fetch_data_start", days=args.days, env=env["futu_env"])

    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )

    if not client.ping():
        log.error("opend_unreachable")
        return 1

    # 1. HSI history
    hsi_df = fetch_hsi_history(
        client, days=args.days, out_path=Path(cfg["data"]["hsi_history_path"])
    )
    log.info("hsi_rows", n=len(hsi_df))

    # Staleness guard: warn (not fail) if the freshest bar is older than 4 days.
    # Catches silent API stalls where request_history_kline returns a stale
    # chunk and the merge-upsert dedups it away — previously this exited 0 and
    # left run_signal.py to detect staleness, hiding the root cause at fetch.
    if not hsi_df.empty:
        from datetime import date as _date, timedelta as _td
        last = pd.to_datetime(hsi_df["date"]).dt.date.iloc[-1]
        stale_days = (_date.today() - last).days
        if stale_days > 4:
            log.error(
                "hsi_history_fetch_stale",
                last_date=str(last),
                stale_days=stale_days,
                hint="request_history_kline may be returning old data; "
                     "check Futu OpenD / explicit start-end in client.hsi_history",
            )

    # 2. HSI options — target expiries in [dte_min, dte_max]
    try:
        all_expiries = client.hsi_option_expiries()
        target = pick_target_expiries(
            all_expiries,
            today=date.today(),
            dte_min=cfg["strategy"]["target_dte_min"],
            dte_max=cfg["strategy"]["target_dte_max"],
        )
        log.info("options_target_expiries", n=len(target), first3=target[:3])
        today_str = date.today().isoformat()
        out_path = Path(
            cfg["data"]["options_chain_path"].replace("{date}", today_str)
        )
        if target:
            chain = fetch_options_snapshot(client, target, out_path)
            log.info("options_rows", n=len(chain))
        else:
            log.warning("no_target_expiries_in_range")
    except Exception as e:
        log.error("options_fetch_failed", err=str(e))
        return 2

    client.close()
    log.info("fetch_data_done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
