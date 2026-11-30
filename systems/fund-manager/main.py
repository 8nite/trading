"""
Algo Trading - Main Entry Point

Runs the pipeline:
  1. ETL: Stock Analyst SQLite → MongoDB candidates
  2. Signal engine: news + technical + fundamental → signals + order execution

Usage:
  python main.py etl       # Run ETL only
  python main.py signals   # Run signal pass + execute orders
  python main.py run       # ETL + signals + execution (default)
"""

import os
import sys

# Logging must be configured before any module imports that use get_logger()
from db.log_setup import setup_logging, get_logger
setup_logging()

log = get_logger("main")


def cmd_etl():
    from etl.candidates import run
    run()


def cmd_signals():
    from signals.engine import run_signal_pass
    top_n = int(os.environ.get("SIGNAL_TOP_N", "30"))
    run_signal_pass(top_n=top_n)


def _preflight_env_guard():
    """Fast no-network env-hygiene preflight (fm2-env-hygiene).

    Blocks the trading pass when .env contains duplicate keys (silent
    override hazard). Fails before any ETL/order execution.
    """
    from env_guard import guard_or_raise
    guard_or_raise()


def cmd_run():
    _preflight_env_guard()
    cmd_etl()
    cmd_signals()


commands = {
    "etl": cmd_etl,
    "signals": cmd_signals,
    "run": cmd_run,
}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    fn = commands.get(cmd)
    if not fn:
        log.error(f"Unknown command: {cmd}. Available: {list(commands.keys())}")
        sys.exit(1)
    log.info(f"Starting command: {cmd}")
    fn()
    log.info(f"Command finished: {cmd}")
