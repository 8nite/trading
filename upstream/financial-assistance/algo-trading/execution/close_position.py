"""
Clean CLI for closing open positions with day-trade protection.

Usage:
    python -m execution.close_position AAPL
    python -m execution.close_position GOOG --reason "rebalancing"
    python -m execution.close_position FSS --force   # overrides day-trade guard (emergency only)
"""

import os
import sys
import argparse
from datetime import datetime, timezone

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from alpaca.trading.requests import MarketOrderRequest, GetOrdersRequest
from alpaca.trading.enums import OrderSide, TimeInForce, QueryOrderStatus

from db.log_setup import get_logger
from db.mongo import get_collection
from execution.orders import get_trading_client, _record_reflection_on_close
from execution.risk import _fm_tracked_symbols
from execution.day_trade_guard import assert_not_day_trade, get_position_open_date, get_eastern_session_date

log = get_logger(__name__)


def close_position(ticker: str, force: bool = False, reason: str = "manual_close", dry_run: bool = False) -> int:
    ticker = ticker.upper()
    if ticker not in _fm_tracked_symbols():
        print(f"Error: {ticker} is not tracked as an FM position")
        return 1

    client = get_trading_client()
    col_orders = get_collection("orders")

    try:
        pos = client.get_open_position(ticker)
    except Exception as e:
        print(f"Error: No open position found for {ticker} ({e})")
        return 1

    if not pos or float(pos.qty or 0) <= 0:
        print(f"Error: Position for {ticker} is empty or not open")
        return 1

    qty = float(pos.qty)
    avg_entry = float(pos.avg_entry_price or 0)
    current_price = float(pos.current_price or avg_entry)
    unrealized_plpc = float(pos.unrealized_plpc or 0)

    # Day-trade guard check
    if not force:
        can_sell, dt_reason = assert_not_day_trade(ticker)
        if not can_sell:
            print(f"❌ BLOCKED: {dt_reason}")
            print(f"   Positions opened today must be held at least to T+1 (no day trading).")
            print(f"   To override in an emergency, re-run with --force.")
            return 1

    # Cancel open orders locking shares (e.g. existing bracket legs)
    if dry_run:
        print(f"DRY-RUN: would cancel open orders + SELL {qty} {ticker} @ ~${current_price:.2f} ({reason})")
        return 0
    try:
        open_orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[ticker]))
        for o in open_orders:
            try:
                client.cancel_order_by_id(str(o.id))
                print(f"Cancelled open order {o.id} ({o.side} {o.qty}x @ {o.limit_price or o.stop_price})")
            except Exception as e:
                log.warning(f"Failed to cancel order {o.id}: {e}")
    except Exception as e:
        log.warning(f"Error checking open orders for {ticker}: {e}")

    # Submit market sell order
    try:
        req = MarketOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY)
        order = client.submit_order(req)
        order_id = str(order.id)
    except Exception as e:
        print(f"❌ Order submission failed for {ticker}: {e}")
        return 1

    # Persist to Mongo orders
    order_doc = {
        "ticker": ticker,
        "run_id": "cli-close",
        "alpacaOrderId": order_id,
        "signal_id": "",
        "decision": "MANUAL_CLOSE",
        "final_score": None,
        "side": "sell",
        "order_type": "market",
        "shares": qty,
        "entry_price": avg_entry,
        "exit_price": current_price,
        "stop_price": None,
        "target_price": None,
        "sizing": None,
        "close_reason": reason,
        "status": "submitted",
        "alpaca_status": str(order.status),
        "createdAt": datetime.now(timezone.utc),
    }
    col_orders.insert_one(order_doc)

    try:
        open_dt = get_position_open_date(ticker)
        holding_days = 0
        if open_dt:
            open_d = get_eastern_session_date(open_dt)
            today_d = get_eastern_session_date(datetime.now(timezone.utc))
            holding_days = (today_d - open_d).days

        _record_reflection_on_close(
            ticker=ticker,
            entry_price=avg_entry,
            exit_price=current_price,
            shares=qty,
            realized_pnl_pct=unrealized_plpc * 100,
            holding_days=max(0, holding_days),
            exit_reason=reason,
        )
    except Exception as e:
        log.warning(f"Reflection logging failed: {e}")

    print(f"✅ SELL SUBMITTED: {ticker} {qty} shares @ ~${current_price:.2f} (order_id={order_id})")
    print(f"   P&L: {unrealized_plpc:+.2%} (${(current_price - avg_entry) * qty:+,.2f})")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Close a fund manager position with T+1 guard")
    parser.add_argument("ticker", help="Stock ticker to close (e.g. AAPL)")
    parser.add_argument("--force", action="store_true", help="Force exit overriding T+1 day trade guard")
    parser.add_argument("--reason", default="manual_close", help="Reason for closing position")
    parser.add_argument("--dry-run", action="store_true", help="Print what would happen without submitting orders")
    args = parser.parse_args()

    sys.exit(close_position(args.ticker, force=args.force, reason=args.reason, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
