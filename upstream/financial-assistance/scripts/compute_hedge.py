#!/usr/bin/env python3
"""
FundManager — Hedge Ratio Calculator (CLI).

Wraps `algo-trading/risk/hedge.py` so it can be run from the scripts/
directory (matching the cron-script convention). Loads the project's
Python virtualenv so the heavy dependencies (yfinance, etc.) resolve.

Usage:
  python3 scripts/compute_hedge.py                  # 50% SPY-short hedge (default)
  python3 scripts/compute_hedge.py --pct 100        # full neutralization
  python3 scripts/compute_hedge.py --method sector  # sector-relative hedge
  python3 scripts/compute_hedge.py --json           # machine-readable output
  python3 scripts/compute_hedge.py --send-telegram  # also push to Telegram
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

# Ensure the algo-trading package is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALGO_TRADING = PROJECT_ROOT / "algo-trading"
sys.path.insert(0, str(ALGO_TRADING))

# Import the hedge module from the package
from risk.hedge import compute_hedge  # type: ignore[import-not-found]


def send_telegram(message: str) -> None:
    """Push the recommendation to Telegram via the standard notify CLI."""
    notify = Path.home() / ".claude/skills/telegram-notify/scripts/send_telegram.py"
    if not notify.exists():
        print(f"[warn] telegram notify script not found at {notify}", file=sys.stderr)
        return
    result = subprocess.run(
        ["python3", str(notify), message],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"[telegram] send failed: {result.stderr}", file=sys.stderr)
    else:
        print(result.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FundManager hedge ratio calculator")
    parser.add_argument(
        "--method", choices=["spy_short", "sector"], default="spy_short",
        help="Hedge method (default: spy_short — beta-weighted SPY short)",
    )
    parser.add_argument(
        "--pct", type=float, default=0.5,
        help="Hedge aggressiveness: 0.5 = 50%% partial (default), 1.0 = full neutralization",
    )
    parser.add_argument(
        "--json", action="store_true", help="Output machine-readable JSON",
    )
    parser.add_argument(
        "--send-telegram", action="store_true",
        help="Also send the recommendation to Telegram (requires --no-telegram on cron)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print to stdout but do not send to Telegram even with --send-telegram",
    )
    args = parser.parse_args(argv)

    if not 0.0 <= args.pct <= 2.0:
        parser.error(f"--pct must be in [0, 2], got {args.pct}")

    try:
        rec = compute_hedge(method=args.method, hedge_pct=args.pct)
    except Exception as exc:
        print(f"❌ hedge computation failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        import json
        payload = {
            "method": rec.method,
            "hedge_pct": rec.hedge_pct,
            "book_market_value": rec.book_market_value,
            "book_beta_dollar": rec.book_beta_dollar,
            "book_beta_weighted": rec.book_beta_weighted,
            "net_book_beta_after": rec.net_book_beta_after,
            "estimated_cost": rec.estimated_cost,
            "legs": [
                {
                    "instrument": leg.instrument,
                    "notional": leg.notional,
                    "shares": leg.shares,
                    "beta": leg.beta,
                    "rationale": leg.rationale,
                }
                for leg in rec.legs
            ],
            "notes": rec.notes,
        }
        message = json.dumps(payload, indent=2)
        print(message)
    else:
        message = rec.format_telegram()
        print(message)

    if args.send_telegram and not args.dry_run:
        send_telegram(message)

    return 0


if __name__ == "__main__":
    sys.exit(main())
