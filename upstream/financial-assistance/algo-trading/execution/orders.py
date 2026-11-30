"""
Order Execution

Places bracket orders (entry + stop loss + take profit) via Alpaca.
Calculates position size using ATR-based Kelly (1/4 Kelly = 2.5% risk).
"""

import os
import math
import uuid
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
from execution.risk import get_account, run_all_checks, _fm_tracked_symbols

# override=True: app .env is authoritative over ambient env (2026-10-13 env-precedence fix).
load_dotenv(override=True)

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

# ─── MiroFish live pilot (2026-09-08; default ON per user approval) ───
# Bounded influence only: the latest completed T+1 SPY forecast may REDUCE new
# discretionary BUY sizes by at most 10%. Never initiates trades, forces exits,
# increases exposure, or bypasses risk checks. Kill switch: FM_MIROFISH_SIZING_ENABLED=0.
# Explicit exception to the 126-session promotion gate (MIROFISH-FM-PLAN.md §9):
# activation requires a valid live forecast + safety checks, not 126 sessions.
FM_MIROFISH_SIZING_ENABLED = os.getenv("FM_MIROFISH_SIZING_ENABLED", "1").lower() in ("1", "true", "yes", "on")
try:
    FM_MIROFISH_MAX_REDUCTION = float(os.getenv("FM_MIROFISH_MAX_REDUCTION", "0.10"))
except (TypeError, ValueError):
    FM_MIROFISH_MAX_REDUCTION = 0.0
FM_MIROFISH_FORECAST_PATH = os.path.expanduser(os.getenv(
    "FM_MIROFISH_FORECAST_PATH", "~/.mirofish/fm/forecasts.jsonl"))

_trading_client: TradingClient | None = None
_data_client: StockHistoricalDataClient | None = None


def _mirofish_et_now():
    from signals.mirofish_tilt import ny_now
    return ny_now()


def _mirofish_exchange_open_dates():
    """Authoritative NYSE open dates from the shared MiroFish calendar helper."""
    try:
        from signals.mirofish_tilt import exchange_open_dates
        return exchange_open_dates(now=_mirofish_et_now(), client=get_trading_client())
    except Exception:
        return None


def _mirofish_is_trading_day(date_str: str, open_dates=None) -> bool:
    if open_dates is None:
        open_dates = _mirofish_exchange_open_dates()
    return bool(open_dates) and date_str in open_dates


def _mirofish_next_session(date_str: str, open_dates=None) -> str | None:
    """Next NYSE session strictly after date_str; never a weekday approximation."""
    if open_dates is None:
        open_dates = _mirofish_exchange_open_dates()
    from signals.mirofish_tilt import next_open_session
    return next_open_session(date_str, open_dates)


def _mirofish_latest_valid_forecast():
    """Latest validated, dashboard-confirmed SPY forecast, or None. Never raises."""
    try:
        path = FM_MIROFISH_FORECAST_PATH
        if not os.path.exists(path):
            return None
        latest = None
        import json as _json
        with open(path) as f:
            for line in f:
                try:
                    r = _json.loads(line)
                except Exception:
                    continue
                if (not isinstance(r, dict) or r.get("status") != "ok"
                        or r.get("dashboard_delivered") is not True
                        or r.get("validation_errors") != []):
                    continue
                fc = r.get("forecast") or {}
                snapshot = r.get("snapshot") or {}
                digest = snapshot.get("sha256")
                if (fc.get("schema_version") != "fm-mirofish-forecast/v1"
                        or fc.get("target") != "SPY" or not fc.get("forecast_id")
                        or not r.get("run_id") or fc.get("run_id") != r["run_id"]
                        or not isinstance(digest, str) or len(digest) != 64
                        or any(c not in "0123456789abcdef" for c in digest)
                        or fc.get("input_snapshot_sha256") != digest
                        or fc.get("session_date") != snapshot.get("session_date")
                        or set(fc.get("horizons", {})) != {"t1", "t5", "t20"}
                        or not fc["horizons"].get("t1")):
                    continue
                latest = r
        return latest
    except Exception:
        return None


def apply_mirofish_sizing(ticker: str, sizing: dict, signal: dict) -> dict:
    """Bounded MiroFish BUY-size reduction. Returns attribution dict for sizing/order docs.

    Applies only when ALL hold: sizing enabled, BUY side, new BUY decision,
    shares >= 10, fresh T+1 forecast (today == next session after forecast),
    t1 prob_up < 0.50 and expected_return_bps < 0. Reduction is
    floor(shares * MAX_REDUCTION), capped at 10%, never increasing size.
    Fail-closed: any missing/stale/invalid input leaves sizing unchanged.
    """
    attribution = {"applied": False, "reason": "init"}
    try:
        if not FM_MIROFISH_SIZING_ENABLED:
            attribution["reason"] = "disabled"
            return attribution
        if not _paper_mode():
            attribution["reason"] = "paper_only"
            return attribution
        if str(signal.get("side", "")).lower() != "buy":
            attribution["reason"] = "not_buy_side"
            return attribution
        if str(signal.get("decision", "")).upper() not in ("BUY", "STRONG_BUY"):
            attribution["reason"] = "not_buy_decision"
            return attribution
        raw_shares = sizing.get("shares", 0) or 0
        if (not isinstance(raw_shares, (int, float)) or isinstance(raw_shares, bool)
                or not math.isfinite(raw_shares) or int(raw_shares) != raw_shares):
            attribution["reason"] = "invalid_shares"
            return attribution
        shares = int(raw_shares)
        if shares < 10:
            attribution.update({"reason": "too_small", "shares": shares})
            return attribution
        rec = _mirofish_latest_valid_forecast()
        if not rec:
            attribution["reason"] = "no_valid_forecast"
            return attribution
        fc = rec.get("forecast") or {}
        session_date = fc.get("session_date", "")
        t1 = (fc.get("horizons") or {}).get("t1") or {}
        prob_up = t1.get("prob_up")
        exp_bps = t1.get("expected_return_bps")
        if (any(not isinstance(v, (int, float)) or isinstance(v, bool)
                or not math.isfinite(v) for v in (prob_up, exp_bps))
                or not 0 <= prob_up <= 1 or abs(exp_bps) > 1000):
            attribution.update({"reason": "invalid_t1", "forecast_id": fc.get("forecast_id")})
            return attribution
        open_dates = _mirofish_exchange_open_dates()
        now = _mirofish_et_now()
        if not open_dates or now is None:
            attribution["reason"] = "calendar_unavailable"
            return attribution
        today_str = now.strftime("%Y-%m-%d")
        expected = _mirofish_next_session(session_date, open_dates)
        if session_date not in open_dates or not expected or today_str != expected:
            attribution.update({
                "reason": "stale_forecast",
                "forecast_id": fc.get("forecast_id"),
                "session_date": session_date,
                "expected_session": expected,
                "today": today_str,
            })
            return attribution
        if not (prob_up < 0.50 and exp_bps < 0):
            attribution.update({
                "reason": "no_bear_signal",
                "forecast_id": fc.get("forecast_id"),
                "session_date": session_date,
                "prob_up": prob_up,
                "expected_bps": exp_bps,
            })
            return attribution
        if not math.isfinite(FM_MIROFISH_MAX_REDUCTION):
            attribution["reason"] = "invalid_cap"
            return attribution
        cap = min(max(FM_MIROFISH_MAX_REDUCTION, 0.0), 0.10)
        reduction = math.floor(shares * cap)
        if reduction < 1:
            attribution.update({"reason": "reduction_rounds_to_zero", "shares": shares})
            return attribution
        new_shares = shares - reduction
        entry_price = float(sizing.get("entry_price", 0) or 0)
        try:
            # Keep value consistent; the caller recomputes % of equity with account equity.
            if entry_price:
                sizing["position_value"] = round(new_shares * entry_price, 2)
            elif sizing.get("position_value") and shares:
                per_share = float(sizing["position_value"]) / shares
                sizing["position_value"] = round(per_share * new_shares, 2)
        except Exception:
            pass
        sizing["shares"] = new_shares
        attribution.update({
            "applied": True,
            "reason": "bear_t1",
            "forecast_id": fc.get("forecast_id"),
            "session_date": session_date,
            "prob_up": prob_up,
            "expected_bps": exp_bps,
            "original_shares": shares,
            "final_shares": new_shares,
            "reduction": reduction,
        })
        return attribution
    except Exception as e:
        attribution.update({"reason": f"error: {type(e).__name__}"})
        return attribution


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
            return {"price": float(price), "source": "alpaca_iex_trade",
                    "as_of": getattr(tr, "timestamp", None)}
    except Exception as e:
        log.warning(f"{ticker} IEX latest trade failed ({type(e).__name__}: {e}); trying quote midpoint")
    try:
        q = _get_data_client().get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=ticker, feed="iex")
        ).get(ticker)
        bid = float(getattr(q, "bid_price", 0) or 0)
        ask = float(getattr(q, "ask_price", 0) or 0)
        if bid > 0 and ask > 0 and ask >= bid:
            return {"price": round((bid + ask) / 2, 2), "source": "alpaca_iex_quote_mid",
                    "as_of": getattr(q, "timestamp", None)}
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

# Local statuses that must NOT suppress a same-day exit retry. A rejected,
# expired, errored, or cancelled attempt never touched the position — counting
# it as "sell already placed today" blocks the very retry that would exit.
_SELL_DEDUP_BLOCKED_STATUSES = {"rejected", "expired", "error", "canceled", "cancelled"}


def _sell_attempted_today(col_orders, ticker: str, today_start) -> bool:
    """True when a live or completed sell attempt already covers this ticker today.

    Terminal-failure attempts (rejected/expired/error/cancelled) do not count:
    they moved no shares, so a fresh exit signal must be allowed to retry.
    """
    return col_orders.find_one({
        "ticker": ticker,
        "side": "sell",
        "createdAt": {"$gte": today_start},
        "status": {"$nin": list(_SELL_DEDUP_BLOCKED_STATUSES)},
    }) is not None


def _exit_qty_available(client, ticker: str, qty: float) -> tuple[float, str]:
    """Clamp an exit qty to the broker's currently available shares.

    A live take-profit/stop leg reserves shares (`held_for_orders`), so
    submitting the full qty fails with 403 insufficient-qty in a hot loop.
    Returns (clamped_qty, reason); reason is "" when nothing was clamped.
    Fail-open on lookup errors (the submit may still succeed).
    """
    try:
        pos = client.get_open_position(ticker)
    except Exception:
        return qty, ""
    try:
        avail = float(getattr(pos, "qty_available", qty))
    except (TypeError, ValueError):
        return qty, ""
    if avail < 0:
        avail = 0
    if avail < qty:
        return avail, f"qty_available={avail:g} of {qty:g} (rest held by open legs)"
    return qty, ""


def _alpaca_status(o) -> str:
    return str(o.status).split(".")[-1].lower()


def _core_truth_from_broker(order) -> dict:
    """Extract the complete broker observation used by core reconciliation."""
    from execution.core_sleeve import _broker_observation
    return _broker_observation(order)


def _core_identity_recovery_proven(
        local: dict, intent: dict, broker_order, outcome: str,
        state: dict | None = None) -> bool:
    """Prove client-only completion/replacement before changing broker ID."""
    from execution.core_sleeve import _valid_nonnegative_int

    if outcome not in ("completion", "replacement"):
        return False
    truth = _core_truth_from_broker(broker_order)
    expected = intent or local or {}
    expected_client = expected.get("client_order_id") \
        or local.get("client_order_id")
    expected_side = expected.get("side") or local.get("side")
    expected_qty = expected.get("qty") or local.get("shares")
    expected_limit = expected.get("limit_price") or local.get("limit_price")
    if (
        type(expected_client) is not str
        or not expected_client
        or truth.get("broker_client_order_id") != expected_client
        or truth.get("broker_side") != expected_side
        or type(expected_qty) is not int
        or truth.get("broker_qty") != expected_qty
        or type(expected_limit) not in (int, float)
        or truth.get("broker_limit_price") != expected_limit
    ):
        return False
    if outcome == "replacement":
        # B1 may be replaced only while its own cumulative namespace is still
        # empty.  Counters belonging to a distinct active state epoch do not
        # disqualify this historical replacement.
        for source in (local, intent):
            if max(
                _valid_nonnegative_int(source.get("broker_filled_qty")),
                _valid_nonnegative_int(source.get("filled_qty")),
            ) != 0:
                return False
        old_broker = local.get("alpacaOrderId") \
            or local.get("broker_order_id") \
            or intent.get("broker_order_id")
        state = state or {}
        if state.get("broker_order_id") == old_broker and max(
                _valid_nonnegative_int(state.get("cumulative_filled_qty")),
                _valid_nonnegative_int(state.get("applied_filled_qty")),
        ) != 0:
            return False
    return True


def _core_broker_order(client, doc: dict, intent: dict | None = None):
    """Refresh a core order by broker identity, then by client identity.

    Missing/null legacy ``client_order_id`` values do not prevent recovery
    when the broker order ID is present.  A definitive 404 is a terminal
    observation, not a reason to leave core state pending; transport errors
    remain uncertain and are retried on the next sync.
    """
    from execution.core_sleeve import _is_broker_not_found

    intent = intent or {}
    broker_id = doc.get("alpacaOrderId") or doc.get("broker_order_id") \
        or intent.get("broker_order_id")
    client_id = doc.get("client_order_id") or intent.get("client_order_id")
    get_by_id = getattr(client, "get_order_by_id", None)
    attempted_lookup = False
    broker_id_not_found = False
    if broker_id and callable(get_by_id):
        attempted_lookup = True
        try:
            found = get_by_id(str(broker_id))
            if found is not None:
                return found, False, "found"
        except Exception as exc:
            if not _is_broker_not_found(exc) and getattr(
                    exc, "status_code", None) != 404:
                return None, True, "uncertain"
            # The ID is definitively gone.  A client-ID lookup can still
            # recover a broker replacement/order when the local ID was stale.
            broker_id_not_found = True
    get_by_client = getattr(client, "get_order_by_client_id", None)
    if client_id and callable(get_by_client):
        attempted_lookup = True
        try:
            found = get_by_client(str(client_id))
            if found is not None:
                return found, False, (
                    "replacement" if broker_id_not_found else "completion"
                )
        except Exception as exc:
            if not _is_broker_not_found(exc) and getattr(
                    exc, "status_code", None) != 404:
                return None, True, "uncertain"
    if not attempted_lookup:
        # An accepted intent with no callable identity endpoint cannot be
        # truthfully finalized from its persisted snapshot. Treat the missing
        # adapter as uncertain rather than manufacturing a 404/degraded
        # broker outcome.
        return None, True, "unsupported"
    return None, False, "not_found"


def _core_intent_to_submit(intent: dict, broker_order=None) -> dict:
    """Build a local-order persistence shape from an intent and fresh truth."""
    from execution.core_sleeve import _broker_observation

    truth = _broker_observation(broker_order) \
        if broker_order is not None else {}
    if not truth:
        truth = {
            "broker_order_id": intent.get("broker_order_id"),
            "broker_status": intent.get("broker_status"),
            "broker_qty": intent.get("broker_qty"),
            "broker_side": intent.get("broker_side") or intent.get("side"),
            "broker_limit_price": intent.get("broker_limit_price")
            or intent.get("limit_price"),
            "broker_filled_avg_price": intent.get("broker_filled_avg_price"),
            "broker_filled_qty": intent.get("broker_filled_qty") or 0,
            "broker_filled_at": intent.get("broker_filled_at"),
            "broker_created_at": intent.get("broker_created_at")
            or intent.get("createdAt"),
            "broker_updated_at": intent.get("broker_updated_at"),
        }
    return {
        "status": "recovered",
        "broker_outcome": "recovered",
        "client_order_id": intent.get("client_order_id"),
        "side": intent.get("side"),
        "qty": intent.get("qty"),
        "limit_price": intent.get("limit_price"),
        **truth,
    }


def _core_recovery_intents(intents_col) -> list[dict]:
    """Return broker-capable core intents that may lack local orders.

    ``pending_submit`` explicitly means the broker has not been proven to
    have accepted the order.  Sync must leave that intent for the normal
    idempotent submit path rather than converting a definitive empty lookup
    into a terminal 404.
    """
    try:
        docs = list(intents_col.find({
            "sleeve": "core",
            "ticker": "SPY",
            "status": {"$in": [
                "submitting", "accepted",
            ]},
        }))
    except Exception:
        return []
    return [doc for doc in docs if isinstance(doc, dict)]


def _materialize_core_order_from_intent(intent: dict, broker_order,
                                        orders_col, now: datetime) -> dict | None:
    """Create the missing local order only after the identity index is proven."""
    from execution.core_sleeve import et_session_date, persist_core_order_doc

    session = intent.get("et_session")
    try:
        datetime.strptime(session, "%Y-%m-%d")
    except (TypeError, ValueError):
        session = None
    if session is None and isinstance(intent.get("createdAt"), datetime):
        session = et_session_date(intent["createdAt"])
    coid = intent.get("client_order_id")
    if not isinstance(coid, str) or not coid:
        # Legacy intents written before client-order IDs were introduced still
        # carry the canonical ET session and broker identity.  Derive the same
        # stable session identity used by fresh core submissions so an
        # accepted order is queryable rather than stranded forever.
        if session is not None:
            coid = f"fm2core-SPY-{session.replace('-', '')}"
    side = intent.get("side")
    qty = intent.get("qty")
    limit = intent.get("limit_price")
    if type(coid) is not str or not coid or side not in ("buy", "sell") \
            or type(qty) is not int or qty <= 0 or not isinstance(
                limit, (int, float)
            ):
        return None
    intent = {**intent, "client_order_id": coid}
    submit = _core_intent_to_submit(intent, broker_order)
    ok = persist_core_order_doc(
        orders_col, coid, submit, "SPY", side, float(limit), qty,
        None, "unavailable", 1.0, int(intent.get("target_shares") or 0),
        "sync_recovery", now, et_session=session or intent.get("et_session"),
    )
    if not ok:
        return None
    return orders_col.find_one({"client_order_id": coid})


def _core_legacy_identity_hint(doc: dict, intent: dict,
                               broker_order=None) -> dict:
    """Add broker-created identity facts to a legacy-row repair hint."""
    from execution.core_sleeve import et_session_date

    hint = dict(intent or {})
    if not hint.get("client_order_id") and broker_order is not None:
        broker_coid = getattr(broker_order, "client_order_id", None)
        if isinstance(broker_order, dict):
            broker_coid = broker_order.get("client_order_id")
        if isinstance(broker_coid, str) and broker_coid:
            hint["client_order_id"] = broker_coid
    if not hint.get("et_session") and broker_order is not None:
        created_at = getattr(broker_order, "created_at", None)
        if isinstance(broker_order, dict):
            created_at = broker_order.get("created_at")
        if isinstance(created_at, datetime):
            hint["et_session"] = et_session_date(created_at)
    return hint


def _repair_legacy_core_identity(doc: dict, intent: dict, orders_col,
                                  now: datetime) -> dict | None:
    """Attach the canonical client identity to a legacy local order row."""
    intent_coid = intent.get("client_order_id")
    existing_coid = doc.get("client_order_id")
    if isinstance(intent_coid, str) and intent_coid:
        coid = intent_coid
    elif isinstance(existing_coid, str) and existing_coid:
        # A populated local identity is already the order's reconciliation
        # key. Only missing/null legacy IDs are derived from the ET session;
        # an intent with an authoritative identity can still repair a
        # populated-but-wrong local value above.
        coid = existing_coid
    else:
        coid = None
    session = intent.get("et_session") or doc.get("et_session")
    created_value = doc.get("createdAt") or doc.get("broker_created_at")
    if not isinstance(session, str) and isinstance(created_value, datetime):
        created_at = created_value
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        session = created_at.astimezone(
            __import__("zoneinfo").ZoneInfo("America/New_York")
        ).strftime("%Y-%m-%d")
    try:
        datetime.strptime(session, "%Y-%m-%d")
    except (TypeError, ValueError):
        session = None
    if coid is None and session is not None:
        coid = f"fm2core-SPY-{session.replace('-', '')}"
    else:
        coid = coid or intent_coid or existing_coid
    if not isinstance(coid, str) or not coid:
        return doc
    if doc.get("client_order_id") == coid:
        return doc
    from execution.core_sleeve import _ensure_orders_coid_index
    if not _ensure_orders_coid_index(orders_col):
        return None
    if "_id" in doc:
        query = {"_id": doc["_id"]}
    elif doc.get("alpacaOrderId"):
        query = {"alpacaOrderId": doc.get("alpacaOrderId")}
    else:
        query = {"broker_order_id": doc.get("broker_order_id")}
    identity_update = {
        "client_order_id": coid,
        "sleeve": "core",
        "ticker": "SPY",
        "updatedAt": _max_utc_timestamp(doc.get("updatedAt"), now) or now,
    }
    if session is not None:
        identity_update["et_session"] = session
    orders_col.update_one(query, {"$set": identity_update})
    return orders_col.find_one({"client_order_id": coid}) or doc


def _reconcile_core_observation(doc: dict, broker_order, *, broker_status: str,
                                cumulative: int, now: datetime,
                                state_col, orders_col, positions_col,
                                broker_truth: dict | None = None,
                                persist_order: bool = True,
                                recovery_intent: dict | None = None,
                                identity_recovery_proven: bool = False) -> dict:
    """Send every core broker transition, including 404, to one reconciler."""
    from execution.core_sleeve import reconcile_core_fill

    return reconcile_core_fill(
        client_order_id=doc.get("client_order_id"),
        broker_order_id=(broker_truth or {}).get("broker_order_id")
        or doc.get("alpacaOrderId")
        or doc.get("broker_order_id"),
        cumulative_filled_qty=cumulative,
        broker_status=broker_status,
        filled_at=(broker_truth or {}).get("broker_filled_at"),
        now=now,
        state_col=state_col,
        orders_col=orders_col,
        positions_col=positions_col,
        broker_truth=broker_truth,
        persist_order=persist_order,
        recovery_intent=recovery_intent,
        identity_recovery_proven=identity_recovery_proven,
    )


def _core_local_order_query(doc: dict) -> dict:
    """Build a stable query for both Mongo rows and legacy no-id fixtures."""
    if doc.get("_id") is not None:
        return {"_id": doc["_id"]}
    if doc.get("client_order_id"):
        return {"client_order_id": doc["client_order_id"]}
    if doc.get("alpacaOrderId"):
        return {"alpacaOrderId": doc["alpacaOrderId"]}
    return {"broker_order_id": doc.get("broker_order_id")}


def _core_recovery_is_historical(local: dict, state: dict,
                                 intent: dict | None = None) -> bool:
    """Keep an already-finalized old intent out of a newer fill epoch."""
    if not isinstance(local, dict) or not isinstance(state, dict):
        return False
    from execution.core_sleeve import _broker_terminal_statuses

    # A canceled/partial local compatibility status is still historical when
    # Alpaca or a durable terminal field says the old order ended.  Looking
    # only at ``status`` lets a partial-then-cancelled order replay into a
    # newer pending epoch.
    if not _broker_terminal_statuses(local, intent):
        return False
    local_coid = local.get("client_order_id")
    state_coid = state.get("client_order_id")
    if state_coid and local_coid and state_coid != local_coid:
        return True
    return (
        local_coid is not None
        and local_coid == state_coid
        and bool(_broker_terminal_statuses(state))
    )


def _persist_historical_terminal_conflict(orders_col, local: dict,
                                          truth: dict, now: datetime) -> None:
    """Record conflicting old-epoch truth without touching the active epoch."""
    raw_status = str(truth.get("broker_status") or "").lower() or None
    update = {
        "status": "degraded",
        "degraded_reason": "conflicting_terminal_status",
        "reported_broker_status": raw_status,
        "updatedAt": _max_utc_timestamp(local.get("updatedAt"), now) or now,
    }
    for key in (
        "broker_order_id", "broker_qty", "broker_side",
        "broker_limit_price", "broker_filled_avg_price",
        "broker_filled_qty", "broker_filled_at", "broker_created_at",
        "broker_updated_at", "broker_client_order_id",
    ):
        if truth.get(key) is not None:
            update[key] = truth[key]
    orders_col.update_one(
        _core_local_order_query(local),
        {"$set": update},
    )


def _max_utc_timestamp(*values):
    """Return the latest BSON/Python datetime without naive-aware errors."""
    normalized = []
    for value in values:
        if not isinstance(value, datetime):
            continue
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        normalized.append(value)
    return max(normalized) if normalized else None


def _persist_core_intent_truth(intents_col, intent: dict,
                               truth: dict | None) -> None:
    """Keep the durable recovery index aligned with the latest broker truth.

    Intent status remains in its existing recovery state so a subsequent
    session can still retry an uncertain order. Terminality is owned by the
    local order/core_state reconciler; this additive truth update prevents a
    stale intent snapshot from becoming an alternate source of broker facts.
    """
    if not isinstance(intent, dict) or not isinstance(truth, dict):
        return
    if "_id" not in intent and not (
            isinstance(intent.get("client_order_id"), str)
            and intent.get("client_order_id")
    ):
        return
    query = {"_id": intent["_id"]} if "_id" in intent else {
        "client_order_id": intent.get("client_order_id"),
    }
    from execution.core_sleeve import _merge_broker_truth
    try:
        existing = intents_col.find_one(query) or intent
    except Exception:
        log.warning("[SYNC] core intent truth read unavailable")
        return
    merged = _merge_broker_truth(existing, truth)
    observed_client = truth.get("broker_client_order_id")
    observed_broker = truth.get("broker_order_id")
    expected_client = intent.get("client_order_id")
    if (isinstance(observed_client, str) and observed_client
            and observed_client == expected_client
            and isinstance(observed_broker, str) and observed_broker):
        # A broker lookup by the immutable client identity is authoritative
        # evidence that a previously persisted broker ID was replaced.
        merged["broker_order_id"] = observed_broker
    update_fields = {
        key: merged[key] for key in (
            "broker_order_id", "broker_status", "broker_qty",
            "broker_side", "broker_limit_price",
            "broker_filled_avg_price", "broker_filled_qty",
            "broker_filled_at", "broker_created_at",
        ) if key in merged and merged[key] is not None
    }
    if merged.get("broker_updated_at") is not None:
        update_fields["broker_updated_at"] = merged["broker_updated_at"]
    if merged.get("broker_client_order_id") is not None:
        update_fields["broker_client_order_id"] = merged[
            "broker_client_order_id"]
    if not update_fields:
        return
    try:
        intents_col.update_one(query, {"$set": update_fields})
    except Exception:
        # Core order/state truth is already persisted by the reconciler.
        # An intent-index refresh failure is retried from the same intent on
        # the next sync and must not turn a successful fill into a sync error.
        log.warning("[SYNC] core intent truth refresh unavailable")


def sync_orders() -> dict:
    """Reconcile Mongo order docs with Alpaca; re-price stale limit entries.

    Returns {"reconciled": n, "filled": n, "rejected": n, "cancelled": n,
             "repriced": n, "skipped": n, "errors": n, "broker_only_open": n}
    """
    from db.mongo import get_collection

    col_orders = get_collection("orders")
    stats = {"reconciled": 0, "filled": 0, "rejected": 0, "cancelled": 0, "repriced": 0, "skipped": 0, "errors": 0, "broker_only_open": 0}
    client = get_trading_client()
    now = datetime.now(timezone.utc)

    # Keep degraded/full rows with a missing authoritative fill timestamp
    # reachable.  The next ordinary sync can repair that metadata without
    # reapplying the already durable cumulative quantity.
    pending = list(col_orders.find({"status": {
        "$in": [
            "pending", "submitted", "partial", "partially_filled",
            "accepted", "new",
            # "syncing" is a local claim state, not a broker state: a prior
            # crashed sync may have stranded a row here. Reap it so the row
            # re-enters reconciliation instead of going invisible.
            "syncing",
        ],
    }}))
    for repair_query in (
        {
            "sleeve": "core",
            "status": "degraded",
            "broker_filled_qty": {"$gt": 0},
            "broker_filled_at": None,
        },
        {
            "sleeve": "core",
            "status": "filled",
            "broker_filled_qty": {"$gt": 0},
            "broker_filled_at": None,
        },
    ):
        pending.extend(col_orders.find(repair_query))
    # Lightweight legacy fixtures may return the same document for each
    # scalar/operator query.  Mongo's normal query planner returns each row
    # once, so preserve that behavior at this compatibility boundary.
    unique_pending = []
    seen_pending = set()
    for doc in pending:
        identity = doc.get("_id") or doc.get("client_order_id") \
            or doc.get("alpacaOrderId") or id(doc)
        if identity in seen_pending:
            continue
        seen_pending.add(identity)
        unique_pending.append(doc)
    pending = unique_pending
    # Recovery runs before the normal local-order loop.  An accepted broker
    # order can exist even when the local order upsert failed; the durable
    # intent is the recovery index, while the broker identity refresh is the
    # source of truth for its current status/fill.
    handled_core_ids = set()
    try:
        intents_col = get_collection("core_order_intents")
        positions_col = get_collection("positions")
        state_col = get_collection("core_state")
        for intent in _core_recovery_intents(intents_col):
            coid = intent.get("client_order_id")
            broker_id = intent.get("broker_order_id")
            from execution.core_sleeve import _validate_persisted_intent
            # Recovery must never turn a legacy sparse accepted intent into
            # an actionable local order.  Validate the immutable decision
            # basis before broker lookup or any local/state persistence;
            # historical sessions are allowed only when their snapshot is
            # otherwise complete.
            intent_reason = _validate_persisted_intent(
                intent,
                coid if isinstance(coid, str) and coid
                else intent.get("client_order_id"),
                now,
                require_decision_snapshot=True,
                allow_historical=True,
            )
            if intent_reason is not None:
                stats["errors"] += 1
                log.warning(
                    "[SYNC] core intent recovery blocked: %s",
                    intent_reason,
                )
                continue
            local = None
            if coid:
                local = col_orders.find_one({"client_order_id": coid})
            if local is None and broker_id:
                local = col_orders.find_one({"alpacaOrderId": broker_id})
                if local is None:
                    local = col_orders.find_one({
                        "broker_order_id": broker_id})
            if local is None:
                # A pre-client-ID local row may still be the canonical
                # sleeve/SPY/session order while the accepted intent only
                # carries the broker client identity.  Discover that row
                # before materializing a second local document.
                session = intent.get("et_session")
                if isinstance(session, str) and session:
                    local = col_orders.find_one({
                        "sleeve": "core",
                        "ticker": "SPY",
                        "et_session": session,
                    })
                if local is None:
                    try:
                        from execution.core_sleeve import et_session_date
                        for candidate in col_orders.find({
                                "sleeve": "core", "ticker": "SPY"}):
                            candidate_session = candidate.get("et_session")
                            created_at = candidate.get("createdAt")
                            if (candidate_session == session
                                    or (
                                        not candidate_session
                                        and isinstance(created_at, datetime)
                                        and et_session_date(created_at)
                                        == session
                                    )):
                                local = candidate
                                break
                    except Exception:
                        pass
            pre_repair_ids = {
                local.get(key)
                for key in (
                    "_id", "client_order_id", "alpacaOrderId",
                    "broker_order_id",
                )
                if local is not None and local.get(key) is not None
            }
            refreshed, uncertain, outcome = _core_broker_order(
                client, local or intent, intent)
            if uncertain:
                stats["errors"] += 1
                continue
            recovery_hint = _core_legacy_identity_hint(
                local or {}, intent, refreshed)
            if local is None:
                local = _materialize_core_order_from_intent(
                    recovery_hint, refreshed, col_orders, now)
                if local is None:
                    # The broker order is still recoverable even when the
                    # local order identity index/persistence boundary is
                    # unavailable.  Reconcile against the durable intent
                    # itself rather than leaving an accepted broker order
                    # pending forever.
                    refreshed_truth = _core_truth_from_broker(refreshed) \
                        if refreshed is not None else {}
                    local = {
                        "client_order_id": recovery_hint.get(
                            "client_order_id"),
                        "sleeve": "core",
                        "ticker": "SPY",
                        "side": recovery_hint.get("side"),
                        "shares": recovery_hint.get("qty"),
                        "status": recovery_hint.get("status", "accepted"),
                        "filled_qty": recovery_hint.get("filled_qty", 0),
                        "broker_filled_qty": recovery_hint.get(
                            "broker_filled_qty", 0),
                        "alpacaOrderId": (
                            refreshed_truth.get("broker_order_id")
                            or recovery_hint.get("broker_order_id")
                        ),
                        "broker_order_id": (
                            refreshed_truth.get("broker_order_id")
                            or recovery_hint.get("broker_order_id")
                        ),
                    }
                    recovery_without_local = True
                else:
                    recovery_without_local = False
            else:
                legacy_local = local
                local = _repair_legacy_core_identity(
                    local, recovery_hint, col_orders, now)
                recovery_without_local = False
                if local is None:
                    # Identity repair is optional for an already materialized
                    # legacy row.  Keep using that row when the unique-index
                    # repair cannot be proven; the old branch referenced the
                    # later loop variable ``doc`` here and crashed before
                    # accepted-intent recovery could reconcile the fill.
                    if (doc_broker_id := (
                            legacy_local.get("alpacaOrderId")
                            or legacy_local.get("broker_order_id"))):
                        local = dict(recovery_hint or {})
                        local.update({
                            "client_order_id": legacy_local.get(
                                "client_order_id"),
                            "sleeve": "core",
                            "ticker": "SPY",
                            "side": legacy_local.get("side"),
                            "shares": legacy_local.get(
                                "shares", legacy_local.get("qty")),
                            "status": legacy_local.get(
                                "status", "submitted"),
                            "filled_qty": legacy_local.get("filled_qty", 0),
                            "broker_filled_qty": legacy_local.get(
                                "broker_filled_qty", 0),
                            "alpacaOrderId": doc_broker_id,
                            "broker_order_id": doc_broker_id,
                        })
                        recovery_without_local = False
                    else:
                        stats["errors"] += 1
                        continue
            if local is None:
                stats["errors"] += 1
                continue
            identity = local.get("_id") or local.get("client_order_id") \
                or local.get("alpacaOrderId") or local.get("broker_order_id")
            handled_core_ids.update(pre_repair_ids)
            if identity is not None:
                handled_core_ids.add(identity)
            state_snapshot = state_col.find_one({"_id": "core"}) or {}
            refreshed_truth = _core_truth_from_broker(refreshed) \
                if refreshed is not None else {}
            identity_changed = bool(
                refreshed_truth.get("broker_order_id")
                and (local.get("alpacaOrderId")
                     or local.get("broker_order_id"))
                and refreshed_truth["broker_order_id"]
                != (local.get("alpacaOrderId")
                    or local.get("broker_order_id"))
            )
            identity_recovery_proven = (
                _core_identity_recovery_proven(
                    local, intent, refreshed, outcome, state_snapshot,
                )
                if refreshed is not None else False
            )
            if (_core_recovery_is_historical(local, state_snapshot, intent)
                    and not identity_changed):
                # The broker refresh above is still mandatory for an
                # accepted intent, but its old cumulative report must never
                # be replayed against a newer core-state order epoch.
                from execution.core_sleeve import (
                    _broker_terminal_statuses, _terminal_status_conflict,
                )
                historical_truth = (
                    _core_truth_from_broker(refreshed)
                    if refreshed is not None
                    else {
                        "broker_order_id": broker_id,
                        "broker_status": "not_found",
                        "broker_filled_qty": max(
                            _valid_nonnegative_int(
                                local.get("broker_filled_qty")),
                            _valid_nonnegative_int(
                                intent.get("broker_filled_qty")),
                        ),
                    }
                )
                if _terminal_status_conflict(
                        _broker_terminal_statuses(
                            local, intent, historical_truth,
                        )):
                    _persist_historical_terminal_conflict(
                        col_orders, local, historical_truth, now,
                    )
                    _persist_core_intent_truth(
                        intents_col, intent, historical_truth,
                    )
                    stats["errors"] += 1
                    continue
                if refreshed is None:
                    _persist_core_intent_truth(
                        intents_col, intent,
                        {
                            "broker_order_id": broker_id,
                            "broker_status": "not_found",
                            "broker_filled_qty": max(
                                _valid_nonnegative_int(
                                    local.get("broker_filled_qty")),
                                _valid_nonnegative_int(
                                    intent.get("broker_filled_qty")),
                            ),
                            "broker_updated_at": now,
                        },
                    )
                else:
                    _persist_core_intent_truth(
                        intents_col, intent,
                        refreshed_truth,
                    )
                stats["reconciled"] += 1
                continue
            if refreshed is None:
                # A definitive 404 is terminal truth.  Preserve the highest
                # cumulative quantity already known locally/at the intent.
                from execution.core_sleeve import _valid_nonnegative_int
                prior_state = state_col.find_one({"_id": "core"}) or {}
                prior_cum = max(
                    _valid_nonnegative_int(local.get("broker_filled_qty")),
                    _valid_nonnegative_int(intent.get("broker_filled_qty")),
                    _valid_nonnegative_int(
                        prior_state.get("cumulative_filled_qty")),
                )
                r = _reconcile_core_observation(
                    local, None, broker_status="not_found",
                    cumulative=prior_cum, now=now,
                    state_col=state_col, orders_col=col_orders,
                    positions_col=positions_col,
                    broker_truth={
                        "broker_order_id": broker_id,
                        "broker_status": "not_found",
                        "broker_filled_qty": prior_cum,
                    },
                    persist_order=not recovery_without_local,
                    recovery_intent=recovery_hint,
                    identity_recovery_proven=identity_recovery_proven,
                )
                _persist_core_intent_truth(
                    intents_col, intent,
                    {
                        "broker_order_id": broker_id,
                        "broker_status": "not_found",
                        "broker_filled_qty": prior_cum,
                        "broker_updated_at": now,
                    },
                )
                if r.get("ok"):
                    stats["reconciled"] += 1
                else:
                    stats["errors"] += 1
            else:
                truth = _core_truth_from_broker(refreshed)
                r = _reconcile_core_observation(
                    local, refreshed,
                    broker_status=_alpaca_status(refreshed),
                    cumulative=truth.get("broker_filled_qty"),
                    now=now, state_col=state_col, orders_col=col_orders,
                    positions_col=positions_col, broker_truth=truth,
                    persist_order=not recovery_without_local,
                    recovery_intent=recovery_hint,
                    identity_recovery_proven=identity_recovery_proven,
                )
                _persist_core_intent_truth(intents_col, intent, truth)
                if r.get("ok"):
                    stats["reconciled"] += 1
                    final = col_orders.find_one(
                        _core_local_order_query(local))
                    final_status = str(
                        (final or {}).get("status") or "").lower()
                    if final_status == "filled":
                        stats["filled"] += 1
                    elif final_status in ("degraded", "cancelled", "canceled"):
                        stats["cancelled"] += 1
                    elif final_status in ("rejected", "expired"):
                        stats["rejected"] += 1
                else:
                    stats["errors"] += 1
    except Exception as exc:
        log.warning("[SYNC] core intent recovery unavailable (%s)",
                    type(exc).__name__)

    for doc in pending:
        identity = doc.get("_id") or doc.get("client_order_id") \
            or doc.get("alpacaOrderId") or doc.get("broker_order_id")
        if identity in handled_core_ids and str(doc.get("sleeve") or "") == "core":
            continue
        ticker = doc.get("ticker", "?")
        al_id = doc.get("alpacaOrderId")
        is_core = str(doc.get("sleeve") or "") == "core"
        if not al_id and not (
                is_core and (
                    doc.get("client_order_id")
                    or doc.get("broker_order_id")
                )):
            stats["skipped"] += 1
            continue
        try:
            if is_core:
                o, uncertain, outcome = _core_broker_order(client, doc)
                if uncertain:
                    stats["errors"] += 1
                    continue
                repair_hint = _core_legacy_identity_hint(doc, {}, o)
                repaired = _repair_legacy_core_identity(
                    doc, repair_hint, col_orders, now)
                recovery_without_local = False
                if repaired is None:
                    # A legacy row with a broker identity can still be
                    # reconciled when the local client-ID index is
                    # unavailable.  Do not strand its broker lifecycle; skip
                    # only the optional identity repair write.
                    if doc.get("alpacaOrderId") or doc.get("broker_order_id"):
                        recovery_without_local = False
                    else:
                        stats["errors"] += 1
                        continue
                else:
                    doc = repaired
                identity_recovery_proven = (
                    _core_identity_recovery_proven(
                        doc, {}, o, outcome,
                        get_collection("core_state").find_one(
                            {"_id": "core"}) or {},
                    )
                    if o is not None else False
                )
                if o is None:
                    # 404/definitive-not-found is sent through core
                    # reconciliation, never left as a pending local row.
                    from execution.core_sleeve import _valid_nonnegative_int
                    prior_state = get_collection("core_state").find_one(
                        {"_id": "core"}) or {}
                    prior_cum = max(
                        _valid_nonnegative_int(
                            doc.get("broker_filled_qty")),
                        _valid_nonnegative_int(doc.get("filled_qty")),
                        _valid_nonnegative_int(
                            prior_state.get("cumulative_filled_qty")),
                    )
                    r = _reconcile_core_observation(
                        doc, None, broker_status="not_found",
                        cumulative=prior_cum, now=now,
                        state_col=get_collection("core_state"),
                        orders_col=col_orders,
                        positions_col=get_collection("positions"),
                        broker_truth={
                            "broker_order_id": (
                                al_id or doc.get("alpacaOrderId")
                                or doc.get("broker_order_id")
                            ),
                            "broker_status": "not_found",
                            "broker_filled_qty": prior_cum,
                        },
                        persist_order=not recovery_without_local,
                        recovery_intent=repair_hint,
                    )
                    stats["reconciled"] += 1
                    if r.get("ok"):
                        stats["cancelled"] += 1
                    else:
                        stats["errors"] += 1
                    continue
            else:
                try:
                    uuid.UUID(str(al_id))
                except (ValueError, AttributeError):
                    # ponytail: malformed broker IDs (e.g. mock strings leaked
                    # into prod) can never resolve — quarantine like a 404
                    # instead of warning + errors++ every cycle forever.
                    log.warning(f"[SYNC] {ticker} order has malformed broker id {al_id!r} — marking cancelled")
                    col_orders.update_one(
                        {"_id": doc["_id"]}, {"$set": {"status": "cancelled", "cancel_reason": "bad_broker_id_format", "updatedAt": now}})
                    stats["cancelled"] += 1
                    stats["reconciled"] += 1
                    continue
                o = client.get_order_by_id(al_id)
        except Exception as e:
            # Only a genuine 404 means the order never existed / is gone from
            # Alpaca. Transient auth/network errors must NOT mark docs
            # cancelled — retry next cycle instead.
            code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
            if code == 404 and str(doc.get("sleeve") or "") != "core":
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

        # Core sleeve (VAL-CORE-005/006): the daily order-sync/import path is a
        # production reconciliation trigger. Broker filled_qty is cumulative —
        # route it through the per-order cumulative-fill delta reconciler so
        # confirmed holdings/heat/last_rebalance update exactly once. Core
        # orders sit at "partial" between reports (hence the broadened query).
        if str(doc.get("sleeve") or "") == "core":
            try:
                from db.mongo import get_collection
                from execution.core_sleeve import reconcile_core_fill
                core_truth = _core_truth_from_broker(o)
                r = reconcile_core_fill(
                    client_order_id=doc.get("client_order_id"),
                    broker_order_id=(
                        al_id or doc.get("alpacaOrderId")
                        or doc.get("broker_order_id")
                    ),
                    cumulative_filled_qty=core_truth.get(
                        "broker_filled_qty"),
                    broker_status=st,
                    filled_at=getattr(o, "filled_at", None),
                    now=now,
                    state_col=get_collection("core_state"),
                    orders_col=col_orders,
                    positions_col=get_collection("positions"),
                    broker_truth=core_truth,
                    persist_order=not recovery_without_local,
                    recovery_intent=repair_hint,
                    identity_recovery_proven=identity_recovery_proven,
                )
                if r.get("ok"):
                    st_doc = str(
                        (col_orders.find_one(
                            _core_local_order_query(doc)) or {}
                         ).get("status") or "")
                    if st_doc == "filled":
                        stats["filled"] += 1
                    elif st_doc in ("rejected", "expired"):
                        stats["rejected"] += 1
                    elif st_doc in ("cancelled", "canceled", "degraded"):
                        stats["cancelled"] += 1
                else:
                    stats["errors"] += 1
                    log.warning(f"[SYNC] {ticker} core fill reconcile degraded: {r.get('reason')}")
            except Exception as e:
                stats["errors"] += 1
                log.warning(f"[SYNC] {ticker} core fill reconcile failed ({type(e).__name__}: {e}) — retry next cycle")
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
            # Honest close reflection: record the learning signal only now
            # that the exit fill is confirmed (never at submit time).
            if (str(doc.get("side") or "").lower() == "sell"
                    and str(doc.get("decision") or "").upper() in (
                        "SELL", "STRONG_SELL", "TRAILING_STOP", "AUTO_EXIT_STOP_LOSS")
                    and not doc.get("reflection_recorded")):
                try:
                    entry = float(doc.get("entry_price") or avg or 0)
                    rpnl = ((avg - entry) / entry * 100) if entry > 0 else 0.0
                    _record_reflection_on_close(
                        ticker=ticker, entry_price=entry, exit_price=avg,
                        shares=filled, realized_pnl_pct=round(rpnl, 2),
                        holding_days=0,
                        exit_reason=str(doc.get("decision") or "signal_sell").lower(),
                    )
                    col_orders.update_one(
                        {"_id": doc["_id"]}, {"$set": {"reflection_recorded": True}})
                except Exception as e:
                    log.warning(f"[SYNC] {ticker} fill reflection failed (non-fatal): {e}")
            continue

        if st in _ALPACA_TERMINAL:
            # Preserve partial-fill evidence: a canceled/expired/rejected
            # order may still have filled part of its qty first. Dropping
            # filled_shares here understates exposure and corrupts history.
            update: dict = {"status": st, "alpaca_status": str(o.status), "updatedAt": now}
            try:
                bfill = float(o.filled_qty or 0)
            except (TypeError, ValueError):
                bfill = 0
            if bfill > 0:
                update["filled_shares"] = bfill
                try:
                    update["filled_avg_price"] = float(o.filled_avg_price or 0)
                except (TypeError, ValueError):
                    pass
            col_orders.update_one({"_id": doc["_id"]}, {"$set": update})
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

        # PyMongo decodes BSON datetimes as *naive* UTC; `now` is aware.
        # Subtracting the two raises TypeError and aborts the whole sync.
        created = doc.get("createdAt")
        if created is not None and not isinstance(created, datetime):
            log.warning(f"[SYNC] {ticker} order has non-datetime createdAt — skipping age check")
            created = None
        if isinstance(created, datetime) and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_hours = (now - created).total_seconds() / 3600 if created else 0
        if age_hours < ORDER_SYNC_MAX_AGE_HOURS:
            continue

        reprice_count = int(doc.get("reprice_count", 0) or 0)
        if reprice_count >= ORDER_SYNC_MAX_REPRICES:
            # Out of re-price budget: verify the broker state BEFORE writing
            # a terminal local status. The order may have filled, or the
            # cancel may land as pending_cancel — neither is a confirmed
            # local cancellation.
            try:
                verify = client.get_order_by_id(al_id)
                vst = _alpaca_status(verify)
            except Exception as e:
                stats["errors"] += 1
                log.warning(f"[SYNC] {ticker} re-price budget exhausted but broker state unreadable ({type(e).__name__}) — leaving submitted, retry next cycle")
                continue
            if vst == "filled":
                try:
                    favg = float(verify.filled_avg_price or 0)
                except (TypeError, ValueError):
                    favg = 0
                try:
                    fqty = float(verify.filled_qty or 0)
                except (TypeError, ValueError):
                    fqty = 0
                col_orders.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "filled", "alpaca_status": str(verify.status),
                              "filled_avg_price": favg, "filled_shares": fqty, "updatedAt": now}})
                stats["filled"] += 1
                log.info(f"[SYNC] {ticker} filled {fqty}x @{favg:.2f} at budget exhaustion — reconciled instead of cancelled")
                continue
            if vst in ("canceled", "expired", "rejected"):
                col_orders.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "cancelled", "cancel_reason": "reprice_exhausted_broker_confirmed",
                              "alpaca_status": str(verify.status), "updatedAt": now}})
                stats["cancelled"] += 1
                log.warning(f"[SYNC] {ticker} re-price budget exhausted, broker already {vst} — recorded")
                continue
            # Still open on the broker: attempt cancel, but only record the
            # terminal state once the broker confirms it.
            try:
                client.cancel_order_by_id(al_id)
                verify2 = client.get_order_by_id(al_id)
                vst2 = _alpaca_status(verify2)
            except Exception as e:
                stats["errors"] += 1
                log.error(f"[SYNC] {ticker} cancel at budget exhaustion failed: {e}")
                continue
            if vst2 in ("canceled", "expired", "rejected"):
                col_orders.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "cancelled", "cancel_reason": "reprice_exhausted",
                              "alpaca_status": str(verify2.status), "updatedAt": now}})
                stats["cancelled"] += 1
                log.warning(f"[SYNC] {ticker} re-price budget exhausted ({reprice_count}) — cancelled (broker {vst2}), awaiting re-decision")
            else:
                stats["errors"] += 1
                log.warning(f"[SYNC] {ticker} cancel at budget exhaustion not yet terminal (broker {vst2}) — leaving submitted, retry next cycle")
            continue

        # Atomically claim this order for re-pricing (guards concurrent runs).
        # NOTE: PyMongo's result attribute is `modified_count`
        # (`modifiedCount` does not exist and raises AttributeError,
        # stranding the row in "syncing").
        claim = col_orders.update_one(
            {"_id": doc["_id"], "status": "submitted"},
            {"$set": {"status": "syncing", "updatedAt": now}},
        )
        if getattr(claim, "modified_count", getattr(claim, "modifiedCount", 0)) == 0:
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

    # Read-only visibility scan (no writes, no cancels): broker-open orders
    # with no local row are invisible to the loop above (it only walks local
    # pending docs). Report them so broker-only legs (e.g. bracket TP/stop)
    # and stale opens surface in logs instead of failing silently elsewhere.
    try:
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        try:
            _req = GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500, nested=True)
        except TypeError:
            _req = GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
        _bopen = client.get_orders(_req) or []
        _flat: list = []
        def _collect(_rows):
            for _r in _rows or []:
                _flat.append(_r)
                _collect(getattr(_r, "legs", None) or [])
        _collect(_bopen)
        _local_ids = set()
        for _d in col_orders.find({}, {"alpacaOrderId": 1, "broker_order_id": 1}):
            for _k in ("alpacaOrderId", "broker_order_id"):
                if _d.get(_k):
                    _local_ids.add(str(_d[_k]))
        _orphan = []
        for _o in _flat:
            _oid = str(getattr(_o, "id", "") or "")
            if _oid and _oid not in _local_ids:
                _orphan.append(
                    f"{getattr(_o, 'symbol', '?')}/{str(getattr(_o, 'side', '?')).split('.')[-1]}"
                    f"/{str(getattr(_o, 'status', '?')).split('.')[-1]}")
        if _orphan:
            stats["broker_only_open"] = len(_orphan)
            log.warning(f"[RECON] {len(_orphan)} broker-open order(s) with no local row: {sorted(set(_orphan))}")
    except Exception as e:
        log.debug(f"[RECON] broker-open scan unavailable ({type(e).__name__})")

    log.info(
        f"[SYNC] done: {stats['reconciled']} reconciled, {stats['filled']} filled, "
        f"{stats['rejected']} rejected, {stats['cancelled']} cancelled, "
        f"{stats['repriced']} repriced, {stats['skipped']} skipped, {stats['errors']} errors, "
        f"{stats['broker_only_open']} broker-only open"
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

    old_id = doc["alpacaOrderId"]
    client.cancel_order_by_id(old_id)
    # Confirm the cancel landed BEFORE submitting a replacement. A
    # `pending_cancel` state or an unreadable lookup is not confirmation —
    # submitting now risks both the original and the replacement filling
    # (double exposure / overfill in the cancel race window).
    try:
        check = client.get_order_by_id(old_id)
        check_st = _alpaca_status(check)
    except Exception as e:
        log.warning(f"[SYNC] {ticker} cancel verification unreadable ({type(e).__name__}) — keeping original, retry next cycle")
        return False
    if check_st == "filled":
        col_orders.update_one(
            {"_id": doc["_id"]},
            {"$set": {"status": "filled", "alpaca_status": str(check.status),
                      "filled_avg_price": float(check.filled_avg_price or 0),
                      "filled_shares": float(check.filled_qty or 0), "updatedAt": now}})
        log.info(f"[SYNC] {ticker} filled during cancel race — reconciled instead of re-priced")
        return False
    if check_st not in ("canceled", "expired", "rejected"):
        log.warning(f"[SYNC] {ticker} cancel not yet terminal (broker {check_st}) — keeping original, retry next cycle")
        return False
    # Size the replacement from the latest confirmed fills — fills may have
    # landed between the sync snapshot and the verified cancel.
    try:
        filled_then = float(o.filled_qty or 0)
    except (TypeError, ValueError):
        filled_then = 0
    try:
        filled_now = float(check.filled_qty or 0)
    except (TypeError, ValueError):
        filled_now = 0
    try:
        total_qty = float(o.qty or 0)
    except (TypeError, ValueError):
        total_qty = 0
    remaining = max(total_qty - max(filled_then, filled_now), 0)
    if remaining <= 0:
        return False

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
    if signal.get("client_order_id"):
        from research.market_brief import utc, number
        quote_at = utc(live.get("as_of"))
        price = number(live.get("price"))
        age = (datetime.now(timezone.utc) - quote_at).total_seconds() if quote_at else None
        if age is None or not 0 <= age <= 300 or price is None or price <= 0:
            return {"status": "blocked", "reasons": ["fresh_entry_quote_unavailable"],
                    "submission_attempted": False}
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
        return {"status": "blocked", "reasons": reasons, "submission_attempted": False}

    # 2. Validate inputs
    if not entry_price or not atr:
        msg = f"missing entry_price={entry_price!r} or atr={atr!r}"
        log.error(f"[{run_id}] {ticker} order skipped — {msg}")
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": msg}},
        )
        return {"status": "error", "reason": msg, "submission_attempted": False}

    # 3. Position sizing
    account = get_account()
    sizing = calc_position_size(entry_price, atr, account["equity"])
    if "error" in sizing:
        log.warning(f"[{run_id}] {ticker} sizing error: {sizing}")
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": sizing["error"], "sizing_detail": sizing}},
        )
        return {"status": "error", "reason": sizing["error"], "submission_attempted": False}

    # 3b. Hard cap: macro-aware max single position as % of equity
    # (base env x FRED regime x pre-event tighten — see dynamic_position_cap)
    from signals.macro import dynamic_position_cap
    MAX_POSITION_PCT, cap_detail = dynamic_position_cap()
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
            f"[{run_id}] {ticker} position size ({old_pct}%) exceeds {MAX_POSITION_PCT}% cap [{cap_detail}]. "
            f"Scaling down shares from {old_shares} to {max_shares}"
        )

        sizing["shares"] = max_shares
        sizing["position_value"] = round(max_shares * entry_price, 2)
        sizing["position_pct_equity"] = round(sizing["position_value"] / account["equity"] * 100, 2)
        sizing["stop_price"] = round(entry_price - sizing["stop_distance"], 2)
        sizing["target_price"] = round(entry_price + (ATR_TARGET_MULTIPLIER * atr), 2)

    # 3c. MiroFish live pilot: bounded T+1 SPY risk reduction on new BUYs only.
    # At most 10% size reduction, after all existing sizing/caps, never a trade
    # trigger. Fresh-forecast-gated; fail-closed to unchanged sizing.
    mirofish_attr = apply_mirofish_sizing(ticker, sizing, signal)
    sizing["mirofish_score_tilt"] = signal.get("mirofish_tilt")
    if FM_MIROFISH_SIZING_ENABLED:
        sizing["mirofish"] = mirofish_attr
        if mirofish_attr.get("applied"):
            sizing["position_pct_equity"] = round(
                sizing["position_value"] / account["equity"] * 100, 2
            )
            log.info(
                f"[{run_id}] {ticker} MiroFish T+1 bear signal "
                f"(fc={mirofish_attr.get('forecast_id', '?')[:8]} "
                f"session={mirofish_attr.get('session_date')} "
                f"prob_up={mirofish_attr.get('prob_up')} "
                f"exp={mirofish_attr.get('expected_bps')}bps): "
                f"shares {mirofish_attr.get('original_shares')}→{mirofish_attr.get('final_shares')}"
            )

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
    from signals.workflow import session_bounds, entry_identity
    session_date, today_start, today_end = session_bounds(datetime.now(timezone.utc))
    client_order_id = signal.get("client_order_id") or entry_identity(session_date, ticker)
    existing_today = col_orders.find_one({
        "ticker": ticker,
        "side": "buy",
        "createdAt": {"$gte": today_start, "$lt": today_end},
        "status": {"$nin": ["rejected", "error", "blocked"]},
    })
    if existing_today:
        log.warning(
            f"[{run_id}] {ticker} buy order SKIPPED — "
            f"already placed today ({existing_today['status']} order_id={existing_today.get('alpacaOrderId', '?')})"
        )
        return {"status": "skipped", "reasons": ["TSFA guard: one buy per ticker per day"]}

    # 5. Place bracket order
    client = get_trading_client()
    order_id = None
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
                client_order_id=client_order_id,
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
                client_order_id=client_order_id,
            )

        order = client.submit_order(req)
        order_id = str(order.id)

        # 6. Persist order to MongoDB
        order_doc = {
            "ticker": ticker,
            "run_id": run_id,
            "client_order_id": client_order_id,
            "session_date": session_date,
            "sleeve": "satellite",
            "alpacaOrderId": order_id,
            "signal_id": str(signal.get("_id", "")),
            "decision": decision,
            "final_score": signal.get("final_score"),
            "final_score_base": signal.get("final_score_base"),
            "social": signal.get("social"),  # SVC vector at decision time
            "mirofish_tilt": signal.get("mirofish_tilt"),  # score-level attribution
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
        if order_id:
            # Acceptance is broker truth even if a later local write failed.
            # The durable entry intent retains its identity for reconciliation.
            return {"status": "submitted", "order_id": order_id, "sizing": sizing,
                    "persistence_error": True}
        col_signals.update_one(
            {"_id": signal["_id"]},
            {"$set": {"status": "error", "error": str(e)}},
        )
        return {"status": "error", "reason": type(e).__name__, "submission_attempted": True}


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
    ticker = str(signal["ticker"]).upper()
    run_id = signal.get("run_id", "?")

    # The Alpaca account is shared with the AI-team sleeve.  A SELL signal is
    # actionable only when FM's ownership ledger explicitly tracks the ticker.
    # Do this before asking Alpaca for the position so an untracked lot can
    # never become a sell candidate.
    if ticker not in _fm_tracked_symbols():
        reason = "not_fm_tracked"
        try:
            get_collection("signals").update_one(
                {"_id": signal["_id"]},
                {"$set": {"status": "skipped", "skip_reason": reason}},
            )
        except Exception as e:
            log.warning(f"[{run_id}] {ticker} skip status write failed (non-fatal): {e}")
        log.warning(f"[{run_id}] {ticker} SELL skipped — {reason}")
        return {"status": "skipped", "reasons": [reason]}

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
    # Clamp to broker-available shares: a live TP/stop leg reserves qty and a
    # full-qty submit would 403 in a loop. Fail-open on lookup errors.
    qty, avail_note = _exit_qty_available(client, ticker, qty)
    if qty <= 0:
        reason = f"no_available_qty ({avail_note})"
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": reason}})
        log.warning(f"[{run_id}] {ticker} SELL skipped — {reason}")
        return {"status": "skipped", "reasons": [reason]}
    if avail_note:
        log.warning(f"[{run_id}] {ticker} SELL clamped: {avail_note}")

    # One sell per ticker per day (mirrors the buy-side TSFA guard).
    # Failed attempts (rejected/expired/error/cancelled) moved no shares and
    # must not block a retry — see _sell_attempted_today.
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    if _sell_attempted_today(col_orders, ticker, today_start):
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": "sell_already_today"}})
        return {"status": "skipped", "reasons": ["sell already placed today"]}

    # T+1 Day-Trade Guard: prevent same-day round trips
    from execution.day_trade_guard import assert_not_day_trade
    can_sell, dt_reason = assert_not_day_trade(ticker)
    if not can_sell:
        col_signals.update_one({"_id": signal["_id"]}, {"$set": {"status": "skipped", "skip_reason": dt_reason}})
        log.warning(f"[{run_id}] {ticker} SELL blocked by day-trade guard: {dt_reason}")
        return {"status": "skipped", "reasons": [dt_reason]}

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
        "sleeve": signal.get("sleeve", "satellite"),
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

    # No close reflection here: the order is only *submitted* — nothing has
    # filled yet. Recording an unrealized snapshot as "realized" poisons the
    # learning loop. The reflection is recorded once sync_orders confirms the
    # fill (see the filled branch, guarded by `reflection_recorded`).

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
    tracked_symbols = _fm_tracked_symbols()
    if not tracked_symbols:
        log.info("[TRAIL] no FM-tracked positions — scan skipped (fail closed)")
        return []

    try:
        positions = [
            pos for pos in client.get_all_positions()
            if str(pos.symbol).upper() in tracked_symbols
        ]
    except Exception as e:
        log.warning(f"Trailing stop scan failed to fetch positions: {e}")
        return []

    log.info(
        f"[TRAIL] scanning FM-tracked symbols only: {sorted(tracked_symbols)} "
        f"(broker_matches={len(positions)})"
    )
    results = []
    for pos in positions:
        ticker = str(pos.symbol).upper()
        current = float(pos.current_price or 0)
        qty = float(pos.qty or 0)
        plpc = float(pos.unrealized_plpc or 0)
        avg_entry = float(pos.avg_entry_price or 0)
        if current <= 0 or qty <= 0:
            continue
        # Clamp to broker-available shares: a live TP/stop leg reserves qty
        # (held_for_orders) and a full-qty submit 403s in a hot loop (ALSN
        # 2026-09-16). Skip only when the broker positively reports nothing
        # available; fail open on missing fields.
        try:
            avail = float(getattr(pos, "qty_available", qty))
        except (TypeError, ValueError):
            avail = qty
        if avail < 0:
            avail = 0
        if avail <= 0:
            log.warning(
                f"[TRAIL] {ticker} exit SKIPPED: 0 of {qty:g} shares available "
                f"(rest held by open legs) — resolve the conflicting order, not the exit")
            results.append({"ticker": ticker, "status": "skipped", "reason": "held_for_orders"})
            continue
        if avail < qty:
            log.warning(f"[TRAIL] {ticker} exit clamped to available {avail:g} of {qty:g}")
            qty = avail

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

        # Dedup: one live/completed sell per ticker per day (covers engine
        # SELLs + auto-exit). Failed attempts moved no shares — see
        # _sell_attempted_today.
        if _sell_attempted_today(col_orders, ticker, today_start):
            continue

        # T+1 Day-Trade Guard: prevent same-day round trips
        from execution.day_trade_guard import assert_not_day_trade
        can_sell, dt_reason = assert_not_day_trade(ticker)
        if not can_sell:
            log.warning(f"[TRAIL] {ticker} trail exit SKIPPED by day-trade guard: {dt_reason}")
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
                "sleeve": "satellite",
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
            # No close reflection here (order only submitted). sync_orders
            # records it once the fill is confirmed.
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
    from execution.risk import (
        check_stop_loss_violations,
        get_account,
        check_thesis_intact,
        _fm_tracked_symbols,
    )

    tracked_symbols = _fm_tracked_symbols()
    if not tracked_symbols:
        log.info("[AUTO-EXIT] no FM-tracked positions — scan skipped (fail closed)")
        return []
    log.info(f"[AUTO-EXIT] scanning FM-tracked symbols only: {sorted(tracked_symbols)}")
    violators = check_stop_loss_violations(tracked_symbols)
    if not violators:
        log.info("No stop-loss violations found")
        return []

    client = get_trading_client()
    col_orders = get_collection("orders")
    today_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0, tzinfo=None
    )
    results = []
    skipped = []

    for v in violators:
        ticker = v["symbol"]
        qty = v["qty"]

        # One live/completed sell per ticker per day: coordinate auto-exit
        # with signal, trailing, and any other FM sell path. Failed attempts
        # moved no shares — see _sell_attempted_today.
        if _sell_attempted_today(col_orders, ticker, today_start):
            skipped.append({"ticker": ticker, "pnl_pct": v["pnl_pct"], "reason": "sell_already_today"})
            continue

        # Clamp to broker-available shares (see trail scan): a live TP/stop
        # leg reserves qty and a full-qty submit 403s in a hot loop.
        qty, avail_note = _exit_qty_available(client, ticker, qty)
        if qty <= 0:
            skipped.append({"ticker": ticker, "pnl_pct": v["pnl_pct"], "reason": f"no_available_qty ({avail_note})"})
            log.warning(f"[AUTO-EXIT] {ticker} exit SKIPPED: {avail_note}")
            continue
        if avail_note:
            log.warning(f"[AUTO-EXIT] {ticker} exit clamped: {avail_note}")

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

        # T+1 Day-Trade Guard: prevent same-day round trips
        from execution.day_trade_guard import assert_not_day_trade
        can_sell, dt_reason = assert_not_day_trade(ticker)
        if not can_sell:
            log.warning(f"[AUTO-EXIT] {ticker} stop-loss exit SKIPPED by day-trade guard: {dt_reason}")
            skipped.append({"ticker": ticker, "pnl_pct": v["pnl_pct"], "reason": dt_reason})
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
                "sleeve": "satellite",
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

            # No close reflection here (order only submitted). sync_orders
            # records it once the fill is confirmed.
        except Exception as e:
            log.error(f"[AUTO-EXIT] Failed to sell {ticker}: {e}", exc_info=True)
            results.append({"ticker": ticker, "status": "error", "reason": str(e), "pnl_pct": v["pnl_pct"]})

    if skipped:
        log.info(f"[AUTO-EXIT] Skipped {len(skipped)} violators (thesis intact): {[s['ticker'] for s in skipped]}")
    return results


HEDGE_ENABLED = os.getenv("HEDGE_ENABLED", "1") == "1"
HEDGE_INSTRUMENT = "SPY"
# Regime -> fraction of book beta to short. Good economy = no hedge.
HEDGE_PCT_BY_REGIME = {"RECESSION": 1.0, "STAGFLATION": 0.5}
# Futures migration: 1 MES can only hedge books whose beta exposure is at
# least 0.75x MES notional (else a single contract over-hedges). The
# installed SDK has no futures order path, so this only emits a migration
# signal — SPY shares keep hedging until the futures stack is enabled.
MES_MULTIPLIER = 5.0
MES_MIN_FIT = 0.75


def _futures_migration_signal(hedge_notional: float) -> str | None:
    """Return a migration note when the book outgrows SPY-share granularity."""
    try:
        import yfinance as yf
        es = float(yf.Ticker("ES=F").history(period="1d")["Close"].iloc[-1])
    except Exception:
        return None
    mes = es * MES_MULTIPLIER
    if hedge_notional >= mes * MES_MIN_FIT:
        return (f"hedge_migration: target ${hedge_notional:,.0f} >= 0.75 MES "
                f"(${mes:,.0f}) — enable futures stack (SDK + account) to switch "
                f"from SPY short (~50% Reg-T margin) to MES (~SPAN margin)")
    return None


def maintain_hedge() -> dict:
    """Auto SPY-short hedge sized to book beta when the economy turns bad.

    Runs in the daily signal pass (non-fatal). Target = regime hedge % of
    book beta (RECESSION 100%, STAGFLATION 50%, else flat). Adjusts the live
    SPY position toward target with GTC market orders; covers to flat when
    the regime heals. Whole shares only. Skips if SPY is net long
    (core/manual — never fight another sleeve). All-free inputs.
    """
    from db.mongo import get_collection
    if not HEDGE_ENABLED:
        return {"status": "disabled"}
    try:
        from signals.macro import get_macro_signal
        regime = get_macro_signal().regime
    except Exception as e:
        log.warning(f"[HEDGE] regime read failed, staying flat (non-fatal): {e}")
        return {"status": "skipped", "reason": "regime_unavailable"}
    target_pct = HEDGE_PCT_BY_REGIME.get(regime, 0.0)

    client = get_trading_client()
    try:
        spy_pos = client.get_open_position(HEDGE_INSTRUMENT)
        spy_qty = float(spy_pos.qty or 0)
    except Exception:
        spy_qty = 0.0
    if spy_qty > 0:
        log.warning(f"[HEDGE] SPY net long ({spy_qty}) — owned by another sleeve, hedge skipped")
        return {"status": "skipped", "reason": "spy_net_long"}
    current_short = -spy_qty

    target_shares = 0
    rec = None
    if target_pct > 0:
        try:
            from risk.hedge import PositionSnapshot, compute_betas, compute_spy_short_hedge
            snaps = []
            for p in client.get_all_positions():
                sym = str(p.symbol).upper()
                if sym == HEDGE_INSTRUMENT or sym not in _fm_tracked_symbols():
                    continue
                mv = abs(float(p.market_value or 0))
                if mv <= 0:
                    continue
                snaps.append(PositionSnapshot(symbol=sym, qty=float(p.qty or 0),
                                             market_value=mv,
                                             current_price=float(p.current_price or 0)))
            if snaps:
                compute_betas(snaps)
                rec = compute_spy_short_hedge(snaps, target_pct)
                target_shares = int(rec.legs[0].shares) if rec.legs else 0
        except Exception as e:
            log.warning(f"[HEDGE] sizing failed, staying flat (non-fatal): {e}")
            return {"status": "skipped", "reason": f"sizing_failed: {type(e).__name__}"}

    delta = int(target_shares - current_short)
    if target_pct > 0 and rec is not None:
        try:
            _mig = _futures_migration_signal(float(rec.book_beta_dollar) * target_pct)
            if _mig:
                log.warning(f"[HEDGE] {_mig}")
        except Exception:
            pass
    col_orders = get_collection("orders")
    if delta == 0:
        return {"status": "noop", "regime": regime,
                "target_pct": target_pct, "short": int(current_short)}
    side = OrderSide.SELL if delta > 0 else OrderSide.BUY
    action = "HEDGE_SHORT" if delta > 0 else "HEDGE_COVER"
    try:
        order = client.submit_order(MarketOrderRequest(
            symbol=HEDGE_INSTRUMENT, qty=abs(delta), side=side,
            time_in_force=TimeInForce.GTC))
        order_id = str(order.id)
        col_orders.insert_one({
            "ticker": HEDGE_INSTRUMENT, "run_id": "hedge",
            "alpacaOrderId": order_id, "signal_id": "",
            "decision": action, "final_score": None, "sleeve": "hedge",
            "side": side.value.lower(), "order_type": "market",
            "shares": abs(delta), "entry_price": None,
            "stop_price": None, "target_price": None, "sizing": None,
            "status": "submitted", "alpaca_status": str(order.status),
            "createdAt": datetime.now(timezone.utc),
        })
        log.warning(f"[HEDGE] {action}: SPY {side.value.lower()} {abs(delta)}x "
                    f"(regime={regime} pct={target_pct:.0%} target={target_shares} was_short={int(current_short)})")
        return {"status": "submitted", "order_id": order_id, "action": action,
                "regime": regime, "shares": abs(delta)}
    except Exception as e:
        log.error(f"[HEDGE] {action} failed: {e}", exc_info=True)
        return {"status": "error", "reason": str(e)}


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
