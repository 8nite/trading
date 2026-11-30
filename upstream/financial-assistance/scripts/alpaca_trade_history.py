#!/usr/bin/env python3
"""
FundManager — Alpaca Trade History (last N days, filled orders only) → Telegram.

Pulls filled orders from /v2/orders and realized P&L from /v2/account/activities/FILL.
Uses Alpaca's `pnl` field on the activity when present; otherwise FIFO-matches
opening and closing fills per symbol to compute realized P&L locally.

Credentials are loaded from the environment:
  APCA_API_KEY_ID, APCA_API_SECRET_KEY, APCA_API_BASE_URL
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

# ── Config ─────────────────────────────────────────────────────────────
DEFAULT_DAYS_BACK = 5
# The FIFO cost-basis walk needs to see opening fills that may be older
# than the report window. 90 days is enough for typical holding periods.
FIFO_LOOKBACK_DAYS = 90
TELEGRAM_SCRIPT = os.path.expanduser(
    "~/.claude/skills/telegram-notify/scripts/send_telegram.py"
)

# Brand
SYSTEM_NAME = "FundManager"

# ── Alpaca client ──────────────────────────────────────────────────────


def _api_key() -> str:
    return os.environ.get("APCA_API_KEY_ID", "")


def _api_secret() -> str:
    return os.environ.get("APCA_API_SECRET_KEY", "")


def _base_url() -> str:
    return os.environ.get("APCA_API_BASE_URL", "https://paper-api.alpaca.markets/v2")


def _alpaca_get(path: str, params: dict[str, str]) -> Any:
    """Issue an authenticated GET to Alpaca; return parsed JSON or raise."""
    url = f"{_base_url()}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": _api_key(),
        "APCA-API-SECRET-KEY": _api_secret(),
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


# ── Data fetchers ──────────────────────────────────────────────────────


def fetch_filled_orders(days_back: int) -> list[dict[str, Any]]:
    """Return orders with status=filled created in the last `days_back` days."""
    now = datetime.now(timezone.utc)
    after = (now - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = _alpaca_get("/orders", {
        "status": "closed",
        "after": after,
        "limit": "500",
        "direction": "desc",
    })
    return [o for o in raw if o.get("status") == "filled"]


def fetch_fill_activities(days_back: int) -> list[dict[str, Any]]:
    """Return all FILL activity rows in the last `days_back` days.

    Paginates with `page_token` (the `id` of the last row of the previous
    page). Caps at 10 pages × 100 = 1000 fills, which is sufficient for any
    reasonable trade history window.
    """
    after = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
    activities: list[dict[str, Any]] = []
    page_token: str | None = None
    max_pages = 10

    for _ in range(max_pages):
        params: dict[str, str] = {
            "activity_types": "FILL",
            "after": after,
            "page_size": "100",
            "direction": "desc",
        }
        if page_token:
            params["page_token"] = page_token
        page = _alpaca_get("/account/activities", params)
        if not page:
            break
        activities.extend(page)
        if len(page) < 100:
            break
        page_token = page[-1]["id"]
    return activities


def _order_intent_map(orders: list[dict[str, Any]]) -> dict[str, tuple[str, str, float, float]]:
    """Return {order_id: (side, position_intent, avg_price, qty)} for given orders."""
    return {
        o["id"]: (
            o.get("side", ""),
            o.get("position_intent", ""),
            float(o.get("filled_avg_price") or 0),
            float(o.get("filled_qty") or 0),
        )
        for o in orders
    }


def _enrich_orders_with_intent(
    orders: list[dict[str, Any]],
    activities: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Backfill `position_intent` on orders that lack it (e.g., OCO legs)."""
    intent_from_fills: dict[str, str] = {}
    by_oid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in activities:
        if a.get("order_id"):
            by_oid[a["order_id"]].append(a)

    for oid, fills in by_oid.items():
        if not fills:
            continue
        total_qty = sum(float(f.get("qty") or 0) for f in fills)
        side = fills[0].get("side", "")
        if total_qty <= 0:
            continue
        # Heuristic: if the order closes a long (sell) or covers a short (buy)
        # we use position_intent. The simplest reliable signal: a closing
        # activity has leaves_qty == 0 at the end and at least one leg with
        # intent set; we already have the primary order's intent for most
        # cases. Fall through to guess based on order size vs position.
        intent_from_fills[oid] = "buy_to_open" if side == "buy" else "sell_to_close"

    for o in orders:
        if o.get("position_intent"):
            continue
        oid = o.get("id", "")
        if oid in intent_from_fills:
            o["position_intent"] = intent_from_fills[oid]
    return orders


# ── Realized P&L computation ───────────────────────────────────────────


def fetch_all_orders_for_window(days_back: int) -> list[dict[str, Any]]:
    """Return all orders (any status) in the last `days_back` days.

    Used to build a complete intent map for the FIFO walk. Caps at 500
    (Alpaca's single-call limit); the FIFO walk falls back to inferring
    intent from side for any order_id missing from this list.
    """
    after = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _alpaca_get("/orders", {
        "status": "all",
        "after": after,
        "limit": "500",
        "direction": "desc",
    })


def compute_pnl_by_order(
    orders: list[dict[str, Any]],
    report_activities: list[dict[str, Any]],
    fifo_activities: list[dict[str, Any]],
    all_window_orders: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, float]]:
    """Return {order_id: {'pnl': float, 'method': 'alpaca'|'fifo'}}.

    Strategy:
    1. Try Alpaca's `pnl` field on FILL activities (sum across partials per
       order_id). Use it when present.
    2. Otherwise FIFO-match the closing fills against earlier opening fills
       for the same symbol, using `fifo_activities` (a wider window that
       includes the cost basis lots). Each matched lot contributes its own
       (price - basis) × qty to the closing order's P&L.
    3. If no matching lot is found in the FIFO walk, the close is omitted
       from `pnl_by_order` and renders as "—" in the report.
    """
    pnl_by_order: dict[str, dict[str, float]] = {}
    all_window_orders = all_window_orders or []

    # Build intent map from any source we have: report orders + bulk fetch
    intent_source = list(orders) + all_window_orders
    intent_map = _order_intent_map(intent_source)

    # ── Step 1: Alpaca-native pnl aggregation (only on report-window fills) ──
    by_oid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in report_activities:
        oid = a.get("order_id")
        if oid:
            by_oid[oid].append(a)

    for oid, fills in by_oid.items():
        pnl_sum = 0.0
        has_pnl = False
        for f in fills:
            v = f.get("pnl")
            if v is not None:
                pnl_sum += float(v)
                has_pnl = True
        if has_pnl:
            pnl_by_order[oid] = {"pnl": pnl_sum, "method": "alpaca"}

    # ── Step 2: FIFO walk over the wider activity window ──
    fifo_lots: dict[str, deque[tuple[float, float]]] = defaultdict(deque)
    sorted_acts = sorted(fifo_activities, key=lambda a: a.get("transaction_time", ""))

    for a in sorted_acts:
        oid = a.get("order_id", "")
        sym = a.get("symbol", "")
        side, intent, _avg_price, _qty = intent_map.get(oid, ("", "", 0, 0))
        if not intent:
            intent = "buy_to_open" if side == "buy" else "sell_to_close"
        qty = float(a.get("qty") or 0)
        price = float(a.get("price") or 0)
        if qty <= 0 or price <= 0:
            continue

        if intent == "buy_to_open":
            fifo_lots[sym].append((qty, price))
        elif intent == "sell_to_close":
            # Always walk the FIFO queue for closing fills to keep state
            # consistent. If we already have pnl for this order (Alpaca-
            # native or a prior partial), accumulate the new match; else
            # initialize the entry.
            remaining = qty
            matched_pnl = 0.0
            matched_qty = 0.0
            while remaining > 1e-9 and fifo_lots[sym]:
                lot_qty, lot_price = fifo_lots[sym][0]
                matched = min(remaining, lot_qty)
                matched_pnl += matched * (price - lot_price)
                matched_qty += matched
                if matched >= lot_qty - 1e-9:
                    fifo_lots[sym].popleft()
                else:
                    fifo_lots[sym][0] = (lot_qty - matched, lot_price)
                remaining -= matched
            if matched_qty > 0 and oid not in pnl_by_order:
                pnl_by_order[oid] = {"pnl": matched_pnl, "method": "fifo"}
            elif matched_qty > 0 and pnl_by_order.get(oid, {}).get("method") == "fifo":
                # Aggregate across partial fills of the same order
                pnl_by_order[oid]["pnl"] += matched_pnl

    return pnl_by_order


# ── Telegram helper ────────────────────────────────────────────────────


def send_telegram(message: str) -> None:
    """Send HTML-formatted message via the telegram-notify CLI."""
    result = subprocess.run(
        ["python3", TELEGRAM_SCRIPT, message],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"[telegram] send failed: {result.stderr}", file=sys.stderr)
    else:
        print(result.stdout.strip())


# ── Formatting ─────────────────────────────────────────────────────────


def _fmt_price(p: str | None) -> str:
    if p is None:
        return "?"
    return f"${float(p):.2f}"


def _fmt_qty(q: str | None) -> str:
    if q is None:
        return "?"
    return f"{float(q):.6g}"


def _fmt_ts(ts: str | None) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.strftime("%b %d %H:%M UTC")
    except Exception:
        return ts[:19]


def _fmt_pnl(p: float | None) -> str:
    if p is None or abs(p) < 0.005:
        return ""
    sign = "+" if p > 0 else "-"
    return f"{sign}${abs(p):,.2f}"


def _fmt_pnl_or_dash(p: float | None, method: str | None) -> str:
    """Like _fmt_pnl, but for FIFO partial matches we render an em-dash to
    signal 'cost basis unknown' rather than a misleading $0.00."""
    if method == "fifo" and p is None:
        return "—"
    return _fmt_pnl(p)


def format_report(
    orders: list[dict[str, Any]],
    pnl_by_order: dict[str, dict[str, float]] | None = None,
    days_back: int = DEFAULT_DAYS_BACK,
) -> str:
    pnl_by_order = pnl_by_order or {}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M UTC")

    if not orders:
        return (
            f"\U0001F4CA <b>{SYSTEM_NAME} — Trade History (Last {days_back} Days)</b>\n"
            f"<i>{now_str}</i>\n\n"
            f"No filled orders in this period."
        )

    buys = [o for o in orders if o.get("side") == "buy"]
    sells = [o for o in orders if o.get("side") == "sell"]
    total_buy_vol = sum(
        float(o.get("filled_avg_price", 0) or 0) * float(o.get("filled_qty", 0) or 0)
        for o in buys
    )
    total_sell_vol = sum(
        float(o.get("filled_avg_price", 0) or 0) * float(o.get("filled_qty", 0) or 0)
        for o in sells
    )

    # Aggregate realized P&L across closing fills in this window
    total_realized = 0.0
    n_with_pnl = 0
    for o in orders:
        info = pnl_by_order.get(o.get("id", ""))
        if info and abs(info["pnl"]) >= 0.005:
            total_realized += info["pnl"]
            n_with_pnl += 1

    summary_lines = [
        f"\U0001F4CA <b>{SYSTEM_NAME} — Trade History (Last {days_back} Days)</b>",
        f"<i>{now_str}  |  {len(orders)} filled trade(s)</i>",
        "",
        f"<b>Summary:</b> {len(buys)} buy, {len(sells)} sell",
        f"Buy vol  <code>${total_buy_vol:,.2f}</code>",
        f"Sell vol <code>${total_sell_vol:,.2f}</code>",
    ]
    if n_with_pnl > 0:
        sign = "+" if total_realized >= 0 else "-"
        plural = "" if n_with_pnl == 1 else "s"
        summary_lines.append(
            f"Realized P&amp;L  <code>{sign}${abs(total_realized):,.2f}</code>  "
            f"<i>({n_with_pnl} close{plural})</i>"
        )
    summary_lines.append("")

    lines = summary_lines

    for o in orders:
        symbol = o.get("symbol", "?")
        side = (o.get("side") or "?").upper()
        qty = _fmt_qty(o.get("filled_qty") or o.get("qty"))
        price = _fmt_price(o.get("filled_avg_price"))
        filled_at = _fmt_ts(o.get("filled_at"))
        order_type = o.get("type") or o.get("order_type") or "?"
        intent = o.get("position_intent", "")

        emoji = "\U0001F7E2" if side == "BUY" else "\U0001F534"
        tag = ""
        if intent == "buy_to_open":
            tag = " [open]"
        elif intent == "sell_to_close":
            tag = " [close]"
        elif intent == "sell_to_open":
            tag = " [short open]"
        elif intent == "buy_to_close":
            tag = " [cover]"

        info = pnl_by_order.get(o.get("id", ""))
        pnl_str = _fmt_pnl_or_dash(info.get("pnl"), info.get("method")) if info else ""
        pnl_suffix = f"  |  P&amp;L <code>{pnl_str}</code>" if pnl_str else ""

        lines.append(
            f"{emoji} <b>{symbol}</b> {side} {qty} @ {price}"
            f"  |  <code>{order_type}</code>{tag}{pnl_suffix}"
        )
        lines.append(f"     <i>{filled_at}</i>")

    return "\n".join(lines)


# ── Main ───────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{SYSTEM_NAME} trade history → Telegram")
    parser.add_argument(
        "--days", type=int, default=DEFAULT_DAYS_BACK,
        help=f"Window in days (default {DEFAULT_DAYS_BACK})",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the message to stdout but do not send to Telegram",
    )
    args = parser.parse_args(argv)
    days_back = max(1, args.days)

    try:
        orders = fetch_filled_orders(days_back)
        activities = fetch_fill_activities(days_back)
        orders = _enrich_orders_with_intent(orders, activities)
        # Pull a wider activity window for the FIFO cost-basis walk so we
        # can compute P&L on closes whose opening buys predate the report
        # window. Also fetch all orders in the wider window for an
        # accurate intent map.
        fifo_window = max(days_back, FIFO_LOOKBACK_DAYS)
        if fifo_window > days_back:
            fifo_activities = fetch_fill_activities(fifo_window)
            all_window_orders = fetch_all_orders_for_window(fifo_window)
        else:
            fifo_activities = activities
            all_window_orders = orders
        pnl_by_order = compute_pnl_by_order(
            orders, activities, fifo_activities, all_window_orders
        )
        message = format_report(orders, pnl_by_order, days_back=days_back)
        print(message)
        if not args.dry_run:
            send_telegram(message)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()
        except Exception:
            pass
        error_msg = (
            f"\u274c <b>{SYSTEM_NAME} Trade History Failed</b>\n"
            f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M UTC')}</i>\n\n"
            f"Alpaca HTTP {e.code}: {body[:500]}"
        )
        print(error_msg, file=sys.stderr)
        if not args.dry_run:
            send_telegram(error_msg)
        return 1
    except Exception as exc:
        error_msg = (
            f"\u274c <b>{SYSTEM_NAME} Trade History Failed</b>\n"
            f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M UTC')}</i>\n\n"
            f"Error: {exc}"
        )
        print(error_msg, file=sys.stderr)
        if not args.dry_run:
            send_telegram(error_msg)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
