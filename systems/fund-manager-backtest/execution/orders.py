"""
Order Execution

Places bracket orders (entry + stop loss + take profit) via Alpaca.
Calculates position size using ATR-based Kelly (1/4 Kelly = 2.5% risk).
"""

import os
import math
from datetime import datetime, timezone, timedelta
from typing import Optional
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest, TakeProfitRequest, StopLossRequest
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestTradeRequest, StockLatestQuoteRequest
from db.mongo import get_collection
from db.log_setup import get_logger
from execution.risk import get_account, run_all_checks

load_dotenv()

log = get_logger(__name__)

RISK_PER_TRADE = float(os.getenv("RISK_PER_TRADE", "0.025"))
# ATR stop/target multipliers — env-tunable so backtest/sweep_stops.py can
# rebind them per-config. Default 3.0/6.0 is the sweep winner (backtest/
# sweep_stops_run2.log, 2023-24 1y window): +42.1% ret, Sharpe 2.59, maxDD
# 5.88%, 30 orders — beats stop4 (+35.4%) on return+Sharpe at equal DD, and
# beats stop2.5 (+42.4%) which churns 4x (128 orders) for no extra return.
# Caveat: validated on a 1y bull window; re-run sweep_stops for other regimes.
ATR_STOP_MULTIPLIER = float(os.getenv("ATR_STOP_MULTIPLIER", "3.0"))
ATR_TARGET_MULTIPLIER = float(os.getenv("ATR_TARGET_MULTIPLIER", "6.0"))

# ─── Phase-2 profitability flags (2026-08-16; default OFF = live behavior) ───
# EXIT_CHANDELIER: winner exit = 22d-high − 3×ATR(daily) chandelier trail,
# replacing the %-of-HWM trail. Fixes the v1 trail's gap-through hole (gate
# on CURRENT plpc ≥ 15% means a fade from +30% → −6% never exits) and its
# effective +53% activation. Take-profit legs stretch to 12×ATR so trends
# aren't capped at 2R.
EXIT_CHANDELIER = os.getenv("EXIT_CHANDELIER", "0").lower() in ("1", "true", "yes")
CHAN_LOOKBACK_DAYS = int(os.getenv("CHAN_LOOKBACK_DAYS", "22"))
CHAN_ATR_MULT = float(os.getenv("CHAN_ATR_MULT", "3.0"))
CHAN_MIN_GAIN = float(os.getenv("CHAN_MIN_GAIN", "0.05"))   # activate after +5% peak
CHAN_TP_MULT = float(os.getenv("CHAN_TP_MULT", "12.0"))     # stretched TP when on
# EXIT_TIGHTEN: (a) thesis-intact skip on −12% auto-exit only saves a position
# down to EXIT_HARD_FLOOR — beyond that, exit regardless; (b) halve per-trade
# risk when SPY 20d realized vol > 25% ann. (risk-managed momentum).
EXIT_TIGHTEN = os.getenv("EXIT_TIGHTEN", "0").lower() in ("1", "true", "yes")
EXIT_HARD_FLOOR = float(os.getenv("EXIT_HARD_FLOOR", "-0.18"))

# Chandelier mode stretches the bracket TP so winners aren't capped at 2R —
# the trail becomes the primary winner exit. Stop distance unchanged.
if EXIT_CHANDELIER:
    ATR_TARGET_MULTIPLIER = CHAN_TP_MULT

_trading_client: TradingClient | None = None
_data_client: StockHistoricalDataClient | None = None


def _paper_mode() -> bool:
    # Base URL wins (ALPACA_BASE_URL=paper-api.alpaca.markets in .env); the
    # ALPACA_PAPER flag is a fallback for envs that don't set the URL. The
    # system is paper by design — default True so a missing flag can never
    # silently send paper keys to the live API (bug fixed 2026-08-13: the
    # default was "false", which made place_order 401 on every submit).
    base = (os.getenv("ALPACA_BASE_URL") or "").lower()
    if "paper" in base:
        return True
    if "live" in base or "api.alpaca.markets" in base:
        return False
    return os.getenv("ALPACA_PAPER", "true").lower() == "true"


def get_trading_client() -> TradingClient:
    global _trading_client
    if _trading_client is None:
        _trading_client = TradingClient(
            api_key=os.getenv("ALPACA_API_KEY"),
            secret_key=os.getenv("ALPACA_SECRET_KEY"),
            paper=_paper_mode(),
        )
    return _trading_client


def _get_data_client() -> StockHistoricalDataClient:
    global _data_client
    if _data_client is None:
        _data_client = StockHistoricalDataClient(
            os.getenv("ALPACA_API_KEY"),
            os.getenv("ALPACA_SECRET_KEY"),
        )
    return _data_client


def get_live_entry_price(ticker: str) -> dict:
    """Freshest entry reference for a ticker.

    Order of preference:
      1. Alpaca IEX latest trade (real-time during market hours)
      2. Alpaca IEX latest quote midpoint
      3. None (caller falls back to the signal's weekly latest_close)

    SIP feed is blocked on this subscription ("subscription does not permit
    querying recent SIP data") but IEX latest trade/quote work (verified
    2026-08-13). ~1 call per candidate per daily run — well inside IEX
    rate limits, no monthly quota on Alpaca data.
    """
    try:
        tr = _get_data_client().get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=ticker, feed="iex")
        ).get(ticker)
        price = getattr(tr, "price", None)
        if price is not None and float(price) > 0:
            return {"price": float(price), "source": "alpaca_iex_trade"}
    except Exception as e:
        log.warning(f"{ticker} IEX latest trade failed ({type(e).__name__}: {e}); trying quote midpoint")
    try:
        q = _get_data_client().get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=ticker, feed="iex")
        ).get(ticker)
        bid = float(getattr(q, "bid_price", 0) or 0)
        ask = float(getattr(q, "ask_price", 0) or 0)
        if bid > 0 and ask > 0 and ask >= bid:
            return {"price": round((bid + ask) / 2, 2), "source": "alpaca_iex_quote_mid"}
    except Exception as e:
        log.warning(f"{ticker} IEX latest quote failed ({type(e).__name__}: {e})")
    return {"price": None, "source": "unavailable"}


# ─── Order lifecycle sync ─────────────────────────────────────────────────
# Mongo order docs were written at submit time and never reconciled against
# Alpaca — fills sat as "submitted/PENDING_NEW" for days (e.g. OPXS filled
# 8/12 @11.15, doc still PENDING_NEW on 8/13). Stale GTC limit entries priced
# off weekly closes also never fill in a rallying market. sync_orders():
#   1. Reconciles every non-terminal Mongo order against Alpaca state.
#   2. Re-prices stale unfilled limit entries (age > ORDER_SYNC_MAX_AGE_HOURS)
#      at the live IEX price — cancel + re-submit same bracket geometry.
#   3. Cancels orders that exhausted their re-price budget so the next daily
#      signal pass re-decides the ticker at a fresh price.
# Called hourly by snapshot_intraday.py and daily by the signal engine.

ORDER_SYNC_MAX_AGE_HOURS = float(os.getenv("ORDER_SYNC_MAX_AGE_HOURS", "24"))
ORDER_SYNC_MAX_REPRICES = int(os.getenv("ORDER_SYNC_MAX_REPRICES", "2"))

_ALPACA_TERMINAL = {"filled", "canceled", "expired", "rejected", "stopped", "suspended", "done_for_day"}


def _alpaca_status(o) -> str:
    return str(o.status).split(".")[-1].lower()


def _reconcile_core_sim_order(doc: dict, broker_order, client, now, col_orders) -> dict:
    """Send a simulator's cumulative observation through the real reconciler."""
    from execution.core_sleeve import reconcile_core_fill

    status = _alpaca_status(broker_order)
    filled_qty = float(getattr(broker_order, "filled_qty", 0) or 0)
    filled_at = getattr(broker_order, "filled_at", None)
    truth = {
        "broker_order_id": str(getattr(broker_order, "id", None) or
                               doc.get("alpacaOrderId") or ""),
        "broker_status": status,
        "broker_qty": float(getattr(broker_order, "qty", 0) or
                            doc.get("shares", 0) or 0),
        "broker_side": str(getattr(broker_order, "side", None) or
                           doc.get("side") or "").split(".")[-1].lower(),
        "broker_limit_price": getattr(broker_order, "limit_price", None),
        "broker_filled_avg_price": getattr(broker_order, "filled_avg_price", None),
        "broker_filled_qty": int(filled_qty),
        "broker_filled_at": filled_at,
        "broker_created_at": getattr(broker_order, "created_at", None),
    }
    return reconcile_core_fill(
        client_order_id=doc.get("client_order_id"),
        broker_order_id=truth["broker_order_id"],
        cumulative_filled_qty=int(filled_qty),
        broker_status=status,
        filled_at=filled_at,
        now=now,
        state_col=get_collection("core_state"),
        orders_col=col_orders,
        positions_col=get_collection("positions"),
        broker_truth=truth,
    )


def sync_orders() -> dict:
    """Reconcile Mongo order docs with Alpaca; re-price stale limit entries.

    Returns {"reconciled": n, "filled": n, "rejected": n, "cancelled": n,
             "repriced": n, "skipped": n, "errors": n}
    """
    from db.mongo import get_collection

    col_orders = get_collection("orders")
    stats = {"reconciled": 0, "filled": 0, "rejected": 0, "cancelled": 0, "repriced": 0, "skipped": 0, "errors": 0}
    client = get_trading_client()
    now = datetime.now(timezone.utc)

    # Core orders can be partially filled and remain actionable.  Include
    # their explicit local lifecycle states so a later cumulative report is
    # reconciled instead of being stranded after the first partial fill.
    pending = list(col_orders.find({
        "status": {"$in": ["submitted", "pending", "partial",
                            "partially_filled"]},
    }))
    if not pending:
        return stats

    for doc in pending:
        ticker = doc.get("ticker", "?")
        al_id = doc.get("alpacaOrderId")
        if not al_id:
            stats["skipped"] += 1
            continue
        try:
            o = client.get_order_by_id(al_id)
        except Exception as e:
            # Only a genuine 404 means the order never existed / is gone from
            # Alpaca. Transient auth/network errors must NOT mark docs
            # cancelled — retry next cycle instead.
            code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
            if code == 404:
                log.warning(f"[SYNC] {ticker} order {al_id} not found on Alpaca — marking cancelled")
                col_orders.update_one(
                    {"_id": doc["_id"]}, {"$set": {"status": "cancelled", "cancel_reason": "alpaca_not_found", "updatedAt": now}})
                stats["cancelled"] += 1
                stats["reconciled"] += 1
            else:
                stats["errors"] += 1
                log.warning(f"[SYNC] {ticker} order lookup failed ({type(e).__name__}: {e}) — retry next cycle")
            continue

        st = _alpaca_status(o)
        stats["reconciled"] += 1

        if doc.get("sleeve") == "core" and ticker == "SPY":
            try:
                reconciled = _reconcile_core_sim_order(
                    doc, o, client, now, col_orders
                )
                if reconciled.get("terminal"):
                    if status := str(getattr(o, "status", "")).split(".")[-1].lower():
                        if status == "filled":
                            stats["filled"] += 1
                        elif status in ("rejected", "expired"):
                            stats["rejected"] += 1
                        elif status in ("canceled", "cancelled"):
                            stats["cancelled"] += 1
                if not reconciled.get("ok"):
                    stats["errors"] += 1
            except Exception as e:
                stats["errors"] += 1
                log.warning(
                    f"[SYNC] core {ticker} reconciliation failed "
                    f"({type(e).__name__}: {e})"
                )
            continue

        if st == "filled":
            avg = float(o.filled_avg_price or 0)
            filled = float(o.filled_qty or 0)
            col_orders.update_one(
                {"_id": doc["_id"]},
                {"$set": {"status": "filled", "alpaca_status": str(o.status),
                          "filled_avg_price": avg, "filled_shares": filled, "updatedAt": now}})
            stats["filled"] += 1
            log.info(f"[SYNC] {ticker} filled {filled}x @{avg:.2f} (doc was stale '{doc.get('alpaca_status')}')")
            continue

        if st in _ALPACA_TERMINAL:
            col_orders.update_one(
                {"_id": doc["_id"]}, {"$set": {"status": st, "alpaca_status": str(o.status), "updatedAt": now}})
            if st == "filled":
                stats["filled"] += 1
            elif st in ("rejected", "expired"):
                stats["rejected"] += 1
            else:
                stats["cancelled"] += 1
            log.info(f"[SYNC] {ticker} order terminal: {st} (was '{doc.get('alpaca_status')}')")
            continue

        # Still open on Alpaca (new/pending_new/held/accepted/partially_filled/...)
        col_orders.update_one({"_id": doc["_id"]}, {"$set": {"alpaca_status": str(o.status), "updatedAt": now}})

        if doc.get("order_type") != "limit" or doc.get("side") != "buy":
            continue  # market sells / TP legs: status sync only

        age_hours = (now - doc["createdAt"]).total_seconds() / 3600 if doc.get("createdAt") else 0
        if age_hours < ORDER_SYNC_MAX_AGE_HOURS:
            continue

        reprice_count = int(doc.get("reprice_count", 0) or 0)
        if reprice_count >= ORDER_SYNC_MAX_REPRICES:
            # Out of re-price budget: cancel outright, free the reserved buying
            # power, and let the next daily signal pass re-decide at fresh data.
            try:
                client.cancel_order_by_id(al_id)
                col_orders.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "cancelled", "cancel_reason": "reprice_exhausted", "updatedAt": now}})
                stats["cancelled"] += 1
                log.warning(f"[SYNC] {ticker} re-price budget exhausted ({reprice_count}) — cancelled, awaiting re-decision")
            except Exception as e:
                stats["errors"] += 1
                log.error(f"[SYNC] {ticker} cancel failed: {e}")
            continue

        # Atomically claim this order for re-pricing (guards concurrent runs)
        claim = col_orders.update_one(
            {"_id": doc["_id"], "status": "submitted"},
            {"$set": {"status": "syncing", "updatedAt": now}},
        )
        if claim.modifiedCount == 0:
            stats["skipped"] += 1
            continue

        try:
            result = _reprice_stale_limit(doc, o, client, col_orders, now)
            if result:
                stats["repriced"] += 1
            else:
                stats["skipped"] += 1
                col_orders.update_one({"_id": doc["_id"]}, {"$set": {"status": "submitted", "updatedAt": now}})
        except Exception as e:
            stats["errors"] += 1
            col_orders.update_one({"_id": doc["_id"]}, {"$set": {"status": "submitted", "updatedAt": now}})
            log.error(f"[SYNC] {ticker} re-price failed: {e}", exc_info=True)

    log.info(
        f"[SYNC] done: {stats['reconciled']} reconciled, {stats['filled']} filled, "
        f"{stats['rejected']} rejected, {stats['cancelled']} cancelled, "
        f"{stats['repriced']} repriced, {stats['skipped']} skipped, {stats['errors']} errors"
    )
    return stats


def _reprice_stale_limit(doc: dict, o, client, col_orders, now) -> bool:
    """Cancel a stale limit entry and re-submit it at the live IEX price.

    Keeps the original bracket geometry (ATR stop distance and reward:risk),
    re-anchored on the live price. Remaining qty is honored for partial fills.
    """
    ticker = doc["ticker"]
    live = get_live_entry_price(ticker)
    if not live["price"]:
        log.info(f"[SYNC] {ticker} no live price available — keeping stale limit")
        return False

    new_entry = round(float(live["price"]), 2)
    old_entry = float(doc.get("entry_price") or 0)
    if abs(new_entry - old_entry) / max(old_entry, 0.01) < 0.005 and int(doc.get("reprice_count", 0) or 0) > 0:
        # Already re-priced at essentially the same price — nothing to fix here.
        log.info(f"[SYNC] {ticker} live price ≈ current limit ({new_entry}≈{old_entry}) — nothing to do")
        return False

    sizing = doc.get("sizing") or {}
    stop_distance = float(sizing.get("stop_distance") or 0)
    rr = float(sizing.get("reward_risk_ratio") or (ATR_TARGET_MULTIPLIER / ATR_STOP_MULTIPLIER))
    if stop_distance <= 0:
        log.warning(f"[SYNC] {ticker} no stop_distance in sizing — cannot re-price safely")
        return False

    remaining = max(float(o.qty or 0) - float(o.filled_qty or 0), 0)
    if remaining <= 0:
        return False

    old_id = doc["alpacaOrderId"]
    client.cancel_order_by_id(old_id)
    # Verify the cancel landed (guard against a fill in the race window)
    try:
        check = client.get_order_by_id(old_id)
        if _alpaca_status(check) == "filled":
            col_orders.update_one(
                {"_id": doc["_id"]},
                {"$set": {"status": "filled", "alpaca_status": str(check.status),
                          "filled_avg_price": float(check.filled_avg_price or 0),
                          "filled_shares": float(check.filled_qty or 0), "updatedAt": now}})
            log.info(f"[SYNC] {ticker} filled during cancel race — reconciled instead of re-priced")
            return False
    except Exception:
        pass  # order gone → cancel landed

    stop_price = round(new_entry - stop_distance, 2)
    target_price = round(new_entry + stop_distance * rr, 2)
    shares = int(remaining)

    req = LimitOrderRequest(
        symbol=ticker,
        qty=shares,
        side=OrderSide.BUY,
        limit_price=round(new_entry, 2),
        time_in_force=TimeInForce.GTC,
        order_class=OrderClass.BRACKET,
        stop_loss=StopLossRequest(stop_price=round(stop_price, 2)),
        take_profit=TakeProfitRequest(limit_price=round(target_price, 2)),
    )
    new_order = client.submit_order(req)
    new_id = str(new_order.id)
    reprice_count = int(doc.get("reprice_count", 0) or 0) + 1

    new_doc = {
        "ticker": ticker,
        "run_id": doc.get("run_id", "sync"),
        "alpacaOrderId": new_id,
        "signal_id": doc.get("signal_id", ""),
        "decision": doc.get("decision", "BUY"),
        "final_score": doc.get("final_score"),
        "final_score_base": doc.get("final_score_base"),
        "social": doc.get("social"),
        "side": "buy",
        "order_type": "limit",
        "shares": shares,
        "entry_price": new_entry,
        "entry_source": live["source"],
        "stop_price": stop_price,
        "target_price": target_price,
        "sizing": {**sizing, "shares": shares, "entry_price": new_entry,
                   "stop_price": stop_price, "target_price": target_price},
        "status": "submitted",
        "alpaca_status": str(new_order.status),
        "reprice_count": reprice_count,
        "reprice_of": old_id,
        "createdAt": now,
    }
    col_orders.insert_one(new_doc)
    col_orders.update_one(
        {"_id": doc["_id"]},
        {"$set": {"status": "cancelled", "cancel_reason": "reprice", "reprice_to": new_id, "updatedAt": now}},
    )
    log.warning(
        f"[SYNC] {ticker} REPRICED {shares}x: ${old_entry:.2f} → ${new_entry:.2f} "
        f"(source={live['source']}, stop=${stop_price}, target=${target_price}, reprice #{reprice_count})"
    )
    return True


def calc_position_size(entry_price: float, atr: float, account_equity: float) -> dict:
    """
    ATR-based Kelly position sizing.
    Risk = 2.5% of equity × macro_adjustment
    Stop distance = 4 × ATR
    Shares = risk_amount / stop_distance

    Macro risk adjustment: reduces position size during recession/stagflation,
    normal during expansion. Uses cached FRED data from MongoDB to avoid API call.
    EXIT_TIGHTEN=1 adds a market-vol multiplier (SPY 20d realized vol > 25%
    ann. → risk halved; Barroso-Santa-Clara risk-managed momentum ≈ 2× Sharpe).
    """
    # Apply macro risk adjustment (0.5 in recession → 1.0 in expansion)
    macro_mult = 1.0
    try:
        from signals.macro import get_macro_risk_adjustment as _macro_adj
        macro_mult = _macro_adj()
    except Exception:
        pass  # FRED key not configured, use default

    vol_mult = _market_vol_multiplier() if EXIT_TIGHTEN else 1.0

    risk_amount = account_equity * RISK_PER_TRADE * macro_mult * vol_mult
    stop_distance = ATR_STOP_MULTIPLIER * atr
    if stop_distance <= 0:
        return {"error": "invalid_atr", "atr": atr}

    shares = math.floor(risk_amount / stop_distance)
    if shares < 1:
        return {
            "error": "position_too_small",
            "shares": shares,
            "risk_amount": round(risk_amount, 2),
            "stop_distance": round(stop_distance, 4),
        }

    stop_price = round(entry_price - stop_distance, 2)
    target_price = round(entry_price + (ATR_TARGET_MULTIPLIER * atr), 2)
    position_value = shares * entry_price

    sizing = {
        "shares": shares,
        "entry_price": entry_price,
        "stop_price": stop_price,
        "target_price": target_price,
        "stop_distance": round(stop_distance, 4),
        "risk_amount": round(risk_amount, 2),
        "position_value": round(position_value, 2),
        "position_pct_equity": round(position_value / account_equity * 100, 2),
        "reward_risk_ratio": ATR_TARGET_MULTIPLIER / ATR_STOP_MULTIPLIER,
    }
    if vol_mult != 1.0:
        sizing["vol_multiplier"] = vol_mult

    log.debug(
        f"Position sizing: {shares} shares × ${entry_price} = ${position_value:,.2f} "
        f"({sizing['position_pct_equity']}% of equity) | "
        f"stop=${stop_price} target=${target_price} R/R={sizing['reward_risk_ratio']:.1f} "
        f"risk=${risk_amount:.2f} (ATR={atr}, vol_mult={vol_mult})"
    )
    return sizing


def _market_vol_multiplier(
    lookback_days: int = 20,
    high_vol_ann: float = 0.25,
    cache_ttl_sec: int = 3600,
) -> float:
    """SPY realized-vol risk scaler (EXIT_TIGHTEN). Point-in-time safe:
    computed from daily bars, so live and backtest agree. 1.0 normally,
    0.5 when SPY 20d realized vol (annualized) exceeds `high_vol_ann`.
    Permissive (1.0) on any data failure.
    """
    # Cache keyed on datetime.now() (NOT time.time()): the backtest freezes
    # datetime.now() per sim day so this re-evaluates daily; a real-clock key
    # would compute once and serve a stale multiplier for the whole run.
    now = datetime.now(timezone.utc).timestamp()
    cache = _market_vol_multiplier._cache
    if now - cache.get("ts", 0) < cache_ttl_sec and cache.get("data") is not None:
        return cache["data"]
    mult = 1.0
    try:
        import pandas as pd
        from signals.technical import fetch_bars_daily
        df = fetch_bars_daily("SPY", days=lookback_days * 3)
        if df is not None and not df.empty and len(df) >= lookback_days:
            rets = df["close"].tail(lookback_days + 1).pct_change().dropna()
            vol_ann = float(rets.std() * (252 ** 0.5))
            if vol_ann > high_vol_ann:
                mult = 0.5
            log.debug(f"market vol multiplier: SPY {lookback_days}d vol={vol_ann:.1%} ann → x{mult}")
    except Exception as e:
        log.debug(f"market vol multiplier failed (permissive x1.0): {e}")
    _market_vol_multiplier._cache = {"ts": now, "data": mult}
    return mult


_market_vol_multiplier._cache = {"ts": 0, "data": None}  # type: ignore[attr-defined]


def place_order(signal: dict) -> dict:
    """
    Execute a bracket order for a signal.
    Runs risk checks first, then places order via Alpaca.
    """
    ticker = signal["ticker"]
    decision = signal["decision"]
    order_type = signal.get("order_type", "limit")
    # Entry reference: live IEX price first (freshest), weekly latest_close fallback.
    live = get_live_entry_price(ticker)
    if live["price"]:
        entry_price = round(live["price"], 2)
        entry_source = live["source"]
    else:
        entry_price = round(signal.get("latest_close"), 2) if signal.get("latest_close") else None
        entry_source = "weekly_close"
    atr = signal.get("atr")
    run_id = signal.get("run_id", "?")

    log.info(f"[{run_id}] Executing order for {ticker} — {decision} score={signal.get('final_score', 0):.4f}")

    col_signals = get_collection("signals")
    col_orders = get_collection("orders")

    # 1. Risk checks
    passed, reasons = run_all_checks(ticker, signal)
    if not passed:
        log.warning(f"[{run_id}] {ticker} BLOCKED by risk: {reasons}")
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "blocked", "block_reasons": reasons}},
        )
        return {"status": "blocked", "reasons": reasons}

    # 2. Validate inputs
    if not entry_price or not atr:
        msg = f"missing entry_price={entry_price!r} or atr={atr!r}"
        log.error(f"[{run_id}] {ticker} order skipped — {msg}")
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": msg}},
        )
        return {"status": "error", "reason": msg}

    # 3. Position sizing
    account = get_account()
    sizing = calc_position_size(entry_price, atr, account["equity"])
    if "error" in sizing:
        log.warning(f"[{run_id}] {ticker} sizing error: {sizing}")
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": sizing["error"], "sizing_detail": sizing}},
        )
        return {"status": "error", "reason": sizing["error"]}

    # 3b. Hard cap: max single position as % of equity (env-configurable for backtest tuning)
    MAX_POSITION_PCT = float(os.getenv("MAX_POSITION_PCT", "5.0"))
    if sizing["position_pct_equity"] > MAX_POSITION_PCT:
        old_shares = sizing["shares"]
        old_pct = sizing["position_pct_equity"]
        max_position_value = account["equity"] * (MAX_POSITION_PCT / 100.0)
        max_shares = math.floor(max_position_value / entry_price)

        if max_shares < 1:
            reason = f"position_size_cap: scaling down left 0 shares (max_position_value=${max_position_value:.2f})"
            log.warning(f"[{run_id}] {ticker} BLOCKED — {reason}")
            col_signals.update_one(
                {"_id": signal["_id"]},
                {"$set": {"status": "blocked", "block_reasons": [reason]}},
            )
            return {"status": "blocked", "reasons": [reason]}

        log.info(
            f"[{run_id}] {ticker} position size ({old_pct}%) exceeds {MAX_POSITION_PCT}% cap. "
            f"Scaling down shares from {old_shares} to {max_shares}"
        )

        sizing["shares"] = max_shares
        sizing["position_value"] = round(max_shares * entry_price, 2)
        sizing["position_pct_equity"] = round(sizing["position_value"] / account["equity"] * 100, 2)
        sizing["stop_price"] = round(entry_price - sizing["stop_distance"], 2)
        sizing["target_price"] = round(entry_price + (ATR_TARGET_MULTIPLIER * atr), 2)

    shares = sizing["shares"]
    stop_price = sizing["stop_price"]
    target_price = sizing["target_price"]
    side = OrderSide.BUY if signal["side"] == "buy" else OrderSide.SELL

    log.info(
        f"[{run_id}] Placing {order_type} {side.value} {shares}x {ticker} "
        f"@ ${entry_price} (source={entry_source}) | stop=${stop_price} | target=${target_price} | "
        f"value=${sizing['position_value']:,.2f} ({sizing['position_pct_equity']}% equity)"
    )

    # 4. TSFA Guard: Dedup — skip if an order for this ticker already exists today
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    existing_today = col_orders.find_one({
        "ticker": ticker,
        "side": "buy",
        "createdAt": {"$gte": today_start},
    })
    if existing_today:
        log.warning(
            f"[{run_id}] {ticker} buy order SKIPPED — "
            f"already placed today ({existing_today['status']} order_id={existing_today.get('alpacaOrderId', '?')})"
        )
        return {"status": "skipped", "reasons": ["TSFA guard: one buy per ticker per day"]}

    # 5. Place bracket order
    client = get_trading_client()
    try:
        if order_type == "market":
            req = MarketOrderRequest(
                symbol=ticker,
                qty=shares,
                side=side,
                time_in_force=TimeInForce.GTC,
                order_class=OrderClass.BRACKET,
                stop_loss=StopLossRequest(stop_price=round(stop_price, 2)),
                take_profit=TakeProfitRequest(limit_price=round(target_price, 2)),
            )
        else:
            req = LimitOrderRequest(
                symbol=ticker,
                qty=shares,
                side=side,
                limit_price=round(entry_price, 2),
                time_in_force=TimeInForce.GTC,
                order_class=OrderClass.BRACKET,
                stop_loss=StopLossRequest(stop_price=round(stop_price, 2)),
                take_profit=TakeProfitRequest(limit_price=round(target_price, 2)),
            )

        order = client.submit_order(req)
        order_id = str(order.id)

        # 6. Persist order to MongoDB
        order_doc = {
            "ticker": ticker,
            "run_id": run_id,
            "alpacaOrderId": order_id,
            "signal_id": str(signal.get("_id", "")),
            "decision": decision,
            "final_score": signal.get("final_score"),
            "final_score_base": signal.get("final_score_base"),
            "social": signal.get("social"),  # SVC vector at decision time
            "side": signal["side"],
            "order_type": order_type,
            "shares": shares,
            "entry_price": entry_price,
            "entry_source": entry_source,
            "stop_price": stop_price,
            "target_price": target_price,
            "sizing": sizing,
            "status": "submitted",
            "alpaca_status": str(order.status),
            "createdAt": datetime.now(timezone.utc),
        }
        col_orders.insert_one(order_doc)

        # 7. Mark signal as executed
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "executed", "order_id": order_id}},
        )

        log.info(
            f"[{run_id}] ORDER PLACED: {ticker} {side.value} {shares} shares "
            f"order_id={order_id} status={order.status}"
        )
        return {"status": "submitted", "order_id": order_id, "sizing": sizing}

    except Exception as e:
        log.error(f"[{run_id}] Failed to place order for {ticker}: {e}", exc_info=True)
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": str(e)}},
        )
        return {"status": "error", "reason": str(e)}


# 14d window: bracket legs are submitted with the parent entry, so their
# fill can lag the entry by days/weeks. 7d missed e.g. the LRN TP leg
# (submitted 8/4-8/5, filled 8/6) on a 8/13 run.
ALPACA_ORDER_IMPORT_DAYS = int(os.getenv("ALPACA_ORDER_IMPORT_DAYS", "14"))


def import_alpaca_orders() -> dict:
    """Mirror every FILLED Alpaca order into Mongo `orders`.

    Idempotent by alpacaOrderId. Catches trades placed by other paths — the
    adaptive-trading skill (opencode agent in trading-cron.sh), ai-team
    stock_tools, manual paper trades — that never write order docs. Without
    this the dashboard's Recent Orders and the engine's 30-day rebuy cooldown
    are blind to them (observed 2026-08-13: BMI/CALM market sells + LRN TP
    fill absent from `orders`).
    """
    from db.mongo import get_collection
    from alpaca.trading.requests import GetOrdersRequest
    from alpaca.trading.enums import QueryOrderStatus

    col = get_collection("orders")
    client = get_trading_client()
    since = datetime.now(timezone.utc) - timedelta(days=ALPACA_ORDER_IMPORT_DAYS)

    try:
        orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.CLOSED, after=since))
    except Exception as e:
        log.warning(f"Order import fetch failed ({type(e).__name__}: {e})")
        return {"imported": 0, "skipped": 0, "errors": 1}

    imported = 0
    skipped = 0
    for o in orders:
        st = _alpaca_status(o)
        if st != "filled":
            continue
        oid = str(o.id)
        qty = float(o.filled_qty or 0)
        avg = float(o.filled_avg_price or 0)
        if qty <= 0:
            continue
        side = str(o.side).split(".")[-1].lower()
        otype = str(o.type).split(".")[-1].lower()
        oclass = None
        try:
            oclass = str(o.order_class).split(".")[-1].lower()
        except Exception:
            pass
        doc = {
            "ticker": str(o.symbol).upper(),
            "run_id": "alpaca-import",
            "alpacaOrderId": oid,
            "signal_id": "",
            "decision": "BUY" if side == "buy" else "SELL",
            "final_score": None,
            "side": side,
            "order_type": otype,
            "shares": qty,
            "entry_price": avg,
            "stop_price": float(o.stop_price) if o.stop_price else None,
            "target_price": float(o.limit_price) if (o.limit_price and side == "sell") else None,
            "sizing": None,
            "status": "filled",
            "alpaca_status": str(o.status),
            "filled_avg_price": avg,
            "filled_shares": qty,
            "order_class": oclass,
            "source": "alpaca_import",
            "createdAt": o.submitted_at or o.created_at or datetime.now(timezone.utc),
        }
        res = col.update_one({"alpacaOrderId": oid}, {"$setOnInsert": doc}, upsert=True)
        if res.upserted_id is not None:
            imported += 1
            log.info(f"[IMPORT] {doc['ticker']} {side} {qty}x @{avg:.2f} ({otype}) — imported to orders")
        else:
            skipped += 1

    log.info(f"[IMPORT] done: {imported} imported, {skipped} already tracked")
    return {"imported": imported, "skipped": skipped, "errors": 0}


def place_sell_order(signal: dict) -> dict:
    """Close an existing position for a SELL/STRONG_SELL signal.

    Long-only book: sells always close, never open shorts. Qty comes from the
    live position (not ATR sizing). Returns {"status": "submitted"|"skipped"|
    "error", ...}.
    """
    ticker = signal["ticker"]
    run_id = signal.get("run_id", "?")
    client = get_trading_client()
    col_signals = get_collection("signals")
    col_orders = get_collection("orders")

    try:
        pos = client.get_open_position(ticker)
    except Exception as e:
        # No open position → nothing to sell
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": f"no_position: {type(e).__name__}"}})
        return {"status": "skipped", "reasons": [f"no_position ({type(e).__name__})"]}
    if not pos:
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": "no_position"}})
        return {"status": "skipped", "reasons": ["no_position"]}

    qty = float(pos.qty or 0)
    if qty <= 0:
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": "zero_qty"}})
        return {"status": "skipped", "reasons": ["zero_qty"]}

    # One sell per ticker per day (mirrors the buy-side TSFA guard)
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    if col_orders.find_one({"ticker": ticker, "side": "sell", "createdAt": {"$gte": today_start}}):
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": "sell_already_today"}})
        return {"status": "skipped", "reasons": ["sell already placed today"]}

    order_type = signal.get("order_type", "market")
    avg_entry = float(pos.avg_entry_price or 0)

    try:
        if order_type == "market":
            req = MarketOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY)
        else:
            live = get_live_entry_price(ticker)
            limit_price = live["price"] if live["price"] else None
            if not limit_price:
                req = MarketOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY)
                order_type = "market"
            else:
                req = LimitOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL,
                                        limit_price=round(float(limit_price), 2), time_in_force=TimeInForce.DAY)
        order = client.submit_order(req)
        order_id = str(order.id)
    except Exception as e:
        log.error(f"[{run_id}] {ticker} SELL placement failed: {e}", exc_info=True)
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "error", "error": str(e)}})
        return {"status": "error", "reason": str(e)}

    order_doc = {
        "ticker": ticker,
        "run_id": run_id,
        "alpacaOrderId": order_id,
        "signal_id": str(signal.get("_id", "")),
        "decision": signal.get("decision", "SELL"),
        "final_score": signal.get("final_score"),
        "side": "sell",
        "order_type": order_type,
        "shares": qty,
        "entry_price": avg_entry,
        "stop_price": None,
        "target_price": None,
        "sizing": None,
        "status": "submitted",
        "alpaca_status": str(order.status),
        "createdAt": datetime.now(timezone.utc),
    }
    col_orders.insert_one(order_doc)
    col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "executed", "order_id": order_id}})
    log.info(f"[{run_id}] SELL ORDER PLACED: {ticker} {qty}x {order_type} order_id={order_id} status={order.status}")

    try:
        _record_reflection_on_close(
            ticker=ticker, entry_price=avg_entry,
            exit_price=float(pos.current_price or avg_entry),
            shares=qty, realized_pnl_pct=float(pos.unrealized_plpc or 0) * 100,
            holding_days=0, exit_reason="signal_sell",
        )
    except Exception as e:
        log.warning(f"{ticker} sell reflection failed (non-fatal): {e}")

    return {"status": "submitted", "order_id": order_id}


TRAIL_STOP_ACTIVATE = float(os.getenv("TRAIL_STOP_ACTIVATE", "0.15"))
TRAIL_STOP_PCT = float(os.getenv("TRAIL_STOP_PCT", "0.25"))


def _chandelier_levels(ticker: str, entry_price: float) -> tuple[Optional[float], Optional[float]]:
    """Chandelier trail level + peak gain for a position.

    trail = max(close, high) over CHAN_LOOKBACK_DAYS daily bars − CHAN_ATR_MULT × ATR(14d)
    peak_gain = (lookback_high / entry) − 1   [activation: ≥ CHAN_MIN_GAIN]

    Returns (trail_level, peak_gain) or (None, None) when daily bars are
    unavailable (caller keeps the position — hard bracket stop still protects).
    """
    try:
        import pandas_ta as ta
        from signals.technical import fetch_bars_daily
        df = fetch_bars_daily(ticker, days=CHAN_LOOKBACK_DAYS * 3)
        if df is None or df.empty or len(df) < 15 or not entry_price:
            return None, None
        lookback = df.tail(CHAN_LOOKBACK_DAYS)
        hi = float(lookback["high"].max())
        atr_s = ta.atr(df["high"], df["low"], df["close"], length=14)
        atr = float(atr_s.iloc[-1]) if atr_s is not None and not atr_s.empty else None
        if not atr or atr <= 0:
            return None, None
        trail = hi - CHAN_ATR_MULT * atr
        peak_gain = hi / entry_price - 1.0
        return round(trail, 2), peak_gain
    except Exception as e:
        log.debug(f"{ticker} chandelier computation failed: {e}")
        return None, None


def trail_profit_stops() -> list[dict]:
    """Trailing profit stop for winners.

    Tracks each position's high-water mark (Mongo `position_hwm`). Once a
    position is up ≥ TRAIL_STOP_ACTIVATE, a sell fires when price falls below
    hwm × (1 − TRAIL_STOP_PCT). Locks in gains that would otherwise
    round-trip to the static bracket stop. Runs hourly (snapshot_intraday) +
    daily (engine). HWM resets when the entry price changes (new round trip).

    EXIT_CHANDELIER=1 switches the trail to a chandelier (22d-high − 3×ATR
    daily): activation keys on PEAK gain (not current), so a gap from +30%
    to −6% still exits — the v1 %-trail's blind spot.
    """
    from db.mongo import get_collection

    client = get_trading_client()
    col_orders = get_collection("orders")
    col_hwm = get_collection("position_hwm")
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    try:
        positions = client.get_all_positions()
    except Exception as e:
        log.warning(f"Trailing stop scan failed to fetch positions: {e}")
        return []

    results = []
    for pos in positions:
        ticker = pos.symbol
        current = float(pos.current_price or 0)
        qty = float(pos.qty or 0)
        plpc = float(pos.unrealized_plpc or 0)
        avg_entry = float(pos.avg_entry_price or 0)
        if current <= 0 or qty <= 0:
            continue

        stored = None
        try:
            stored = col_hwm.find_one({"_id": ticker})
        except Exception:
            pass

        # Reset HWM if the position was re-entered at a materially different price
        if stored and avg_entry > 0 and abs(float(stored.get("avg_entry_price") or 0) - avg_entry) / avg_entry > 0.005:
            stored = None

        stored_hwm = float(stored.get("hwm_price") or 0) if stored else 0.0
        hwm = max(stored_hwm, current)
        try:
            col_hwm.update_one(
                {"_id": ticker},
                {"$set": {"_id": ticker, "hwm_price": hwm, "avg_entry_price": avg_entry,
                          "updated_at": datetime.now(timezone.utc).isoformat()}},
                upsert=True,
            )
        except Exception as e:
            log.warning(f"Trailing stop HWM write failed for {ticker}: {e}")

        if EXIT_CHANDELIER:
            trail_level, peak_gain = _chandelier_levels(ticker, avg_entry)
            if trail_level is None:
                continue  # no daily bars — bracket stop still protects
            if peak_gain < CHAN_MIN_GAIN:
                continue  # not activated yet (peak gain below threshold)
            if current > trail_level:
                continue
            trail_price = trail_level
            trigger_detail = f"chandelier 22d-high−{CHAN_ATR_MULT}×ATR={trail_level:.2f} (peak={peak_gain:+.1%})"
        else:
            if plpc < TRAIL_STOP_ACTIVATE:
                continue
            trail_price = hwm * (1 - TRAIL_STOP_PCT)
            if current > trail_price:
                continue
            trigger_detail = f"hwm trail {hwm:.2f}×(1−{TRAIL_STOP_PCT:.0%})"

        # Dedup: one sell per ticker per day (covers engine SELLs + auto-exit)
        if col_orders.find_one({"ticker": ticker, "side": "sell", "createdAt": {"$gte": today_start}}):
            continue

        log.warning(
            f"[TRAIL] {ticker} triggered: price {current:.2f} ≤ trail {trail_price:.2f} "
            f"(pnl={plpc:+.1%}, {trigger_detail})"
        )
        try:
            req = MarketOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY)
            order = client.submit_order(req)
            order_id = str(order.id)
            col_orders.insert_one({
                "ticker": ticker,
                "run_id": "trailing-stop",
                "alpacaOrderId": order_id,
                "signal_id": "",
                "decision": "TRAILING_STOP",
                "final_score": None,
                "side": "sell",
                "order_type": "market",
                "shares": qty,
                "entry_price": avg_entry,
                "stop_price": round(trail_price, 2),
                "target_price": None,
                "sizing": None,
                "status": "submitted",
                "alpaca_status": str(order.status),
                "createdAt": datetime.now(timezone.utc),
            })
            log.info(f"[TRAIL] {ticker} sell submitted — id={order_id}")
            results.append({"ticker": ticker, "status": "submitted", "order_id": order_id, "pnl_pct": plpc * 100})
            try:
                _record_reflection_on_close(
                    ticker=ticker, entry_price=avg_entry, exit_price=current,
                    shares=qty, realized_pnl_pct=plpc * 100, holding_days=0,
                    exit_reason="trailing_stop",
                )
            except Exception as e:
                log.warning(f"{ticker} trail reflection failed (non-fatal): {e}")
        except Exception as e:
            log.error(f"[TRAIL] {ticker} sell failed: {e}", exc_info=True)
            results.append({"ticker": ticker, "status": "error", "reason": str(e)})

    if results:
        log.warning(f"[TRAIL] exits: {[(r.get('ticker'), r.get('status')) for r in results]}")
    return results


def auto_exit_stop_violations() -> list[dict]:
    """
    Scan open positions for stop-loss violations (pnl <= -12%) and
    submit market sell orders to exit. Returns list of exit results.

    Before selling, checks if the fundamental thesis is still intact.
    If fundamentals are strong, the exit is skipped — the drawdown is
    treated as normal volatility, not thesis break.

    Threshold widened from -5% to -12% for monthly/quarterly holding (2026-05-26).
    """
    from execution.risk import check_stop_loss_violations, get_account, check_thesis_intact

    violators = check_stop_loss_violations()
    if not violators:
        log.info("No stop-loss violations found")
        return []

    client = get_trading_client()
    col_orders = get_collection("orders")
    results = []
    skipped = []

    for v in violators:
        ticker = v["symbol"]
        qty = v["qty"]

        # Thesis check: don't exit if fundamentals still support the position
        thesis_intact, thesis_detail = check_thesis_intact(ticker)
        if thesis_intact:
            # EXIT_TIGHTEN: thesis can only save a drawdown down to the hard
            # floor (default −18%). Beyond it, exit regardless — a static
            # score snapshot is not evidence enough to ride a crash.
            if EXIT_TIGHTEN and v["pnl_pct"] / 100.0 <= EXIT_HARD_FLOOR:
                log.warning(
                    f"[AUTO-EXIT] {ticker}: thesis intact BUT pnl={v['pnl_pct']}% "
                    f"≤ hard floor {EXIT_HARD_FLOOR:.0%} — exiting anyway"
                )
            else:
                log.warning(
                    f"[AUTO-EXIT] SKIPPED {ticker}: pnl={v['pnl_pct']}% but "
                    f"thesis intact ({thesis_detail}) — treating as normal volatility"
                )
                skipped.append({"ticker": ticker, "pnl_pct": v["pnl_pct"], "reason": f"thesis_intact: {thesis_detail}"})
                continue

        log.warning(
            f"[AUTO-EXIT] Selling {ticker}: {qty} shares at market "
            f"(pnl={v['pnl_pct']}%, thesis={thesis_detail})"
        )
        try:
            req = MarketOrderRequest(
                symbol=ticker,
                qty=qty,
                side=OrderSide.SELL,
                time_in_force=TimeInForce.DAY,
            )
            order = client.submit_order(req)
            order_id = str(order.id)

            order_doc = {
                "ticker": ticker,
                "run_id": "auto-exit",
                "alpacaOrderId": order_id,
                "signal_id": "",
                "decision": "AUTO_EXIT_STOP_LOSS",
                "final_score": None,
                "side": "sell",
                "order_type": "market",
                "shares": qty,
                "entry_price": v["avg_entry"],
                "stop_price": None,
                "target_price": None,
                "sizing": None,
                "status": "submitted",
                "alpaca_status": str(order.status),
                "createdAt": datetime.now(timezone.utc),
            }
            col_orders.insert_one(order_doc)

            log.info(f"[AUTO-EXIT] {ticker} sell order submitted — id={order_id}")
            results.append({"ticker": ticker, "status": "submitted", "order_id": order_id, "pnl_pct": v["pnl_pct"]})

            # Record reflection for the closed-loop learning loop
            _record_reflection_on_close(
                ticker=ticker,
                entry_price=v["avg_entry"],
                exit_price=v.get("current_price", v["avg_entry"]),
                shares=qty,
                realized_pnl_pct=v["pnl_pct"],
                holding_days=v.get("holding_days", 0),
                exit_reason="stop_loss",
            )
        except Exception as e:
            log.error(f"[AUTO-EXIT] Failed to sell {ticker}: {e}", exc_info=True)
            results.append({"ticker": ticker, "status": "error", "reason": str(e), "pnl_pct": v["pnl_pct"]})

    if skipped:
        log.info(f"[AUTO-EXIT] Skipped {len(skipped)} violators (thesis intact): {[s['ticker'] for s in skipped]}")
    return results


def _record_reflection_on_close(
    ticker: str,
    entry_price: float,
    exit_price: float,
    shares: float,
    realized_pnl_pct: float,
    holding_days: int,
    exit_reason: str,
) -> Optional[str]:
    """Generate and persist a reflection when a trade closes.

    The reflection module computes alpha-vs-SPY and stores a 1-2 sentence
    takeaway in MongoDB. The next debate run for this ticker (or any ticker
    with a similar pattern) reads these via `reflection.get_reflections_for_ticker`
    and injects them into the LLM prompt — closing the feedback loop.

    Failures here are non-fatal: the exit order already succeeded.
    """
    try:
        from reflection import (
            build_reflection_text,
            record_reflection,
        )
        from datetime import datetime, timezone

        # Look up SPY return over the holding window for alpha computation
        benchmark_pnl_pct = 0.0
        try:
            import yfinance as yf
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=max(holding_days, 1))
            spy = yf.Ticker("SPY").history(start=start, end=end)
            if not spy.empty and len(spy) >= 2:
                benchmark_pnl_pct = ((spy["Close"].iloc[-1] / spy["Close"].iloc[0]) - 1) * 100
        except Exception:
            pass  # benchmark is optional; alpha will be ≈ realized_pnl_pct

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        trade_date = today  # approximate; full trade_date tracking can be added later
        alpha = round(realized_pnl_pct - benchmark_pnl_pct, 4)

        text = build_reflection_text(
            ticker, realized_pnl_pct, alpha, exit_reason,
        )
        _id = record_reflection(
            ticker=ticker,
            trade_date=trade_date,
            close_date=today,
            entry_price=entry_price,
            exit_price=exit_price,
            shares=shares,
            realized_pnl=realized_pnl_pct * entry_price * shares / 100,
            realized_pnl_pct=realized_pnl_pct,
            holding_days=holding_days,
            exit_reason=exit_reason,
            benchmark_pnl_pct=benchmark_pnl_pct,
            reflection_text=text,
            lesson_tags=[exit_reason],
        )
        log.info(
            f"reflection.recorded ticker={ticker} alpha={alpha:+.2f}% "
            f"reason={exit_reason} _id={_id}"
        )
        return _id
    except Exception as e:
        log.warning(f"reflection.failed ticker={ticker} err={e}")
        return None
