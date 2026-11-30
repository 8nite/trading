"""
T+1 Day-Trade Guard for Fund Manager

Enforces the no-day-trading rule: positions opened during the current
trading session cannot be sold in the same session. Must be held to at
least T+1 (next trading day).
"""

import os
import sys
from datetime import datetime, timezone, date
from typing import Optional

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from zoneinfo import ZoneInfo
    ET_TZ = ZoneInfo("America/New_York")
except Exception:
    import zoneinfo
    ET_TZ = timezone.utc

from db.log_setup import get_logger
from db.mongo import get_collection
from execution.orders import get_trading_client

log = get_logger(__name__)


def get_eastern_session_date(dt: datetime) -> date:
    """Convert a UTC or aware datetime to US/Eastern session date."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ET_TZ).date()


def get_position_open_date(ticker: str) -> Optional[datetime]:
    """Resolve the open/fill date of the current position in ticker.
    
    Checks Alpaca filled BUY orders first (authoritative), then falls back
    to MongoDB orders collection.
    """
    ticker = ticker.upper()
    client = get_trading_client()

    # 1. Check Alpaca recent orders
    try:
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus, OrderSide
        req = GetOrdersRequest(
            status=QueryOrderStatus.ALL,
            symbols=[ticker],
            side=OrderSide.BUY,
            limit=20,
            nested=False,
        )
        orders = client.get_orders(req)
        # Find filled buy orders with filled_at timestamp
        filled = [o for o in orders if str(o.status).lower().endswith("filled") and o.filled_at]
        if filled:
            # Sort by filled_at desc to find latest entry
            latest = max(filled, key=lambda o: o.filled_at)
            return latest.filled_at
    except Exception as e:
        log.debug(f"Alpaca open date check for {ticker} failed: {e}")

    # 2. Fallback to MongoDB orders
    try:
        col = get_collection("orders")
        doc = col.find_one(
            {
                "ticker": ticker,
                "side": "buy",
                "$or": [
                    {"status": "filled"},
                    {"alpaca_status": {"$regex": "fill", "$options": "i"}},
                    {"filled_avg_price": {"$gt": 0}},
                ],
            },
            sort=[("createdAt", -1)],
        )
        if doc and doc.get("createdAt"):
            ca = doc["createdAt"]
            if isinstance(ca, datetime):
                return ca
            elif isinstance(ca, str):
                return datetime.fromisoformat(ca.replace("Z", "+00:00"))
    except Exception as e:
        log.debug(f"Mongo open date check for {ticker} failed: {e}")

    return None


def is_opened_today(ticker: str, now_dt: Optional[datetime] = None) -> bool:
    """Returns True if the position in ticker was opened on today's ET session."""
    open_dt = get_position_open_date(ticker)
    if not open_dt:
        return False
    now = now_dt or datetime.now(timezone.utc)
    return get_eastern_session_date(open_dt) == get_eastern_session_date(now)


def assert_not_day_trade(ticker: str, now_dt: Optional[datetime] = None) -> tuple[bool, str]:
    """Assert that selling ticker would not constitute a same-day round trip.
    
    Returns (can_sell: bool, reason: str).
    """
    DAY_TRADE_GUARD = os.getenv("DAY_TRADE_GUARD", "1").lower() in ("1", "true", "yes")
    if not DAY_TRADE_GUARD:
        return True, "guard_disabled"

    open_dt = get_position_open_date(ticker)
    if not open_dt:
        # No recorded same-day entry found — allow exit
        return True, "ok"

    now = now_dt or datetime.now(timezone.utc)
    open_date_et = get_eastern_session_date(open_dt)
    now_date_et = get_eastern_session_date(now)

    if open_date_et == now_date_et:
        msg = (
            f"T+1 day-trade guard: {ticker} was opened today ({open_date_et} ET). "
            f"Same-day exits are prohibited — must hold at least until next session."
        )
        log.warning(f"[{ticker}] {msg}")
        return False, msg

    return True, "ok"
