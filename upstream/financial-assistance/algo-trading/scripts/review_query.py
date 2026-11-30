"""Query MongoDB for recent run summaries, signals, and orders for the review report."""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from db.mongo import get_collection
from datetime import datetime, timezone, timedelta

cutoff_7d = datetime.now(timezone.utc) - timedelta(days=7)
cutoff_30d = datetime.now(timezone.utc) - timedelta(days=30)


def sync_orders():
    """Fetch order status from Alpaca for any orders in MongoDB that are not in a final state."""
    col = get_collection("orders")
    non_final_statuses = ["submitted", "new", "partially_filled", "accepted"]
    pending_orders = list(col.find({"status": {"$in": non_final_statuses}}))
    if not pending_orders:
        return

    print(f"Syncing status for {len(pending_orders)} pending orders from Alpaca...")
    
    from alpaca.trading.client import TradingClient
    
    client = TradingClient(
        api_key=os.getenv("ALPACA_API_KEY"),
        secret_key=os.getenv("ALPACA_SECRET_KEY"),
        paper=True,
    )
    
    for order_doc in pending_orders:
        order_id = order_doc.get("alpacaOrderId")
        if not order_id:
            continue
            
        try:
            alpaca_order = client.get_order_by_id(order_id)
            new_status = alpaca_order.status.value
            
            update_fields = {
                "status": new_status,
                "alpaca_status": str(alpaca_order.status),
                "updatedAt": datetime.now(timezone.utc),
            }
            
            if hasattr(alpaca_order, "filled_qty") and alpaca_order.filled_qty is not None:
                try:
                    update_fields["filled_shares"] = int(float(alpaca_order.filled_qty))
                except ValueError:
                    pass
            if hasattr(alpaca_order, "filled_avg_price") and alpaca_order.filled_avg_price is not None:
                try:
                    update_fields["filled_avg_price"] = float(alpaca_order.filled_avg_price)
                except ValueError:
                    pass
                    
            col.update_one({"_id": order_doc["_id"]}, {"$set": update_fields})
            print(f"  Updated order {order_id} ({order_doc.get('ticker')}) status from '{order_doc.get('status')}' to '{new_status}'")
            
        except Exception as e:
            print(f"  Error syncing order {order_id}: {e}")

# Run sync first
sync_orders()
print()


def fmt_dt(dt):
    if hasattr(dt, "strftime"):
        return dt.strftime("%m-%d %H:%M")
    return str(dt)


# --- Run logs ---
col = get_collection("run_logs")
runs = list(col.find({"createdAt": {"$gte": cutoff_7d}}, sort=[("createdAt", -1)]))
print(f"=== RUNS LAST 7 DAYS ({len(runs)} total) ===")
for r in runs:
    print(
        f"  {fmt_dt(r.get('createdAt'))}: "
        f"candidates={r.get('candidates_processed')} "
        f"signals={r.get('signals_generated')} "
        f"tickers={r.get('signal_tickers')} "
        f"elapsed={r.get('elapsed_seconds')}s"
    )

if not runs:
    print("  (no runs found — ETL/signals may not have run yet)")

# --- Signals ---
col2 = get_collection("signals")
sigs = list(col2.find({"createdAt": {"$gte": cutoff_7d}}, sort=[("createdAt", -1)]))
print(f"\n=== SIGNALS LAST 7 DAYS ({len(sigs)} total) ===")
for s in sigs:
    scores = s.get("scores", {})
    print(
        f"  {fmt_dt(s.get('createdAt'))}: "
        f"{s.get('ticker')} {s.get('decision')} "
        f"score={s.get('final_score', 0):.4f} "
        f"status={s.get('status')} "
        f"news={scores.get('news', 0):.3f} "
        f"tech={scores.get('technical', 0):.3f} "
        f"fund={scores.get('fundamental', 0):.3f} "
        f"regime={s.get('regime', '?')}"
    )

# --- Decision distribution ---
decisions = {}
for s in sigs:
    d = s.get("decision", "?")
    decisions[d] = decisions.get(d, 0) + 1
print(f"\n  Decision breakdown: {decisions}")

# --- Blocked signals ---
blocked = [s for s in sigs if s.get("status") == "blocked"]
if blocked:
    print(f"\n  BLOCKED SIGNALS ({len(blocked)}):")
    for s in blocked:
        print(f"    {fmt_dt(s.get('createdAt'))}: {s.get('ticker')} — {s.get('block_reasons')}")

# --- Orders ---
col3 = get_collection("orders")
orders = list(col3.find({"createdAt": {"$gte": cutoff_30d}}, sort=[("createdAt", -1)]))
print(f"\n=== ORDERS LAST 30 DAYS ({len(orders)} total) ===")
for o in orders:
    sz = o.get("sizing") or {}
    print(
        f"  {fmt_dt(o.get('createdAt'))}: "
        f"{o.get('ticker')} {o.get('side')} "
        f"{o.get('shares')} shares "
        f"entry={o.get('entry_price')} "
        f"stop={o.get('stop_price')} "
        f"target={o.get('target_price')} "
        f"value=${sz.get('position_value', 0):,.0f} "
        f"({sz.get('position_pct_equity', 0):.1f}% equity) "
        f"status={o.get('status')}"
    )

# --- News scores distribution ---
col4 = get_collection("news")
news_docs = list(col4.find({"fetchedAt": {"$gte": cutoff_7d}}))
zero_news = sum(1 for n in news_docs if n.get("news_score", 0) == 0.0)
nonzero_news = len(news_docs) - zero_news
print(f"\n=== NEWS SCORES LAST 7 DAYS ===")
print(f"  Total fetches: {len(news_docs)} | non-zero scores: {nonzero_news} | zero: {zero_news}")
if news_docs:
    scores_list = [n["news_score"] for n in news_docs if n.get("news_score", 0) != 0.0]
    if scores_list:
        print(f"  Non-zero range: {min(scores_list):.4f} to {max(scores_list):.4f}, avg={sum(scores_list)/len(scores_list):.4f}")
    quota_exceeded = sum(1 for n in news_docs if n.get("quota_exceeded"))
    if quota_exceeded:
        print(f"  WARNING: quota_exceeded on {quota_exceeded} fetches")
