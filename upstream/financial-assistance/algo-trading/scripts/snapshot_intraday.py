"""
Intraday market-hours snapshot + stop enforcement.

Runs hourly (Mon-Fri 09:00-15:00 ET) via crontab:
  0 13-19 * * 1-5  cd /home/herbert/financial-assistance/algo-trading && \
    .venv/bin/python scripts/snapshot_intraday.py >> logs/snapshot_intraday.log 2>&1

1. log_portfolio_snapshot(source="intraday") — freshest equity/buying_power/
   positions_value into risk_snapshots so the dashboard always shows the
   latest valuation and the equity curve is dense during market hours.
2. auto_exit_stop_violations() — enforce -12% stop-loss intraday instead of
   waiting for the next morning's daily run. Broker-side stops already cover
   new orders; this catches legacy positions and pre-dates edge cases.
3. sync_orders() — reconcile Mongo order docs with Alpaca (stale "submitted"
   docs, e.g. fills never recorded) and re-price stale GTC limit entries at
   the live IEX price so rallying markets don't get missed by week-old limits.
"""

import sys
import os
from datetime import datetime, timezone

# Make repo root importable regardless of cwd (cron runs `cd repo && python scripts/...`)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    from db.log_setup import setup_logging, get_logger
    setup_logging()
    log = get_logger("snapshot_intraday")

    from execution.risk import log_portfolio_snapshot, get_account
    from execution.orders import auto_exit_stop_violations, sync_orders, trail_profit_stops, import_alpaca_orders

    try:
        log_portfolio_snapshot(source="intraday")
        log.info(f"Intraday snapshot logged @ {datetime.now(timezone.utc).isoformat()}")
    except Exception as e:
        log.error(f"Intraday snapshot failed: {e}")
        return 1

    try:
        acct = get_account()
        log.info(
            f"equity=${acct['equity']:,.2f} day_pnl=${acct['equity'] - acct['last_equity']:+,.2f}"
        )
    except Exception as e:
        log.warning(f"Account read failed (non-fatal): {e}")

    try:
        exits = auto_exit_stop_violations()
        if exits:
            log.warning(f"Intraday auto-exit triggered for {len(exits)} positions: {[e.get('ticker', e.get('symbol', '?')) for e in exits]}")
        else:
            log.info("Intraday stop scan: no violations")
    except Exception as e:
        log.warning(f"Intraday stop scan failed (non-fatal): {e}")

    try:
        sync = sync_orders()
        if sync["reconciled"] == 0 and sync["repriced"] == 0:
            log.info("Order sync: nothing pending")
    except Exception as e:
        log.warning(f"Order sync failed (non-fatal): {e}")

    try:
        imp = import_alpaca_orders()
        if imp["imported"]:
            log.warning(f"Order import: {imp['imported']} fills from other trade paths recorded")
    except Exception as e:
        log.warning(f"Order import failed (non-fatal): {e}")

    try:
        trails = trail_profit_stops()
        if trails:
            log.warning(f"Intraday trailing-stop exits: {trails}")
    except Exception as e:
        log.warning(f"Trailing stop scan failed (non-fatal): {e}")

    # Monitor-only core refresh (VAL-CORE-010): read/reconcile core regime and
    # persist monitor state. This path NEVER submits, modifies, cancels, or
    # re-prices a core order — rebalancing executes only on the daily pass or
    # a sanctioned supervised run.
    try:
        from execution.core_sleeve import refresh_core_monitor
        mon = refresh_core_monitor()
        if mon.get("status") not in ("disabled",):
            log.info(f"Core monitor refresh: {mon.get('status')}")
    except Exception as e:
        log.warning(f"Core monitor refresh failed (non-fatal): {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
