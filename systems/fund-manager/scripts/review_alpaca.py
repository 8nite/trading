"""Query Alpaca for current positions and recent order history for the review report."""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetOrdersRequest
from alpaca.trading.enums import QueryOrderStatus

tc = TradingClient(
    api_key=os.getenv("ALPACA_API_KEY"),
    secret_key=os.getenv("ALPACA_SECRET_KEY"),
    paper=True,
)

# --- Account ---
acct = tc.get_account()
equity = float(acct.equity)
last_equity = float(acct.last_equity)
daily_pnl = equity - last_equity
daily_pnl_pct = daily_pnl / last_equity * 100 if last_equity else 0

print("=== ACCOUNT ===")
print(f"  Equity:       ${equity:>12,.2f}")
print(f"  Last equity:  ${last_equity:>12,.2f}")
print(f"  Daily PnL:    ${daily_pnl:>+12,.2f}  ({daily_pnl_pct:+.2f}%)")
print(f"  Buying power: ${float(acct.buying_power):>12,.2f}")
print(f"  Day trades:   {acct.daytrade_count}")

# --- Open positions ---
positions = tc.get_all_positions()
total_unrealized = sum(float(p.unrealized_pl) for p in positions)
total_market_value = sum(float(p.market_value) for p in positions)

print(f"\n=== OPEN POSITIONS ({len(positions)}) — total value=${total_market_value:,.2f}, unrealized PnL=${total_unrealized:+,.2f} ===")
for p in positions:
    unrealized = float(p.unrealized_pl)
    unrealized_pct = float(p.unrealized_plpc) * 100
    mkt_val = float(p.market_value)
    pct_portfolio = mkt_val / equity * 100 if equity else 0
    print(
        f"  {p.symbol:<6} {p.qty:>5} shares  "
        f"avg_entry=${float(p.avg_entry_price):<8.2f} "
        f"current=${float(p.current_price):<8.2f} "
        f"PnL=${unrealized:>+9,.2f} ({unrealized_pct:>+6.2f}%)  "
        f"value=${mkt_val:>9,.2f} ({pct_portfolio:.1f}% of equity)"
    )

if not positions:
    print("  (no open positions)")

# --- Recent orders (last 30) ---
try:
    closed_orders = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.CLOSED, limit=30))
    open_orders = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=10))
except Exception as e:
    closed_orders = []
    open_orders = []
    print(f"  Warning: could not fetch orders: {e}")

print(f"\n=== OPEN ORDERS ({len(open_orders)}) ===")
for o in open_orders:
    print(
        f"  {o.symbol:<6} {o.side.value:<4} {o.qty:>5} shares  "
        f"type={o.order_type.value}  "
        f"limit={o.limit_price}  "
        f"status={o.status.value}"
    )
if not open_orders:
    print("  (none)")

print(f"\n=== RECENTLY CLOSED ORDERS ({len(closed_orders)}) ===")
for o in closed_orders:
    filled = f"${float(o.filled_avg_price):.2f}" if o.filled_avg_price else "unfilled"
    qty = str(o.qty) if o.qty is not None else (str(o.notional) + " notional")
    print(
        f"  {o.symbol:<6} {o.side.value:<4} {qty:>8}  "
        f"status={o.status.value:<12}  filled_at={filled}  "
        f"class={o.order_class.value if o.order_class else 'simple'}"
    )
if not closed_orders:
    print("  (none)")
