"""Core sleeve: SPY index core position manager (FM v2, fm2-core-sleeve-impl).

Architecture §2a. The core sleeve holds SPY at CORE_TARGET_PCT of equity with
regime-gated leverage (SPX > 200d MA AND RV20 < cap -> CORE_MAX_LEV, else 1.0x,
never below 1.0x). Rebalance triggers: ±CORE_DRIFT_BAND drift or
CORE_REBALANCE_INTERVAL_DAYS trading days elapsed. Execution is T+1-safe and
uses marketable limits only. Everything lives behind CORE_SLEEVE_ENABLED
(default 0): with the flag unset this module performs zero writes and zero
orders.

Account-scope rule (hard requirement): the core sleeve only ever enumerates
FM-owned SPY exposure — the `positions` ledger (sleeve=core) or sleeve=core
order docs. Raw Alpaca get_all_positions() is never an ownership source (the
account is shared with the AI-team sleeve).
"""

import json
import math
import os
import secrets
import threading
from datetime import date as _date, datetime, time as _dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from db.log_setup import get_logger
from db.mongo import get_collection

log = get_logger(__name__)

CORE_SLEEVE_SYMBOL = "SPY"
STATE_DOC_ID = "core"
_ET_TZ = ZoneInfo("America/New_York")

# Same stop-distance convention as check_portfolio_heat's fallback: core SPY
# has no per-position bracket stop, so its heat contribution is valued at a
# 5% stop distance of market value (a "risk-space proxy" per architecture §2a).
CORE_STOP_PCT_FALLBACK = 0.05

# Exactly nine UNIQUE broker truth keys persisted on adopted order documents
# (fm2-core-rebalance-identity-recovery, audit of 880fba5). Every adopt
# result propagates this same key set verbatim — never ad-hoc duplicates.
_BROKER_TRUTH_KEYS = (
    "broker_order_id",
    "broker_status",
    "broker_qty",
    "broker_side",
    "broker_limit_price",
    "broker_filled_avg_price",
    "broker_filled_qty",
    "broker_filled_at",
    "broker_created_at",
)

_BROKER_STATUS_RANK = {
    "new": 10,
    "accepted": 20,
    "pending_new": 20,
    "held": 20,
    "partially_filled": 30,
    "partial": 30,
    "canceled": 40,
    "cancelled": 40,
    "rejected": 40,
    "expired": 40,
    "unfilled": 40,
    "not_found": 40,
    "degraded": 45,
    "filled": 50,
    "reconciled": 50,
    "stopped": 40,
    "suspended": 40,
    "done_for_day": 40,
}

# The Mongo deployment used by FM is not guaranteed to be a replica set, so
# reconciliation cannot depend on a multi-document transaction.  This lock
# closes same-process races; the per-document event marker below is the
# cross-process/idempotency boundary and lets a retry resume after any write
# has durably mutated its document but raised before returning.
_CORE_FILL_LOCK = threading.RLock()
_FILL_EVENT_ID_FIELD = "last_applied_fill_event_id"
_FILL_EVENT_DELTA_FIELD = "last_applied_fill_delta"
_FIRST_FILL_OBSERVED_FIELD = "first_filled_observed_at"

# These are broker terminal states.  ``degraded`` is an internal safety
# state, not broker truth, and must never participate in terminal
# contradiction detection or historical-order classification.
_BROKER_TERMINAL_STATUSES = frozenset((
    "filled", "canceled", "cancelled", "rejected", "expired",
    "unfilled", "not_found", "stopped", "suspended", "done_for_day",
))

# The decision snapshot is the write-ahead contract.  These fields are
# persisted before a broker callback and are immutable for the lifetime of
# the client-order identity.  Broker observations are deliberately not part
# of this tuple: they are mutable external truth and are merged separately.
_DECISION_SNAPSHOT_FIELDS = (
    "entry_price",
    "price_as_of",
    "decision_at",
    "regime",
    "lev_target",
    "target_pct",
    "current_shares",
    "target_shares",
    "projected_shares",
    "current_gross_weight",
    "target_gross_weight",
    "projected_gross_weight",
    "core_heat_before",
    "projected_core_heat_after",
    "confirmed_core_heat",
    "core_max_heat",
    "heat_semantics",
    "spy_price",
    "equity",
    "last_rebalance",
    "action",
    "createdAt",
)
_DECISION_SNAPSHOT_NULLABLE_FIELDS = frozenset(("last_rebalance",))


def _truth_timestamp(value):
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _truth_status(value) -> str | None:
    if value is None:
        return None
    value = str(getattr(value, "value", value)).split(".")[-1].lower()
    return value or None


def _truth_number(value, *, integer=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    if integer:
        if not number.is_integer():
            return None
        return int(number)
    return number


def _status_rank(value) -> int:
    return _BROKER_STATUS_RANK.get(_truth_status(value), 0)


def _status_is_terminal(value) -> bool:
    return _truth_status(value) in _ORDER_TERMINAL_STATUSES + (
        "unfilled", "not_found", "degraded", "reconciled", "stopped",
        "suspended", "done_for_day",
    )


def _broker_terminal_statuses(*documents) -> set[str]:
    """Return effective broker terminal statuses from durable observations.

    Local ``status`` is only considered when it itself is a broker terminal
    state.  Broker/API status and durable terminal fields take precedence over
    a local compatibility status such as ``partial``.  This prevents a
    partial-then-cancelled historical row from being mistaken for an active
    order epoch, and keeps contradictory terminal observations visible before
    monotonic merging can hide one behind the other.
    """
    statuses: set[str] = set()
    terminal_fields = (
        "alpaca_status", "broker_status", "terminal_status",
        "terminal_state", "final_status", "broker_terminal_status",
        "status",
    )
    for document in documents:
        if not isinstance(document, dict):
            continue
        for field in terminal_fields:
            status = _truth_status(document.get(field))
            if status in _BROKER_TERMINAL_STATUSES:
                statuses.add(status)
    if statuses <= {"canceled", "cancelled"}:
        return {"cancelled"} if statuses else set()
    return statuses


def _terminal_status_conflict(statuses: set[str]) -> bool:
    """Whether terminal observations disagree, treating cancel spellings alike."""
    normalized = {
        "cancelled" if status in {"canceled", "cancelled"} else status
        for status in statuses
    }
    return len(normalized) > 1


def _merge_broker_truth(existing: dict | None, incoming: dict | None,
                        *, observed_at: datetime | None = None) -> dict:
    """Merge broker observations without allowing stale truth to regress.

    ``broker_filled_qty`` and broker timestamps are monotonic.  Statuses use
    the lifecycle rank above, so a delayed ``accepted``/``partial`` report
    cannot move a terminal local document backwards.  Missing fields in a
    sparse SDK/test response never erase an already-populated broker fact.
    """
    existing = existing if isinstance(existing, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    old_updated = _truth_timestamp(existing.get("broker_updated_at"))
    new_updated = _truth_timestamp(incoming.get("broker_updated_at"))
    observed_at = _truth_timestamp(observed_at)

    def _incoming_is_newer() -> bool:
        """Choose fields from a newer broker observation when timestamps exist."""
        if new_updated is not None and old_updated is not None:
            return new_updated >= old_updated
        if new_updated is not None:
            return True
        # ``observed_at`` is the local read time, not broker truth. It cannot
        # prove that a sparse response supersedes a broker snapshot carrying
        # its own newer ``updated_at``.
        if old_updated is not None:
            return False
        return True

    merged = {}
    for key in _BROKER_TRUTH_KEYS:
        old = existing.get(key)
        new = incoming.get(key)
        if key == "broker_filled_qty":
            old_qty = _truth_number(old, integer=True)
            new_qty = _truth_number(new, integer=True)
            if old_qty is not None and new_qty is not None:
                merged[key] = max(old_qty, new_qty)
            elif old_qty is not None:
                merged[key] = old_qty
            else:
                merged[key] = new_qty if new_qty is not None else 0
        elif key == "broker_status":
            old_status = _truth_status(old)
            new_status = _truth_status(new)
            if old_status and new_status:
                new_rank = _status_rank(new_status)
                old_rank = _status_rank(old_status)
                merged[key] = (
                    old_status
                    if (new_updated is not None and old_updated is not None
                        and new_updated < old_updated
                        and _status_is_terminal(old_status))
                    else (
                        new_status
                        if new_rank > old_rank
                        or (new_rank == old_rank and _incoming_is_newer())
                        else old_status
                    )
                )
            else:
                merged[key] = new_status or old_status
        elif key == "broker_order_id":
            # A broker identity is immutable once observed. A contradictory
            # observation is handled by reconciliation as a degraded
            # conflict, never by replacing the identity in-place.
            merged[key] = old or new
        elif key in ("broker_filled_at", "broker_created_at"):
            old_ts = _truth_timestamp(old)
            new_ts = _truth_timestamp(new)
            if key == "broker_created_at":
                merged[key] = old_ts or new_ts
            else:
                # ``broker_filled_at`` is authoritative event attribution,
                # not a freshness clock.  Once established it is immutable;
                # reconciliation reports a conflict instead of moving the
                # fill into a different ET session.
                merged[key] = old_ts or new_ts
        else:
            merged[key] = (
                new if new is not None and (old is None or _incoming_is_newer())
                else old
            )
    merged["broker_updated_at"] = max(
        (ts for ts in (old_updated, new_updated)
         if ts is not None),
        default=None,
    )
    old_client = existing.get("broker_client_order_id")
    new_client = incoming.get("broker_client_order_id")
    merged["broker_client_order_id"] = (
        old_client
        if isinstance(old_client, str) and old_client
        and isinstance(new_client, str) and new_client
        and old_client != new_client
        else (
            new_client
            if isinstance(new_client, str) and new_client
            else old_client
        )
    )
    return merged


def _broker_observation(order) -> dict:
    """Return canonical truth plus the SDK's update timestamp.

    The public lower result intentionally remains the historical fifteen-key
    contract.  Persistence/reconciliation additionally carries
    ``broker_updated_at`` and the broker client identity when available.
    """
    truth = _broker_truth_fields(order)
    if isinstance(order, dict):
        updated = order.get("broker_updated_at", order.get("updated_at"))
        client_id = order.get("client_order_id")
    else:
        updated = getattr(order, "updated_at", None)
        client_id = getattr(order, "client_order_id", None)
    truth["broker_updated_at"] = _truth_timestamp(updated)
    if isinstance(client_id, str) and client_id:
        truth["broker_client_order_id"] = client_id
    return truth


def _broker_truth_fields(order) -> dict:
    """Extract exactly the nine broker-truth fields from a broker/order doc."""

    def _raw(key: str, attr: str):
        if isinstance(order, dict):
            return order.get(key)
        return getattr(order, attr, None)

    def _f(v, integer: bool = False):
        try:
            fv = float(v) if v is not None else None
            if fv is None or not math.isfinite(fv):
                return None
            if integer and not fv.is_integer():
                return None
            return int(fv) if integer else fv
        except (TypeError, ValueError, OverflowError):
            return None

    def _ts(v):
        return _truth_timestamp(v)

    filled = _raw("broker_filled_qty", "filled_qty")
    filled_qty = _f(filled, integer=True)
    if filled is None:
        # SDKs commonly represent an accepted but untouched order with a
        # null filled quantity; at the transport boundary that is the
        # canonical zero, not an invented fill.
        filled_qty = 0
    elif filled_qty is not None and filled_qty < 0:
        filled_qty = None

    broker_qty = _f(_raw("broker_qty", "qty"), integer=True)
    if broker_qty is not None and broker_qty <= 0:
        broker_qty = None
    return {
        "broker_order_id": _status_str(_raw("broker_order_id", "id")),
        "broker_status": _status_str(_raw("broker_status", "status")),
        "broker_qty": broker_qty,
        "broker_side": _status_str(_raw("broker_side", "side")),
        "broker_limit_price": _f(_raw("broker_limit_price", "limit_price")),
        "broker_filled_avg_price": _f(
            _raw("broker_filled_avg_price", "filled_avg_price")),
        "broker_filled_qty": filled_qty,
        "broker_filled_at": _ts(_raw("broker_filled_at", "filled_at")),
        "broker_created_at": _ts(_raw("broker_created_at", "created_at")),
    }


def _lower_success_result(*, status: str, broker_outcome: str,
                          client_order_id: str,
                          side: str, qty: int, limit_price: float,
                          broker_truth: dict) -> dict:
    """Build the exact lower success shape for every submit/adoption path."""
    return {
        "status": status,
        "broker_outcome": broker_outcome,
        "client_order_id": client_order_id,
        "side": side,
        "qty": qty,
        "limit_price": limit_price,
        **{key: broker_truth.get(key) for key in _BROKER_TRUTH_KEYS},
    }


def core_enabled() -> bool:
    """CORE_SLEEVE_ENABLED flag (default OFF — zero behavior when unset)."""
    _v = os.getenv("CORE_SLEEVE_ENABLED", "0")
    return _v.lower() in ("1", "true", "yes")


class CoreConfigError(Exception):
    """Invalid/nonfinite/inconsistent core configuration — degraded/no-order."""


def _is_integral(v: float) -> bool:
    return math.isfinite(v) and float(v).is_integer() and v > 0


# (env_var, strategy_version_attr, default, domain predicate). Approved integer
# values are 200 (MA) and 21 (interval) — anything else fails closed.
CORE_PARAM_SPECS: dict[str, tuple[str, str, float, object]] = {
    "target_pct": ("CORE_TARGET_PCT", "core_target_pct", 0.60,
                   lambda v: math.isfinite(v) and 0.50 <= v <= 0.70),
    "min_pct": ("CORE_MIN_PCT", "core_min_pct", 0.50,
                lambda v: math.isfinite(v) and v == 0.50),
    "max_lev": ("CORE_MAX_LEV", "core_max_lev", 1.35,
                lambda v: math.isfinite(v) and 1.0 <= v <= 1.35),
    "ma_days": ("CORE_REGIME_MA_DAYS", "core_regime_ma_days", 200,
                lambda v: _is_integral(v) and int(v) == 200),
    "rv_cap": ("CORE_REGIME_RV_CAP", "core_regime_rv_cap", 0.20,
               lambda v: math.isfinite(v) and 0.0 < v <= 1.0),
    "drift_band": ("CORE_DRIFT_BAND", "core_drift_band", 0.05,
                   lambda v: math.isfinite(v) and 0.0 <= v <= 1.0),
    "interval_days": ("CORE_REBALANCE_INTERVAL_DAYS", "core_rebalance_interval_days", 21,
                      lambda v: _is_integral(v) and int(v) == 21),
    "max_heat": ("CORE_MAX_HEAT", "core_max_heat", 0.35,
                 lambda v: math.isfinite(v) and 0.0 <= v <= 1.0),
}


def _resolve_tiered(env_var: str, version_attr: str, default: float):
    """Public env > active strategy version > default (VAL-CORE-002).

    An env var that is present but unparseable raises — it never silently
    falls through to the version/default tier.
    """
    raw = os.environ.get(env_var)
    if raw is not None:
        try:
            return float(raw)
        except ValueError:
            raise CoreConfigError(f"{env_var}={raw!r} is not a finite number")
    try:
        from execution.strategy_version import get_active_version
        v = get_active_version()
        if v is not None and getattr(v, version_attr, None) is not None:
            return float(getattr(v, version_attr))
    except CoreConfigError:
        raise
    except Exception as e:
        log.debug(f"core version lookup skipped, using default tier: {e}")  # MongoDB unavailable → default tier
    return float(default)


def resolve_core_params() -> dict:
    """Resolve + validate every CORE parameter (env > version > default).

    Invalid, nonfinite, non-integral, or internally inconsistent values raise
    CoreConfigError → callers degrade and submit no order. CORE_LEV_STEP is
    rejected outright: live leverage is binary (1.0x or CORE_MAX_LEV).
    """
    if os.getenv("CORE_LEV_STEP") is not None:
        raise CoreConfigError(
            "CORE_LEV_STEP is rejected: live leverage is binary "
            "(1.0x or CORE_MAX_LEV); backtests sweep explicit CORE_MAX_LEV")
    params = {}
    for key, (env_var, version_attr, default, domain_ok) in CORE_PARAM_SPECS.items():
        val = _resolve_tiered(env_var, version_attr, default)
        try:
            val = float(val)
        except (TypeError, ValueError):
            raise CoreConfigError(f"{env_var}={val!r} is not a finite number")
        if not domain_ok(val):
            raise CoreConfigError(f"{env_var}={val!r} outside valid domain for {key}")
        params[key] = val
    return params


def get_core_params() -> dict:
    """Core sleeve params (env-resolvable; .env untouched until go-live)."""
    return resolve_core_params()


# ── Decision quote (VAL-CORE-003: one fresh NBBO midpoint) ─────────────────

_DECISION_QUOTE: dict | None = None  # per-decision context shared with heat checks


def current_decision_price() -> float | None:
    """Midpoint of the active decision quote, if one is in context."""
    if _DECISION_QUOTE and _DECISION_QUOTE.get("ok"):
        return _DECISION_QUOTE["mid"]
    return None


def fetch_spy_nbbo() -> tuple[float, float, datetime]:
    """Live SPY NBBO (bid, ask, quote timestamp) via the cached market-data client.

    VAL-CORE-003 adapter: alpaca-py 0.43.2 `StockHistoricalDataClient.
    get_stock_latest_quote(StockLatestQuoteRequest(symbol_or_symbols='SPY',
    feed=IEX))` through the shared cached factory in execution.orders — NEVER
    the TradingClient, which carries no market-data API. Normalizes the
    response dict['SPY'] Quote bid_price/ask_price/aware timestamp with no
    synthetic fallbacks: a missing symbol/field, a naive or non-datetime
    timestamp raises here and capture_decision_quote degrades to no-order.
    (Stubbed in tests via patch.object(fetch_spy_nbbo) or the data client.)
    """
    from alpaca.data.enums import DataFeed
    from alpaca.data.requests import StockLatestQuoteRequest

    from execution.orders import _get_data_client

    resp = _get_data_client().get_stock_latest_quote(
        StockLatestQuoteRequest(symbol_or_symbols=CORE_SLEEVE_SYMBOL, feed=DataFeed.IEX))
    quote = resp.get(CORE_SLEEVE_SYMBOL) if isinstance(resp, dict) else None
    if quote is None:
        raise LookupError(f"{CORE_SLEEVE_SYMBOL} absent from latest-quote response")
    bid = getattr(quote, "bid_price", None)
    ask = getattr(quote, "ask_price", None)
    ts = getattr(quote, "timestamp", None)
    if bid is None or ask is None or ts is None:
        raise LookupError(f"{CORE_SLEEVE_SYMBOL} quote missing bid/ask/timestamp fields")
    if not isinstance(ts, datetime):
        raise TypeError(f"{CORE_SLEEVE_SYMBOL} quote timestamp is "
                        f"{type(ts).__name__}, not datetime")
    if ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
        raise ValueError(f"{CORE_SLEEVE_SYMBOL} quote timestamp is naive — "
                         "refusing to synthesize a timezone")
    return float(bid), float(ask), ts


def capture_decision_quote(now: datetime | None = None) -> dict:
    """Capture ONE fresh, non-crossed SPY NBBO snapshot for the whole decision.

    Positive bid/ask, bid <= ask, age <= 60s at the decision clock. The caller
    reuses mid + price_as_of unchanged for target/drift/heat/state — no
    component refetches or substitutes last trade/previous close/cost basis.
    """
    global _DECISION_QUOTE
    now = now or datetime.now(timezone.utc)
    try:
        bid, ask, ts = fetch_spy_nbbo()
    except Exception as e:
        log.warning(f"decision quote fetch failed — degraded: {e}")
        quote = {"ok": False, "reason": "quote_unavailable", "call_count": 1}
        _DECISION_QUOTE = quote
        return quote
    if bid is None or ask is None:
        reason = "quote_missing"
    elif not (isinstance(bid, (int, float)) and isinstance(ask, (int, float))
              and math.isfinite(float(bid)) and math.isfinite(float(ask))):
        reason = "quote_nonfinite"
    elif bid <= 0 or ask <= 0:
        reason = "quote_nonpositive"
    elif bid > ask:
        reason = "quote_crossed"
    elif not isinstance(ts, datetime):
        reason = "quote_timestamp_invalid"
    elif ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
        # Naive timestamp = malformed (VAL-CORE-003): never localize synthetically.
        reason = "quote_timestamp_invalid"
    else:
        age = (now - ts).total_seconds()
        if age > 60 or age < -1:
            reason = "quote_stale" if age > 60 else "quote_timestamp_invalid"
        else:
            reason = None
    if reason is not None:
        quote = {"ok": False, "reason": reason, "call_count": 1}
    else:
        quote = {"ok": True, "bid": float(bid), "ask": float(ask),
                 "mid": (float(bid) + float(ask)) / 2.0, "as_of": ts, "call_count": 1}
    _DECISION_QUOTE = quote
    return quote


def reset_decision_quote() -> None:
    """Clear the per-decision quote context (test hygiene)."""
    global _DECISION_QUOTE
    _DECISION_QUOTE = None


# ── Incremental-margin heat (VAL-CORE-007, user-confirmed 2026-08-29) ──────

def confirmed_core_heat(q_shares: float, price: float, equity: float, target_pct: float) -> float:
    """Confirmed heat = max(0, q×P/E − B): incremental borrowed exposure."""
    return max(0.0, (q_shares * price / equity) - target_pct)


def target_core_heat(target_pct: float, leverage: float) -> float:
    """Target heat = B × max(L − 1, 0) (e.g. 0.60 × 0.35 = 0.21)."""
    return target_pct * max(leverage - 1.0, 0.0)


def projected_core_heat(q: float, b: float, s: float, price: float,
                        equity: float, target_pct: float) -> float:
    """Projected post-trade heat at the decision price: max(0, (q+b−s)×P/E − B)."""
    return max(0.0, ((q + b - s) * price / equity) - target_pct)


def evaluate_core_heat_gate(*, q, b, s, price, equity, target_pct, max_heat) -> dict:
    """Projected-heat gate evaluated at the current decision price.

    A risk-increasing order fails ONLY on strict > CORE_MAX_HEAT (equality
    passes); a validated heat-reducing sell always passes even while still
    over cap. Missing equity/price and unknown/partial/conflicting ownership
    are distinct degraded reasons blocking risk-increasing orders — never
    zero heat. Oversells/negative quantities always fail.
    """
    if equity is None or not isinstance(equity, (int, float)) or not math.isfinite(float(equity)) or float(equity) <= 0:
        return {"ok": False, "reason": "missing_equity", "projected_heat": None, "gross_weight": None}
    if price is None or not isinstance(price, (int, float)) or not math.isfinite(float(price)) or float(price) <= 0:
        return {"ok": False, "reason": "missing_price", "projected_heat": None, "gross_weight": None}
    if q is None or q < 0:
        # Unknown ownership: aborts ordering, never assumes zero shares.
        return {"ok": False, "reason": "ownership_unknown", "projected_heat": None, "gross_weight": None}
    if b < 0 or s < 0 or s > q:
        return {"ok": False, "reason": "invalid_quantity", "projected_heat": None, "gross_weight": None}
    gross_after = (q + b - s) * float(price) / float(equity)
    heat_after = max(0.0, gross_after - target_pct)
    if b > 0 and heat_after > max_heat:  # strict exceedance blocks buys only
        return {"ok": False, "reason": "core_heat_exceeded",
                "projected_heat": heat_after, "gross_weight": gross_after}
    return {"ok": True, "reason": None, "projected_heat": heat_after, "gross_weight": gross_after}


# ── Ownership classification (VAL-CORE-010) ────────────────────────────────

def classify_core_ownership() -> dict:
    """Classify FM core SPY ownership from the durable positions ledger.

    known_zero: healthy complete read, no sleeve=core SPY row → immediately
    eligible for bootstrap. known: one valid core row. unknown: read failure,
    partial snapshot fields, duplicate/conflicting core rows, or legacy
    untagged SPY — ordering aborts, never assumes zero shares. Broker-only
    SPY lots never grant ownership (the broker is not consulted here at all).
    """
    try:
        rows = list(get_collection("positions").find(
            {"ticker": CORE_SLEEVE_SYMBOL, "status": {"$in": ["OPEN", "ACTIVE"]}}))
    except Exception as e:
        log.warning(f"core ownership: ledger read failed — unknown (aborts): {e}")
        return {"classification": "unknown", "shares": 0, "reason": "ledger_read_failed",
                "price_basis": None}
    if not rows:
        return {"classification": "known_zero", "shares": 0, "reason": None,
                "price_basis": None}
    untagged = [r for r in rows if r.get("sleeve") not in ("core", "satellite")]
    if untagged:
        # Legacy untagged SPY: not silently claimed by core, not assumed zero.
        return {"classification": "unknown", "shares": 0, "reason": "legacy_untagged_spy",
                "price_basis": None}
    core_rows = [r for r in rows if r.get("sleeve") == "core"]
    if len(core_rows) > 1:
        return {"classification": "unknown", "shares": 0, "reason": "conflicting_core_rows",
                "price_basis": None}
    if not core_rows:
        # Satellite-tagged SPY only: FM-owned, not core — core itself is known-zero.
        return {"classification": "known_zero", "shares": 0, "reason": None,
                "price_basis": None}
    doc = core_rows[0]
    raw_qty = doc.get("qty", doc.get("shares"))
    if raw_qty is None:
        return {"classification": "unknown", "shares": 0, "reason": "partial_core_row",
                "price_basis": None}
    try:
        qty = float(raw_qty)
    except (TypeError, ValueError):
        return {"classification": "unknown", "shares": 0, "reason": "partial_core_row",
                "price_basis": None}
    if qty < 0:
        return {"classification": "unknown", "shares": 0, "reason": "conflicting_core_rows",
                "price_basis": None}
    avg = doc.get("avg_entry_price")
    try:
        avg = float(avg) if avg is not None else None
    except (TypeError, ValueError):
        avg = None
    return {"classification": "known", "shares": int(math.floor(qty)), "reason": None,
            "price_basis": avg}


def core_position_state() -> dict:
    """FM core SPY shares + avg price (FM-scoped; used by legacy risk paths).

    Ownership sources: the `positions` ledger sleeve=core OPEN row, else net
    sleeve=core order docs (submission→import window). Read failures return
    0 shares here but run_core_pass uses classify_core_ownership and ABORTS
    on unknown — this legacy accessor never grants broker ownership either.
    """
    own = classify_core_ownership()
    if own["classification"] == "known":
        return {"shares": own["shares"], "avg_price": own["price_basis"]}
    if own["classification"] == "known_zero":
        try:
            col = get_collection("orders")
            net = 0.0
            for doc in col.find({"ticker": CORE_SLEEVE_SYMBOL, "sleeve": "core"}):
                status = str(doc.get("status") or "").lower()
                side = str(doc.get("side") or "").lower()
                shares = float(doc.get("shares") or 0)
                if side == "buy" and status in ("submitted", "filled", "partially_filled"):
                    net += shares
                elif side == "sell" and status == "filled":
                    net -= shares
            return {"shares": int(math.floor(net)), "avg_price": None}
        except Exception as e:
            log.warning(f"core order-doc lookup failed — failing closed to 0: {e}")
            return {"shares": 0, "avg_price": None}
    return {"shares": 0, "avg_price": None}


def core_heat_fraction(equity: float, spy_price: float | None = None) -> float:
    """Legacy stop-proxy heat contribution (retained for dashboard display
    only; the live risk gate uses incremental-margin semantics)."""
    if equity <= 0:
        return 0.0
    pos = core_position_state()
    if pos["shares"] <= 0:
        return 0.0
    price = pos["avg_price"]
    if not price and spy_price:
        try:
            price = float(spy_price)
        except (TypeError, ValueError):
            price = None
    if not price:
        return 0.0
    return pos["shares"] * price * CORE_STOP_PCT_FALLBACK / equity


# ── Regime gate (VAL-CORE-002) ─────────────────────────────────────────────

def compute_lev_target(spx_close: float, ma: float, rv20: float, params: dict | None = None) -> float:
    """Leverage target from the regime gate, clamped to [1.0, CORE_MAX_LEV].

    Strict inequalities: a close exactly AT the MA or RV20 exactly AT the cap
    is regime-off (1.0x). Never below 1.0x — deleveraging floor, not 0x.
    """
    params = params or get_core_params()
    max_lev = max(float(params["max_lev"]), 1.0)  # never below the 1.0x floor
    if spx_close > ma and rv20 < params["rv_cap"]:
        lev = max_lev
    else:
        lev = 1.0
    return min(max(lev, 1.0), max_lev)


def _rv20(closes: list[float]) -> float | None:
    """Annualized 20d realized vol from the most recent 20 daily returns."""
    if len(closes) < 21:
        return None
    tail = closes[-21:]
    rets = [(tail[i] / tail[i - 1] - 1.0) for i in range(1, len(tail))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def compute_regime(spx_closes: list[float], params: dict | None = None) -> dict:
    """Compute the core regime from daily SPX closes (most recent last)."""
    params = params or get_core_params()
    closes = ([float(c) for c in spx_closes]
              if isinstance(spx_closes, (list, tuple)) else [])
    ma_days = int(params["ma_days"])
    if len(closes) < ma_days + 1:
        log.warning(
            f"core regime: insufficient SPX history ({len(closes)} bars < {ma_days + 1}) "
            "— degraded/no-order (fail closed)"
        )
        return {"ok": False, "regime": "unavailable", "lev_target": 1.0,
                "spx_close": closes[-1] if closes else None, "ma": None, "rv20": None}
    ma = sum(closes[-ma_days:]) / ma_days
    rv = _rv20(closes)
    if rv is None:
        # Insufficient closes for exactly-21-session RV20: a third degraded
        # state, never a tradable 1.0x regime (VAL-CORE-002).
        return {"ok": False, "regime": "unavailable", "lev_target": 1.0,
                "spx_close": closes[-1], "ma": ma, "rv20": None}
    lev = compute_lev_target(closes[-1], ma, rv, params)
    return {"ok": True, "regime": "leveraged" if lev > 1.0 else "capped_at_1x",
            "lev_target": lev, "spx_close": closes[-1], "ma": ma, "rv20": rv}


# ── Sizing + triggers (VAL-CORE-003/004) ───────────────────────────────────

def compute_target_shares(equity: float, target_pct: float, lev: float, spy_price: float) -> int:
    """Target shares = equity × CORE_TARGET_PCT × leverage / SPY price (floored)."""
    if equity <= 0 or spy_price <= 0:
        return 0
    target_value = equity * target_pct * lev
    return int(math.floor(target_value / spy_price))


def et_session_date(dt: datetime) -> str:
    """ET-session date string YYYY-MM-DD for a UTC (or aware) datetime."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ET_TZ).strftime("%Y-%m-%d")


def _latest_completed_session(now: datetime, session_dates: list | None) -> str | None:
    """Latest fully completed ET session at `now` from the AUTHORITATIVE
    exchange calendar; the current session is excluded until its ACTUAL close
    time passes (half-days close early, e.g. 13:00 ET). When no authoritative
    session data is supplied the answer is None — the caller fails closed
    degraded/no-order rather than approximating weekdays (VAL-CORE-004)."""
    if not session_dates:
        return None
    today = et_session_date(now)
    t = now.astimezone(_ET_TZ).time()
    best = None
    for s in session_dates:
        s_date, s_close = _session_date_close(s)
        if not s_date:
            continue
        if s_close is None:
            log.warning("core interval: session-calendar row has missing/"
                        "malformed close metadata — fail closed (no 16:00 "
                        "fabrication)")
            return None
        if s_date < today or (s_date == today and t >= s_close):
            if best is None or s_date > best:
                best = s_date
    return best


def _session_date_close(s) -> tuple[str | None, _dtime | None]:
    """Normalize a calendar row to (YYYY-MM-DD, close time).

    Accepts the INSTALLED alpaca-py 0.43.2 Calendar shape (`close` is a naive
    `datetime`, e.g. datetime(2026, 11, 27, 13, 0) on a half-day), or
    {'date', 'close'} dict/object rows. A row whose close metadata is missing
    or malformed yields close=None — callers FAIL CLOSED instead of fabricating
    a completion time. Bare date strings are intentionally not a calendar
    input: every caller must provide the actual close metadata."""
    if isinstance(s, str):
        # Reject the old date-only fixture shape. Never invent a 16:00 ET
        # completion from a bare date.
        return s, None
    if isinstance(s, dict):
        d, c = s.get("date"), s.get("close")
    else:
        d, c = getattr(s, "date", None), getattr(s, "close", None)
    if isinstance(d, _date):
        d = d.strftime("%Y-%m-%d")
    elif d is not None:
        d = str(d)[:10]
    if isinstance(c, datetime):
        c = c.time()
    elif isinstance(c, str) and ":" in c:
        try:
            hh, mm = c.split(":")[:2]
            c = _dtime(int(hh), int(mm))
        except (ValueError, TypeError):
            return d, None  # unparseable close string — fail closed
    if not isinstance(c, _dtime):
        return d, None  # missing/wrong-type close metadata — fail closed
    return d, c


def count_completed_sessions_since(last_rebalance: datetime, now: datetime,
                                   session_dates: list | None = None) -> int:
    """Exact count of completed eligible sessions strictly after the last
    terminal rebalance session through the latest completed session.

    `session_dates` is the AUTHORITATIVE exchange calendar (holidays absent,
    half-days carrying their actual close time); the current incomplete
    session is excluded by _latest_completed_session. With no authoritative
    calendar the count is 0 — fail closed, never a weekday approximation.
    """
    if not isinstance(last_rebalance, datetime) or not session_dates:
        if not session_dates:
            log.warning("core interval: no authoritative session calendar — "
                        "count 0 (fail closed, no weekday approximation)")
        return 0
    last_s = et_session_date(last_rebalance)
    cutoff = _latest_completed_session(now, session_dates)
    if cutoff is None:
        return 0
    n = 0
    for s in session_dates:
        s_date, _ = _session_date_close(s)
        if s_date and last_s < s_date <= cutoff:
            n += 1
    return n


# ── Authoritative exchange calendar (VAL-CORE-004) ─────────────────────────

def fetch_exchange_sessions(now: datetime, lookback_days: int = 90) -> list[dict]:
    """Authoritative US-equity session calendar (date + ACTUAL close time)
    from the exchange calendar surface of the trading client
    (alpaca-py TradingClient.get_calendar). Holidays are absent by
    construction; half-days carry their real early close. Malformed rows
    raise — callers fail closed degraded/no-order instead of guessing."""
    from alpaca.trading.requests import GetCalendarRequest

    et_now = now.astimezone(_ET_TZ)
    cal = _get_broker().get_calendar(GetCalendarRequest(
        start=et_now.date() - timedelta(days=lookback_days),
        end=et_now.date() + timedelta(days=1)))
    sessions: list[dict] = []
    for row in cal or []:
        d, c = _session_date_close(row)
        if not d or c is None:
            raise ValueError(f"malformed exchange-calendar row "
                             f"(missing close metadata): {row!r}")
        sessions.append({"date": d, "close": c})
    return sessions


def rebalance_reason(current_shares: int, spy_price: float, equity: float,
                     target_shares: int, last_rebalance: datetime | None,
                     now: datetime, params: dict | None = None,
                     session_dates: list[str] | None = None) -> str | None:
    """Rebalance trigger: drift band OR completed-session interval. None = hold.

    Drift = |current_value − target_value| / equity (strict > band). The
    interval counts ACTUAL completed eligible sessions (not weekdays).
    """
    params = params or get_core_params()
    if current_shares <= 0:
        return "initial_entry" if target_shares > 0 else None
    if equity > 0:
        drift = abs(current_shares - target_shares) * spy_price / equity
        if drift > params["drift_band"]:
            return f"drift_band:{drift:.4f}"
    if last_rebalance is not None and count_completed_sessions_since(
            last_rebalance, now, session_dates) >= params["interval_days"]:
        return "interval_elapsed"
    return None


# ── FM-scoped core position (VAL-CORE-009) ─────────────────────────────────

# ── Data fetchers (monkeypatched in tests; IEX/Alpaca live) ────────────────

def fetch_spx_closes(days: int = 320) -> list[float]:
    """Daily SPX closes for the regime gate (most recent last)."""
    try:
        from signals.technical import fetch_bars_daily
        df = fetch_bars_daily("^GSPC", days=days)
        if df is None or df.empty or "close" not in df.columns:
            return []
        return [float(c) for c in df["close"].tolist()]
    except Exception as e:
        log.warning(f"SPX close fetch failed — core regime unavailable: {e}")
        return []


def fetch_spx_closes_completed(now: datetime | None = None) -> list[float]:
    """Daily SPX closes through the latest FULLY COMPLETED ET session.

    At a 13:00 ET decision the current session is still open, so its bar is
    excluded: same-session price changes cannot influence the regime
    (VAL-CORE-002 completed-session cutoff).
    """
    now = now or datetime.now(timezone.utc)
    et_today = now.astimezone(_ET_TZ).strftime("%Y-%m-%d")
    try:
        from signals.technical import fetch_bars_daily
        df = fetch_bars_daily("^GSPC", days=320)
        if df is None or df.empty or "close" not in df.columns:
            return []
        out = []
        for idx, row in df.iterrows():
            ds = None
            if getattr(idx, "strftime", None) is not None:
                ds = idx.strftime("%Y-%m-%d")
            elif isinstance(row, dict) and row.get("date"):
                ds = str(row["date"])[:10]
            if ds and ds >= et_today:
                continue  # current/incomplete session — excluded
            out.append(float(row["close"]))
        return out
    except Exception as e:
        log.warning(f"SPX completed-session close fetch failed — regime unavailable: {e}")
        return []


def refresh_core_monitor(now: datetime | None = None) -> dict:
    """Monitor-only core refresh for the hourly snapshot loop (VAL-CORE-010).

    Reads regime/quote/ownership and persists a `monitor` (or degraded) state
    document. NEVER submits, modifies, cancels, or re-prices any order — the
    only broker interaction here is a read-only NBBO quote.
    """
    now = now or datetime.now(timezone.utc)
    try:
        if not core_enabled():
            return {"status": "disabled"}
        params = get_core_params()
        regime = compute_regime(fetch_spx_closes_completed(now), params)
        quote = capture_decision_quote(now)
        ownership = classify_core_ownership()
        col_state = get_collection("core_state")
        prev = col_state.find_one({"_id": STATE_DOC_ID}) or {}
        last_rebalance = prev.get("last_rebalance")
        if not isinstance(last_rebalance, datetime):
            last_rebalance = None
        if not regime["ok"]:
            _persist_core_state(col_state, regime, params, None, None, 0, False,
                                last_rebalance, "no_order", now,
                                degraded_reason="regime_data_unavailable", status="degraded")
            return {"status": "regime_unavailable", "regime": regime["regime"]}
        if not quote["ok"] or ownership["classification"] == "unknown":
            reason = quote["reason"] if not quote["ok"] else \
                f"ownership_unknown:{ownership['reason']}"
            _persist_core_state(col_state, regime, params, None, None, 0, False,
                                last_rebalance, "no_order", now,
                                degraded_reason=reason, status="degraded")
            return {"status": "degraded", "reason": reason}
        target_shares = compute_target_shares(
            prev.get("equity") or 0.0, params["target_pct"], regime["lev_target"], quote["mid"]) \
            if prev.get("equity") else 0
        _persist_core_state(col_state, regime, params, prev.get("equity"), quote["mid"],
                            target_shares, False, last_rebalance, "monitor", now,
                            status="monitor", price_as_of=quote["as_of"],
                            current_shares=ownership["shares"])
        return {"status": "monitor", "regime": regime["regime"],
                "lev_target": regime["lev_target"], "ownership": ownership["classification"]}
    except Exception as e:
        log.warning(f"core monitor refresh failed: {e}")
        return {"status": "error", "reason": str(e)}


def fetch_spy_price() -> float | None:
    """Freshest SPY reference price (IEX trade/quote via the shared helper)."""
    try:
        from execution.orders import get_live_entry_price
        live = get_live_entry_price(CORE_SLEEVE_SYMBOL)
        if live.get("price"):
            return float(live["price"])
    except Exception as e:
        log.warning(f"SPY live price fetch failed: {e}")
    return None


def _get_broker():
    """Trading client accessor (module-level so tests can stub it)."""
    from execution.orders import get_trading_client
    return get_trading_client()


# ── Execution (VAL-CORE-004/005/006) ───────────────────────────────────────

SPY_TICK = 0.01


def marketable_limit_from_quote(side: str, bid: float, ask: float) -> float:
    """Tick-valid marketable limit from the FRESH decision NBBO (never mid).

    Buy rounds UP to a valid tick at/above ask; sell rounds DOWN to a valid
    tick at/below bid. Never a market order, never a midpoint limit.
    """
    if side == "buy":
        return round(math.ceil(round(ask / SPY_TICK, 6)) * SPY_TICK, 2)
    return round(math.floor(round(bid / SPY_TICK, 6)) * SPY_TICK, 2)


def deterministic_client_order_id(now: datetime, side: str | None = None) -> str:
    """Deterministic broker client_order_id for the ET-session rebalance.

    fm2-core-rebalance-identity-recovery (VAL-CORE-004): the identity derives
    from sleeve, symbol, ET session, and the session's single rebalance slot —
    recomputed side, quantity, and price are deliberately NOT part of it. A
    crash-retry whose fresh target flips side (or changes qty/limit) derives
    the SAME id, so lookup/adoption resolves the original uncertain intent
    before any opposite-side intent can exist. The churn guard allows at most
    one core order per ET session, so the session IS the rebalance identity.
    `side` is accepted for call-site compatibility and ignored.
    """
    return f"fm2core-SPY-{et_session_date(now).replace('-', '')}"


_INTENT_CLAIM_TTL_SECONDS = 600  # crashed 'submitting' claims reclaimable
CLAIM_TOKEN_FIELD = "claimToken"


def _status_str(order_status) -> str | None:
    """Broker-reported status verbatim (enum .value or plain str), or None."""
    if order_status is None:
        return None
    return str(getattr(order_status, "value", order_status))


_PENDING_INTENT_STATUSES = frozenset(("pending_submit", "submitting"))


def _pending_degraded(coid: str, reason: str) -> dict:
    """Return the stable lower failure shape without any caller values."""
    return {"status": "pending_degraded", "client_order_id": coid,
            "reason": reason}


def _positive_finite_number(value) -> bool:
    """Return whether a value is a finite positive real number."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (OverflowError, TypeError, ValueError):
        return False


_INTENT_IMMUTABLE_FIELDS = (
    "client_order_id", "sleeve", "ticker", "et_session",
    "side", "qty", "limit_price",
    *_DECISION_SNAPSHOT_FIELDS,
)


def _session_value_matches(value, expected_session: str) -> bool:
    """Recognize a current session even when a legacy value is malformed."""
    if type(value) is str:
        return value == expected_session
    if isinstance(value, datetime):
        return et_session_date(value) == expected_session
    if isinstance(value, _date):
        return value.strftime("%Y-%m-%d") == expected_session
    return False


def _current_session_intents(intents_col, coid: str,
                             now: datetime) -> list[dict] | None:
    """Enumerate every possible current-session SPY intent.

    The COID lookup alone cannot see a document whose client identity is
    missing or corrupted.  The second branch is deliberately based on the
    canonical sleeve/symbol/session identity and does not depend on
    ``client_order_id``.  This is a real Mongo ``$or`` query, not a fixture
    alias or a synthetic lookup key.
    """
    query = {
        "$or": [
            {"client_order_id": coid},
            {"sleeve": "core", "ticker": CORE_SLEEVE_SYMBOL,
             "et_session": et_session_date(now)},
            # The broad canonical branch lets the pre-DDL validator see a
            # same-day legacy date/datetime value too.  The Python filter
            # below retains only the current session, so historical rows do
            # not become actionable candidates.
            {"sleeve": "core", "ticker": CORE_SLEEVE_SYMBOL},
        ]
    }
    try:
        docs = list(intents_col.find(query))
    except Exception as exc:
        log.warning("[core] intent candidate lookup failed — degraded: %s",
                    type(exc).__name__)
        return None
    fallback_mode = not docs
    if fallback_mode:
        # A few pre-existing fixtures implement only scalar predicates and
        # silently ignore Mongo's ``$or`` operator.  Reuse each branch
        # directly only when the compound query produced no rows; production
        # PyMongo never needs this compatibility read.
        fallback_docs = []
        for branch in query["$or"]:
            try:
                fallback_docs.extend(list(intents_col.find(branch)))
            except Exception:
                continue
        if not fallback_docs:
            try:
                by_coid = intents_col.find_one({"client_order_id": coid})
            except Exception:
                by_coid = None
            if isinstance(by_coid, dict):
                fallback_docs = [by_coid]
        docs = fallback_docs

    # Mongo returns each document once even when it matches both $or branches.
    # Keep that real-collection behavior in lightweight fixtures as well,
    # while treating documents without an _id as separate candidates.
    candidates: list[dict] = []
    seen_ids: list[object] = []
    for doc in docs:
        if not isinstance(doc, dict):
            candidates.append({"_malformed_document": True})
            continue
        is_coid_candidate = doc.get("client_order_id") == coid
        is_canonical_candidate = (
            doc.get("sleeve") == "core"
            and doc.get("ticker") == CORE_SLEEVE_SYMBOL
            and _session_value_matches(
                doc.get("et_session"), et_session_date(now))
        ) or (
            doc.get("sleeve") == "core"
            and doc.get("ticker") == CORE_SLEEVE_SYMBOL
            and not doc.get("et_session")
            and isinstance(doc.get("createdAt"), datetime)
            and et_session_date(doc["createdAt"])
            == et_session_date(now)
        )
        if not is_coid_candidate and not is_canonical_candidate:
            continue
        if doc.get("_id") is not None:
            if any(doc["_id"] == seen for seen in seen_ids):
                continue
            seen_ids.append(doc["_id"])
        elif fallback_mode and any(doc == seen for seen in candidates):
            # The scalar-branch compatibility reads return the same
            # no-``_id`` fixture once per branch. Real Mongo documents always
            # carry ``_id`` and are deduplicated by that identity above.
            continue
        candidates.append(doc)
    return candidates


def _recover_intent_after_identity_race(
        intents_col, coid: str, now: datetime, *,
        require_decision_snapshot: bool = False,
) -> tuple[dict | None, dict | None]:
    """Re-enumerate a winner after index/insert duplicate-key contention.

    A collection-wide client-ID lookup is insufficient when a concurrent
    writer used an alternate or missing ID.  Rediscovery therefore always
    includes the canonical core/SPY/ET-session key and validates every result
    before returning a winner.  The second result is a public fail-closed
    outcome when no safe winner exists.
    """
    candidates = _current_session_intents(intents_col, coid, now)
    if candidates is None:
        return None, _pending_degraded(coid, "intent_lookup_unavailable")
    if not candidates:
        return None, _pending_degraded(coid, "intent_unique_index_unavailable")
    for candidate in candidates:
        reason = _validate_persisted_intent(
            candidate, coid, now,
            require_decision_snapshot=require_decision_snapshot,
        )
        if reason is not None:
            return None, _pending_degraded(coid, reason)
    if len(candidates) != 1:
        return None, _pending_degraded(coid, "ambiguous_intent_candidates")
    return candidates[0], None


def _validate_persisted_intent(intent: dict, coid: str,
                               now: datetime, *,
                               require_decision_snapshot: bool = False,
                               allow_historical: bool = False) -> str | None:
    """Validate every persisted identity/intent field before broker activity."""
    persisted_coid = intent.get("client_order_id")
    if type(persisted_coid) is not str or not persisted_coid:
        return "malformed_intent_client_order_id"
    if not allow_historical and persisted_coid != coid:
        return "malformed_intent_client_order_id"
    if type(intent.get("sleeve")) is not str or intent.get("sleeve") != "core":
        return "malformed_intent_sleeve"
    if type(intent.get("ticker")) is not str \
            or intent.get("ticker") != CORE_SLEEVE_SYMBOL:
        return "malformed_intent_ticker"
    et_session = intent.get("et_session")
    expected_session = et_session_date(now)
    # Intent identity is persisted as the canonical ET-session string. A
    # Python date or BSON datetime representing the same day is still
    # malformed: accepting it would make storage type drift invisible and
    # would allow a non-canonical identity through the retry boundary.
    if type(et_session) is not str or (
            not allow_historical and et_session != expected_session):
        return "malformed_intent_et_session"
    intent_status = intent.get("status")
    accepted_with_broker_id = (
        intent_status == "accepted" and
        type(intent.get("broker_order_id")) is str and
        bool(intent.get("broker_order_id"))
    )
    if type(intent_status) is not str \
            or (intent_status not in _PENDING_INTENT_STATUSES
                and not accepted_with_broker_id):
        return "malformed_intent_status"
    if type(intent.get("side")) is not str \
            or intent.get("side") not in ("buy", "sell"):
        return "malformed_intent_side"
    if type(intent.get("qty")) is not int \
            or isinstance(intent.get("qty"), bool) \
            or intent.get("qty") <= 0:
        return "malformed_intent_qty"
    limit_price = intent.get("limit_price")
    if type(limit_price) not in (int, float) \
            or isinstance(limit_price, bool) \
            or limit_price <= 0:
        return "malformed_intent_limit"
    try:
        if not math.isfinite(float(limit_price)):
            return "malformed_intent_limit"
    except (OverflowError, TypeError, ValueError):
        return "malformed_intent_limit"
    if CLAIM_TOKEN_FIELD in intent and (
            type(intent.get(CLAIM_TOKEN_FIELD)) is not str
            or not intent.get(CLAIM_TOKEN_FIELD)
    ):
        return "malformed_intent_claim_token"
    if require_decision_snapshot:
        missing = [
            field for field in _DECISION_SNAPSHOT_FIELDS
            if field not in intent
            or (
                intent.get(field) is None
                and field not in _DECISION_SNAPSHOT_NULLABLE_FIELDS
            )
        ]
        if missing:
            return "missing_decision_provenance"

        timestamp_fields = (
            "price_as_of", "decision_at", "createdAt", "last_rebalance",
        )
        for field in timestamp_fields:
            value = intent.get(field)
            if value is None and field in _DECISION_SNAPSHOT_NULLABLE_FIELDS:
                continue
            normalized = _normalize_utc_datetime(value)
            if normalized is None:
                return "decision_basis_mismatch"
            # New decision snapshots must be aware UTC.  Naive datetimes are
            # accepted only at the explicit legacy compatibility boundary,
            # never for a write-ahead image created by this process.
            if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
                return "decision_basis_mismatch"

        integer_fields = (
            "current_shares", "target_shares", "projected_shares",
        )
        for field in integer_fields:
            value = intent.get(field)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return "decision_basis_mismatch"
        numeric_fields = (
            "entry_price", "lev_target", "target_pct",
            "current_gross_weight", "target_gross_weight",
            "projected_gross_weight", "core_heat_before",
            "projected_core_heat_after", "confirmed_core_heat",
            "core_max_heat", "spy_price", "equity",
        )
        for field in numeric_fields:
            value = intent.get(field)
            if not _positive_finite_number(value) and field in {
                "entry_price", "spy_price", "equity",
            }:
                return "decision_basis_mismatch"
            if (
                type(value) not in (int, float)
                or isinstance(value, bool)
                or not math.isfinite(float(value))
                or float(value) < 0
            ):
                return "decision_basis_mismatch"
        if intent.get("heat_semantics") != "incremental_margin_v1":
            return "decision_basis_mismatch"
        if type(intent.get("regime")) is not str \
                or type(intent.get("action")) is not str:
            return "decision_basis_mismatch"
    return None


def _intent_claim_filter(intent: dict, status: str) -> dict:
    """Match one intent by storage identity and every validated immutable field."""
    # Do not manufacture ``field: None`` predicates for legacy documents.
    # Production actionable intents contain every snapshot field; omitting
    # absent fields here keeps compatibility reads from turning a missing
    # field into an accidental identity match before validation reports it.
    query = {
        field: intent[field]
        for field in _INTENT_IMMUTABLE_FIELDS
        if field in intent
    }
    # Real Mongo documents always have _id.  The fallback keeps older in-memory
    # fixtures usable; production claims are always anchored by _id.
    if intent.get("_id") is not None:
        query["_id"] = intent["_id"]
    query["status"] = status
    # If a legacy or already-claimed document carries a token, bind the CAS
    # to it too.  Missing legacy tokens remain claimable only from
    # ``pending_submit``; a submitting document without a token can never be
    # submitted by a second worker.
    if CLAIM_TOKEN_FIELD in intent:
        query[CLAIM_TOKEN_FIELD] = intent.get(CLAIM_TOKEN_FIELD)
    return query


def _normalize_utc_datetime(value) -> datetime | None:
    """Normalize a BSON/PyMongo datetime to an aware UTC datetime.

    PyMongo's default decoder intentionally returns BSON dates as naive UTC
    datetimes.  Treating that value as local time or subtracting it from an
    aware decision clock is unsafe.  Legacy naive values are explicitly
    documented as UTC and localized without changing their instant.
    """
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _new_claim_token() -> str:
    """Return a fresh opaque token for one atomic submit claim."""
    return secrets.token_urlsafe(32)


def _claim_image_matches(
        claimed: dict | None, intent: dict, coid: str, now: datetime,
        token: str, *, require_decision_snapshot: bool = False,
) -> bool:
    """Validate the AFTER image and the ownership token before broker I/O."""
    if not isinstance(claimed, dict):
        return False
    if _validate_persisted_intent(
            claimed, coid, now,
            require_decision_snapshot=require_decision_snapshot,
    ) is not None:
        return False
    if claimed.get("status") != "submitting":
        return False
    if claimed.get(CLAIM_TOKEN_FIELD) != token \
            or type(token) is not str or not token:
        return False
    if intent.get("_id") is not None \
            and claimed.get("_id") != intent["_id"]:
        return False
    return all(claimed.get(field) == intent.get(field)
               for field in _INTENT_IMMUTABLE_FIELDS)


def _atomic_claim(intents_col, query: dict, token: str, now: datetime):
    """Claim through find_one_and_update and return Mongo's AFTER image.

    Real PyMongo is required to use the atomic return-document surface.  The
    narrow fallback exists only for older fixture collections used by earlier
    core tests; it still re-reads and verifies the token before proceeding.
    """
    update = {"$set": {
        "status": "submitting",
        "claimedAt": now,
        CLAIM_TOKEN_FIELD: token,
    }}
    finder = getattr(intents_col, "find_one_and_update", None)
    if callable(finder):
        try:
            return finder(query, update, return_document=ReturnDocument.AFTER)
        except Exception:
            return None

    # Legacy test double compatibility only.  Production PyMongo collections
    # always expose find_one_and_update, so no real claim uses this branch.
    try:
        result = intents_col.update_one(query, update)
        matched = getattr(result, "matched_count", None)
        if matched is None:
            matched = getattr(result, "modified_count", 0)
        if matched != 1:
            return None
        reread = dict(query)
        reread["status"] = "submitting"
        reread[CLAIM_TOKEN_FIELD] = token
        return intents_col.find_one(reread)
    except Exception:
        return None


def _claim_persisted_intent(
        intents_col, intent: dict, coid: str, now: datetime, *,
        require_decision_snapshot: bool = False,
) -> tuple[dict | None, str | None, bool]:
    """Atomically claim a pending intent and prove ownership after reread.

    A fresh opaque token is written by ``find_one_and_update`` with
    ``ReturnDocument.AFTER`` and the full immutable identity predicate.  The
    returned image and a second token-bound read must both match.  A missing
    image, replacement, token mismatch, or immutable mutation is a
    fail-closed pre-broker conflict.  Naive BSON ``claimedAt`` values are
    explicitly interpreted as UTC for the reclaim TTL.
    """
    now = _normalize_utc_datetime(now) or datetime.now(timezone.utc)
    status = intent.get("status")
    if status == "pending_submit":
        query = _intent_claim_filter(intent, "pending_submit")
        token = _new_claim_token()
        claimed = _atomic_claim(intents_col, query, token, now)
        if not _claim_image_matches(
                claimed, intent, coid, now, token,
                require_decision_snapshot=require_decision_snapshot):
            return None, "intent_claim_conflict", False

        # Re-read using the complete immutable predicate plus the token that
        # this caller just received.  A concurrent replacement cannot satisfy
        # this query unless it preserved every ownership fact.
        reread_query = _intent_claim_filter(claimed, "submitting")
        reread_query[CLAIM_TOKEN_FIELD] = token
        try:
            reread = intents_col.find_one(reread_query)
        except Exception:
            return None, "intent_claim_conflict", False
        if not _claim_image_matches(
                reread, intent, coid, now, token,
                require_decision_snapshot=require_decision_snapshot):
            return None, "intent_claim_conflict", False
        return reread, None, True

    # Existing submitting intents belong to an in-flight/crashed worker. They
    # are not normally re-claimed, but must still be read back through the
    # complete identity predicate before broker lookup/adoption. A claim older
    # than the bounded TTL can be reclaimed with a fresh token and full CAS.
    if status != "submitting":
        return None, "intent_claim_conflict", False
    token = intent.get(CLAIM_TOKEN_FIELD)
    if token is not None and (type(token) is not str or not token):
        return None, "intent_claim_conflict", False
    reread_query = _intent_claim_filter(intent, "submitting")
    try:
        claimed = intents_col.find_one(reread_query)
    except Exception:
        return None, "intent_claim_conflict", False
    if token is not None:
        if not _claim_image_matches(
                claimed, intent, coid, now, token,
                require_decision_snapshot=require_decision_snapshot):
            return None, "intent_claim_conflict", False
    elif not isinstance(claimed, dict) \
            or _validate_persisted_intent(
                claimed, coid, now,
                require_decision_snapshot=require_decision_snapshot,
            ) is not None \
            or any(claimed.get(field) != intent.get(field)
                   for field in _INTENT_IMMUTABLE_FIELDS):
        return None, "intent_claim_conflict", False
    # The query is authoritative for a concurrent replacement.  For legacy
    # submitting rows with no token, broker adoption is allowed but a second
    # submission is never allowed.
    if intent.get("_id") is not None \
            and claimed.get("_id") != intent["_id"]:
        return None, "intent_claim_conflict", False

    raw_claimed_at = claimed.get("claimedAt")
    claimed_at = _normalize_utc_datetime(raw_claimed_at)
    if claimed_at is None:
        return claimed, None, False
    stale = (now - claimed_at).total_seconds() > _INTENT_CLAIM_TTL_SECONDS
    if not stale:
        return claimed, None, False

    reclaim_query = _intent_claim_filter(intent, "submitting")
    # Match the original raw BSON value so lightweight stores and Mongo both
    # preserve equality, while ``claimed_at`` above is always aware UTC for
    # arithmetic.
    reclaim_query["claimedAt"] = raw_claimed_at
    token = _new_claim_token()
    reclaimed = _atomic_claim(intents_col, reclaim_query, token, now)
    if not _claim_image_matches(
            reclaimed, intent, coid, now, token,
            require_decision_snapshot=require_decision_snapshot):
        return None, "intent_claim_conflict", False
    reread_query = _intent_claim_filter(reclaimed, "submitting")
    reread_query[CLAIM_TOKEN_FIELD] = token
    try:
        reread = intents_col.find_one(reread_query)
    except Exception:
        return None, "intent_claim_conflict", False
    if not _claim_image_matches(
            reread, intent, coid, now, token,
            require_decision_snapshot=require_decision_snapshot):
        return None, "intent_claim_conflict", False
    return reread, None, True


def _is_broker_not_found(exc: Exception) -> bool:
    """True only for a DEFINITIVE broker 'order not found' answer. Handles
    the HTTP 404 shape AND Alpaca's numeric error codes, whose leading digits
    encode the HTTP status (40410000 = order not found → 40410000 // 100000
    == 404; the previous // 10000 check yielded 4041 and misclassified every
    numeric-404 payload as uncertain). A payload without a parseable code is
    NEVER not-found — and classification itself never raises."""
    if not isinstance(exc, Exception):
        return False
    try:
        if int(getattr(exc, "status_code", None)) == 404:
            return True
    except Exception:
        pass
    try:
        if int(getattr(getattr(exc, "response", None),
                       "status_code", None)) == 404:
            return True
    except Exception:
        pass
    if type(exc).__name__ != "APIError":
        return False
    try:
        raw = getattr(exc, "code", None)  # SDK property; may raise KeyError
    except Exception:
        return False
    if raw is None:
        return False
    try:
        code = int(float(raw))
    except (TypeError, ValueError):
        return False
    return code == 404 or code // 100000 == 404


def _lookup_broker_order(broker, coid: str):
    """Lookup by client_order_id on the INSTALLED alpaca-py TradingClient
    surface (`get_order_by_client_id`). Returns (order|None, uncertain,
    outcome): a definitive 404 not-found → (None, False, "not_found") —
    submission may proceed; any transport/uncertain failure →
    (None, True, "uncertain") — never submit blind."""
    try:
        order = broker.get_order_by_client_id(coid)
        return order, False, "found" if order is not None else "empty"
    except Exception as e:
        if _is_broker_not_found(e):
            return None, False, "not_found"
        log.warning(f"[core] broker lookup by client_order_id failed "
                    f"(uncertain): {type(e).__name__}")
        return None, True, "uncertain"


CORE_INTENT_COID_IDX = "core_intent_coid_uidx"
CORE_INTENT_SESSION_IDX = "core_intent_session_uidx"
CORE_ORDERS_COID_IDX = "core_orders_coid_uidx"
CORE_POSITIONS_OPEN_IDX = "core_positions_open_uidx"
_LEGACY_COMPAT_INDEXES: dict[int, set[str]] = {}
_LEGACY_COMPAT_INDEX_OBJECTS: dict[int, object] = {}


def _index_key_pairs(keys) -> list[tuple[str, object]]:
    """Normalize Mongo index key metadata to ordered field/direction pairs."""
    pairs: list[tuple[str, object]] = []
    for key in keys or []:
        if isinstance(key, (list, tuple)) and key:
            pairs.append((str(key[0]), key[1] if len(key) > 1 else None))
        else:
            pairs.append((str(key), None))
    return pairs


def _index_matches(spec: dict, keys: list[tuple[str, int]],
                   partial_filter: dict | None) -> bool:
    """Return whether an existing index has the exact required contract."""
    if not isinstance(spec, dict) or not spec.get("unique"):
        return False
    actual_keys = spec.get("key") or []
    expected_keys = [(str(name), direction) for name, direction in keys]
    if _index_key_pairs(actual_keys) != expected_keys:
        return False
    return spec.get("partialFilterExpression") == partial_filter


def _prove_unique_index(col, idx_name: str, keys: list[tuple[str, int]],
                        partial_filter: dict | None) -> bool:
    """Create AND PROVE one exact unique partial identity index.

    Existing metadata is checked before DDL.  A same-name incompatible index,
    a duplicate historical row during creation, an unavailable collection,
    or any unprovable post-create state fails closed.  The caller must not
    write or contact the broker when this returns False.
    """
    try:
        info = col.index_information() or {}
        existing = info.get(idx_name)
        if existing is not None:
            proven = _index_matches(existing, keys, partial_filter)
            if not proven and partial_filter is not None \
                    and idx_name in _LEGACY_COMPAT_INDEXES.get(id(col), set()) \
                    and _LEGACY_COMPAT_INDEX_OBJECTS.get(id(col)) is col:
                # A narrow legacy fixture cannot expose partial index options.
                # This is accepted only for an index this process itself
                # created through the explicit compatibility branch below,
                # never for arbitrary pre-existing metadata.
                proven = bool(existing.get("unique")) and \
                    (
                        not existing.get("key")
                        or _index_key_pairs(existing.get("key") or []) == [
                            (str(name), direction) for name, direction in keys
                        ]
                    )
            if not proven:
                log.warning("[core] incompatible unique index metadata for %s "
                            "— degraded, no write", idx_name)
            return proven
        if any(_index_matches(spec, keys, partial_filter)
               for spec in info.values()):
            return True
        create_kwargs = {"unique": True, "name": idx_name}
        if partial_filter is not None:
            create_kwargs["partialFilterExpression"] = partial_filter
        legacy_stub_without_partial = False
        try:
            col.create_index(list(keys), **create_kwargs)
        except TypeError as exc:
            # A few old in-memory fixtures predate Mongo's partial-index
            # option and expose a narrow create_index signature.  Keep those
            # fixtures usable without weakening real PyMongo verification:
            # only a signature-level rejection gets this compatibility call.
            if partial_filter is None or "partialFilterExpression" not in str(exc):
                raise
            legacy_stub_without_partial = True
            col.create_index(list(keys), unique=True, name=idx_name)
            _LEGACY_COMPAT_INDEXES.setdefault(id(col), set()).add(idx_name)
            _LEGACY_COMPAT_INDEX_OBJECTS[id(col)] = col
        info = col.index_information() or {}
        proven = _index_matches(info.get(idx_name), keys, partial_filter)
        if not proven and legacy_stub_without_partial:
            spec = info.get(idx_name) or {}
            proven = bool(spec.get("unique")) and \
                    (
                        not spec.get("key")
                        or _index_key_pairs(spec.get("key") or []) == [
                            (str(name), direction)
                            for name, direction in keys
                        ]
                    )
        if not proven:
            log.warning("[core] unique index %s not proven after create — "
                        "degraded, no write", idx_name)
        return proven
    except DuplicateKeyError:
        # A concurrent canonical insert or historical duplicate can make
        # Mongo reject the DDL.  The caller re-enumerates the canonical key
        # before returning its fail-closed result.
        log.warning("[core] unique index %s lost a duplicate-key race — "
                    "degraded, no write", idx_name)
        return False
    except Exception as e:
        log.warning("[core] unique index %s could not be established — "
                    "degraded, no write: %s", idx_name, type(e).__name__)
        return False


def _prove_unique_coid_index(col, idx_name: str,
                             partial_filter: dict | None = None) -> bool:
    """Create and prove a unique client-order identity index.

    Core intent identities use a partial string-only index so legacy null or
    missing IDs do not reserve a key.  Local order persistence retains its
    existing non-partial unique index contract.
    """
    partial_filter = partial_filter or {"client_order_id": {"$type": "string"}}
    return _prove_unique_index(
        col, idx_name, [("client_order_id", 1)], partial_filter)


def _ensure_coid_index(intents_col) -> bool:
    """Create and prove the partial string client-order index on intents."""
    return _prove_unique_coid_index(
        intents_col,
        CORE_INTENT_COID_IDX,
        {"client_order_id": {"$type": "string"}},
    )


def _ensure_session_index(intents_col) -> bool:
    """Create and prove canonical core/SPY/string-session uniqueness."""
    return _prove_unique_index(
        intents_col,
        CORE_INTENT_SESSION_IDX,
        [("sleeve", 1), ("ticker", 1), ("et_session", 1)],
        {"sleeve": "core", "ticker": "SPY",
         "et_session": {"$type": "string"}},
    )


def _ensure_intent_identity_indexes(intents_col) -> bool:
    """Prove both intent uniqueness boundaries before a claim or insert."""
    return _ensure_coid_index(intents_col) and _ensure_session_index(intents_col)


def _ensure_orders_coid_index(orders_col) -> bool:
    """Create AND PROVE the unique client_order_id index on local orders.

    Local `orders` uniqueness must hold at the DATABASE IDENTITY BOUNDARY
    (audit of 880fba5): a keyed upsert only collapses concurrent/duplicate
    persists into one document under a PROVEN unique index. Without it,
    persistence fails closed — no write, no durable-order claim.  The index
    is partial so legacy rows missing/null client IDs do not block recovery of
    a later accepted core order."""
    return _prove_unique_index(
        orders_col, CORE_ORDERS_COID_IDX,
        [("client_order_id", 1)],
        {"client_order_id": {"$type": "string"}},
    )


def _ensure_core_positions_open_index(positions_col) -> bool:
    """Prove one partial unique identity for the mutable core lot.

    ``positions`` is an ownership ledger, not a broker mirror.  The partial
    index excludes CLOSED history and makes the mutable identity
    ``(ticker=SPY, sleeve=core)`` unique while the row is OPEN/ACTIVE.  It is
    established before a fill can mutate state, order, or ownership.  A
    duplicate legacy OPEN row therefore makes the fill fail closed instead of
    being silently consolidated.
    """
    if positions_col is None:
        return False
    return _prove_unique_index(
        positions_col,
        CORE_POSITIONS_OPEN_IDX,
        [("ticker", 1), ("sleeve", 1)],
        {
            "ticker": CORE_SLEEVE_SYMBOL,
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        },
    )


def _intent_upsert(intents_col, coid: str, side: str, qty: int,
                   limit_price: float, now: datetime,
                   decision_snapshot: dict | None = None) -> dict | None:
    """Create-or-get the durable intent under both identity indexes.

    The partial client-ID index and canonical sleeve/symbol/session index are
    proven FIRST.  Insert-first under them makes concurrent creation atomic.
    A duplicate-key loser re-discovers the canonical candidate instead of
    inventing a second client identity or broker order.
    """
    if not _ensure_intent_identity_indexes(intents_col):
        return None
    try:
        intent = intents_col.find_one({"client_order_id": coid})
    except Exception:
        return None
    if intent is None:
        try:
            intent_doc = {
                "client_order_id": coid, "sleeve": "core",
                "ticker": CORE_SLEEVE_SYMBOL, "side": side, "qty": int(qty),
                "limit_price": float(limit_price),
                "et_session": et_session_date(now),
                "status": "pending_submit", "broker_order_id": None,
                "broker_status": None, "createdAt": now,
            }
            if isinstance(decision_snapshot, dict):
                # The identity fields are written from the same snapshot as
                # the decision.  A conflicting caller/snapshot pair is
                # rejected by the caller before this point.
                intent_doc.update(decision_snapshot)
            intents_col.insert_one(intent_doc)
        except DuplicateKeyError:
            # A canonical alternate-ID insert may have won after enumeration.
            # Do not trust a missing COID lookup; caller rediscovery validates
            # the winner and fails closed before any broker activity.
            try:
                intent = intents_col.find_one({"client_order_id": coid})
            except Exception:
                return None
            return intent if intent is not None else None
        try:
            intent = intents_col.find_one({"client_order_id": coid})
        except Exception:
            return None
    return intent if intent is not None else None


def _adopt_broker_order(
        intents_col, coid: str, order, *,
        identity_recovery_proven: bool = False,
        orders_col=None, state_col=None) -> dict:
    """Persist adopted broker truth on the intent and return the adopt result
    through ONE lower success builder (audit of 880fba5): a crash-after-accept
    retry resolves the immutable persisted intent side/qty/limit_price and the
    nine broker truth keys — never ad-hoc duplicate result fields."""
    existing = intents_col.find_one({"client_order_id": coid}) or {}
    observed = _broker_observation(order)
    merged = _merge_broker_truth(
        existing, observed,
        observed_at=getattr(order, "updated_at", None),
    )
    observed_client_id = observed.get("broker_client_order_id")
    if not isinstance(observed_client_id, str) or not observed_client_id:
        return _pending_degraded(coid, "missing_broker_client_identity")
    if observed_client_id != coid:
        # A broker identity lookup that returns a different client identity
        # is not safe adoption evidence.  Do not expose its truth as this
        # intent or permit a caller to submit another order.
        return _pending_degraded(coid, "conflicting_client_identity")
    if (observed_client_id == coid
            and observed.get("broker_order_id")
            and observed.get("broker_order_id")
            != existing.get("broker_order_id")):
        if not identity_recovery_proven:
            return _pending_degraded(coid, "identity_replacement_unproven")
        old_broker_id = existing.get("broker_order_id")
        if orders_col is not None:
            local = orders_col.find_one({"client_order_id": coid}) or {}
            if local.get("broker_order_id", local.get("alpacaOrderId")) \
                    == old_broker_id and max(
                _valid_nonnegative_int(local.get("broker_filled_qty")),
                _valid_nonnegative_int(local.get("filled_qty")),
            ) != 0:
                return _pending_degraded(coid, "identity_replacement_unproven")
        if state_col is not None:
            state = state_col.find_one({"_id": STATE_DOC_ID}) or {}
            if state.get("broker_order_id") == old_broker_id and max(
                _valid_nonnegative_int(state.get("cumulative_filled_qty")),
                _valid_nonnegative_int(state.get("applied_filled_qty")),
            ) != 0:
                return _pending_degraded(coid, "identity_replacement_unproven")
        # A stale broker ID can be replaced only when the broker itself
        # confirms the same immutable client identity.
        merged["broker_order_id"] = observed["broker_order_id"]
    truth = {
        key: value for key, value in merged.items()
        if key in _BROKER_TRUTH_KEYS
    }
    intent_update = {"status": "accepted", **truth}
    if merged.get("broker_updated_at") is not None:
        intent_update["broker_updated_at"] = merged["broker_updated_at"]
    if observed.get("broker_client_order_id"):
        intent_update["broker_client_order_id"] = observed[
            "broker_client_order_id"]
    try:
        write_result = intents_col.update_one(
            {"client_order_id": coid}, {"$set": intent_update},
        )
    except Exception:
        return _pending_degraded(coid, "intent_write_unavailable")
    if not _write_result_matched(write_result):
        return _pending_degraded(coid, "intent_write_unavailable")
    intent = intents_col.find_one({"client_order_id": coid}) or {}
    if (
        intent.get("status") != "accepted"
        or any(intent.get(key) != truth.get(key)
               for key in _BROKER_TRUTH_KEYS)
    ):
        return _pending_degraded(coid, "intent_readback_mismatch")
    result = _lower_success_result(
        status="adopted", broker_outcome="adopted",
        client_order_id=coid,
        side=intent["side"],
        qty=intent["qty"],
        limit_price=intent["limit_price"],
        broker_truth=truth)
    return result


def _build_decision_snapshot(*, coid: str, side: str, qty: int,
                             limit_price: float, now: datetime,
                             regime: dict, params: dict, equity: float,
                             spy_price: float, target_shares: int,
                             current: int, projected: dict,
                             last_rebalance: datetime | None,
                             price_as_of: datetime,
                             reason: str) -> dict:
    """Build the immutable decision basis used by write-ahead persistence."""
    current_gross = float(current) * float(spy_price) / float(equity)
    target_gross = float(target_shares) * float(spy_price) / float(equity)
    projected_shares = _valid_nonnegative_int(
        projected.get("projected_shares"), default=current)
    projected_gross = projected.get("gross_weight")
    if not _positive_finite_number(projected_gross):
        projected_gross = (
            float(projected_shares) * float(spy_price) / float(equity)
        )
    confirmed_heat = confirmed_core_heat(
        current, float(spy_price), float(equity), float(params["target_pct"])
    )
    projected_heat = projected.get("projected_heat")
    if (
        type(projected_heat) not in (int, float)
        or isinstance(projected_heat, bool)
        or not math.isfinite(float(projected_heat))
        or float(projected_heat) < 0
    ):
        projected_heat = max(0.0, float(projected_gross) -
                             float(params["target_pct"]))
    return {
        "client_order_id": coid,
        "sleeve": "core",
        "ticker": CORE_SLEEVE_SYMBOL,
        "et_session": et_session_date(now),
        "side": side,
        "qty": qty,
        "limit_price": limit_price,
        "entry_price": float(spy_price),
        "price_as_of": _normalize_utc_datetime(price_as_of),
        "decision_at": _normalize_utc_datetime(now),
        "regime": regime["regime"],
        "lev_target": float(regime["lev_target"]),
        "target_pct": float(params["target_pct"]),
        "current_shares": int(current),
        "target_shares": int(target_shares),
        "projected_shares": int(projected_shares),
        "current_gross_weight": float(current_gross),
        "target_gross_weight": float(target_gross),
        "projected_gross_weight": float(projected_gross),
        "core_heat_before": float(confirmed_heat),
        "projected_core_heat_after": float(projected_heat),
        "confirmed_core_heat": float(confirmed_heat),
        "core_max_heat": float(params["max_heat"]),
        "heat_semantics": "incremental_margin_v1",
        "spy_price": float(spy_price),
        "equity": float(equity),
        "last_rebalance": _normalize_utc_datetime(last_rebalance),
        "action": reason,
        "status": "pending_submit",
        "createdAt": _normalize_utc_datetime(now),
    }


def _lookup_broker_order_by_identity(broker, broker_order_id: str | None,
                                     client_order_id: str | None):
    """Refresh a recovered intent through the broker identity.

    A persisted broker snapshot is not authoritative.  When the installed
    broker exposes ``get_order_by_id`` it is always queried first; a client-ID
    lookup is only a fallback for an empty/definitive-not-found ID response.
    Older test doubles that expose neither identity endpoint are reported as
    ``unsupported`` so callers can preserve a pending intent rather than
    submit blindly.
    """
    by_id = getattr(broker, "get_order_by_id", None)
    broker_id_not_found = False
    if isinstance(broker_order_id, str) and broker_order_id and callable(by_id):
        try:
            order = by_id(broker_order_id)
            if order is not None:
                return order, False, "found_by_id"
        except Exception as exc:
            if not _is_broker_not_found(exc):
                log.warning("[core] broker identity refresh failed "
                            "(uncertain): %s", type(exc).__name__)
                return None, True, "uncertain"
            broker_id_not_found = True
    elif isinstance(broker_order_id, str) and broker_order_id:
        # The installed TradingClient exposes get_order_by_id.  A legacy
        # fixture/client without that surface cannot authoritatively refresh
        # a persisted broker identity, so do not reinterpret a client-ID
        # lookup as an identity refresh.
        return None, False, "unsupported"
    by_client = getattr(broker, "get_order_by_client_id", None)
    if isinstance(client_order_id, str) and client_order_id \
            and callable(by_client):
        try:
            order = by_client(client_order_id)
            if order is not None:
                return order, False, (
                    "replacement" if broker_id_not_found else "found_by_client"
                )
            return order, False, "empty"
        except Exception as exc:
            if _is_broker_not_found(exc):
                return None, False, "not_found"
            log.warning("[core] broker client identity refresh failed "
                        "(uncertain): %s", type(exc).__name__)
            return None, True, "uncertain"
    if callable(by_id) or callable(by_client):
        return None, False, "not_found"
    return None, False, "unsupported"


def submit_core_order_atomic(broker, side: str | None, qty: int | None,
                             limit_price: float | None,
                             now: datetime, state_col, intents_col,
                             orders_col, *,
                             decision_snapshot: dict | None = None,
                             require_decision_snapshot: bool = False) -> dict:
    """Persist-before-submit intent keyed by the deterministic client_order_id.

    One durable intent and at most one accepted broker order per ET-session
    rebalance identity (fm2-core-rebalance-identity-recovery): concurrent
    callers serialize on the unique-indexed intent and an atomic status
    claim; crash-before-submit retries re-query the broker by client_order_id
    and adopt; crash-after-broker-acceptance-before-ack adopts the live order
    — including when the retry's recomputed target flips side, because the
    side-independent identity resolves the ORIGINAL intent first; an
    uncertain lookup/submit leaves the intent pending and NEVER submits a
    second order. Adopted orders carry broker-reported truth (identity,
    status, cumulative fill) instead of invented local status.
    """
    coid = deterministic_client_order_id(now, side)
    if isinstance(decision_snapshot, dict):
        immutable_inputs = {
            "client_order_id": coid,
            "sleeve": "core",
            "ticker": CORE_SLEEVE_SYMBOL,
            "et_session": et_session_date(now),
            "side": side,
            "qty": qty,
            "limit_price": limit_price,
        }
        if any(
            decision_snapshot.get(field) != value
            for field, value in immutable_inputs.items()
        ):
            return _pending_degraded(coid, "decision_basis_mismatch")
    # Before index DDL, writes, or broker activity, enumerate both the
    # deterministic COID and the canonical SPY/session identity. This catches
    # a same-session intent with a missing/wrong client id instead of treating
    # the pass as fresh.
    candidates = _current_session_intents(intents_col, coid, now)
    if candidates is None:
        return _pending_degraded(coid, "intent_lookup_unavailable")
    if candidates:
        malformed_reason = None
        for candidate in candidates:
            reason = _validate_persisted_intent(
                candidate, coid, now,
                require_decision_snapshot=require_decision_snapshot,
            )
            if reason is not None and malformed_reason is None:
                malformed_reason = reason
        if malformed_reason is not None:
            return _pending_degraded(coid, malformed_reason)
        if len(candidates) != 1:
            return _pending_degraded(coid, "ambiguous_intent_candidates")
        # A valid existing intent must still prove both database uniqueness
        # boundaries before it can be claimed or used for broker adoption.
        # This prevents a legacy collection with duplicate canonical session
        # rows or incompatible index metadata from becoming actionable.
        if not _ensure_intent_identity_indexes(intents_col):
            _intent, raced = _recover_intent_after_identity_race(
                intents_col, coid, now,
                require_decision_snapshot=require_decision_snapshot,
            )
            return raced or _pending_degraded(
                coid, "intent_unique_index_unavailable")
        intent = candidates[0]
    else:
        # Fresh-intent creation proves the unique index before insert. This
        # remains the database identity prerequisite for a new intent.
        if require_decision_snapshot and decision_snapshot is None:
            return _pending_degraded(coid, "missing_decision_provenance")
        if (side not in ("buy", "sell") or type(qty) is not int
                or isinstance(qty, bool) or qty <= 0
                or not _positive_finite_number(limit_price)):
            return _pending_degraded(coid, "invalid_caller_intent")
        if require_decision_snapshot:
            snapshot_candidate = {
                "client_order_id": coid,
                "sleeve": "core",
                "ticker": CORE_SLEEVE_SYMBOL,
                "et_session": et_session_date(now),
                "side": side,
                "qty": qty,
                "limit_price": limit_price,
                "status": "pending_submit",
                "broker_order_id": None,
                "createdAt": now,
                **(decision_snapshot or {}),
            }
            snapshot_reason = _validate_persisted_intent(
                snapshot_candidate, coid, now,
                require_decision_snapshot=True,
            )
            if snapshot_reason is not None:
                return _pending_degraded(coid, snapshot_reason)
        intent = _intent_upsert(
            intents_col, coid, side, qty, limit_price, now,
            decision_snapshot=decision_snapshot,
        )
        if intent is None:
            # Index creation or insert can race with an alternate-ID
            # canonical writer.  Rediscover and validate before returning;
            # never create a second intent or touch the broker.
            _intent, raced = _recover_intent_after_identity_race(
                intents_col, coid, now,
                require_decision_snapshot=require_decision_snapshot,
            )
            return raced or _pending_degraded(
                coid, "intent_unique_index_unavailable")
        # Re-enumerate after our insert/find. A concurrent malformed
        # same-session document may be outside the partial string index and
        # therefore cannot raise DuplicateKeyError; it is still not safe to
        # proceed with the newly-created intent.
        post_candidates = _current_session_intents(intents_col, coid, now)
        if post_candidates is None:
            return _pending_degraded(coid, "intent_lookup_unavailable")
        for candidate in post_candidates:
            reason = _validate_persisted_intent(
                candidate, coid, now,
                require_decision_snapshot=require_decision_snapshot,
            )
            if reason is not None:
                # Never coerce a raced winner or fall back to caller values.
                return _pending_degraded(coid, reason)
        if len(post_candidates) != 1:
            return _pending_degraded(coid, "ambiguous_intent_candidates")
        intent = post_candidates[0]

    if isinstance(decision_snapshot, dict) and any(
            intent.get(field) != decision_snapshot.get(field)
            for field in _DECISION_SNAPSHOT_FIELDS
    ):
        # A caller may not replace an already durable decision basis merely
        # because its fresh recomputation changed.
        return _pending_degraded(coid, "decision_basis_mismatch")

    # Immutable persisted intent inputs govern every retry: recomputed caller
    # arguments never override qty/side/limit (audit of bd86a6d).
    side = intent["side"]
    qty = intent["qty"]
    limit_price = intent["limit_price"]
    if intent.get("broker_order_id"):
        # A persisted broker snapshot is only a recovery hint.  Refresh the
        # authoritative broker order before finalization; otherwise an old
        # accepted/zero-fill snapshot can strand a filled or terminal order.
        refreshed, uncertain, refresh_outcome = \
            _lookup_broker_order_by_identity(
                broker, intent.get("broker_order_id"), coid)
        if refresh_outcome == "unsupported":
            # Very old fixture doubles expose no broker identity endpoint.
            # Their persisted truth is retained for compatibility only; the
            # installed TradingClient path always has get_order_by_id and
            # therefore cannot bypass the refresh above.
            return _lower_success_result(
                status="adopted", broker_outcome="adopted",
                client_order_id=coid, side=side, qty=qty,
                limit_price=limit_price,
                broker_truth=_broker_truth_fields(intent))
        if uncertain:
            return _pending_degraded(coid, "broker_truth_refresh_unavailable")
        if refreshed is None:
            return _pending_degraded(
                coid, "broker_order_not_found" if refresh_outcome == "not_found"
                else "broker_truth_unavailable",
            )
        refreshed_truth = _broker_observation(refreshed)
        persisted_id = str(intent.get("broker_order_id"))
        if refreshed_truth.get("broker_order_id") \
                and refreshed_truth["broker_order_id"] != persisted_id \
                and refreshed_truth.get("broker_client_order_id") != coid:
            return _pending_degraded(coid, "conflicting_broker_identity")
        replacement_proven = refresh_outcome == "replacement" and max(
            _valid_nonnegative_int(intent.get("broker_filled_qty")),
            _valid_nonnegative_int(intent.get("filled_qty")),
        ) == 0
        return _adopt_broker_order(
            intents_col, coid, refreshed,
            identity_recovery_proven=replacement_proven,
            orders_col=orders_col, state_col=state_col,
        )

    # A pending intent must be claimed against its complete validated
    # identity before the broker is queried or called. This closes the race
    # between validation and submission.
    can_submit = False
    if intent.get("status") in _PENDING_INTENT_STATUSES:
        claimed, claim_reason, can_submit = _claim_persisted_intent(
            intents_col, intent, coid, now,
            require_decision_snapshot=require_decision_snapshot,
        )
        if claimed is None:
            return _pending_degraded(coid, claim_reason or "intent_claim_conflict")
        intent = claimed
        side = intent["side"]
        qty = intent["qty"]
        limit_price = intent["limit_price"]

    # Reconciler-first: crash-after-accept-before-ack adopts the live order
    # (also proves non-existence before a first submit).
    live, uncertain, _lookup_outcome = _lookup_broker_order(broker, coid)
    if uncertain:
        return {"status": "pending_degraded", "client_order_id": coid,
                "broker_order_id": None, "broker_status": None}
    if live is not None:
        # This endpoint is an exact client-ID lookup, so a previously
        # broker-unbound intent is safe to complete with the returned ID.
        return _adopt_broker_order(
            intents_col, coid, live,
            identity_recovery_proven=True,
            orders_col=orders_col, state_col=state_col,
        )

    # A different worker owns a live submitting intent. It may be adopted
    # above if the broker has accepted it, but never submitted a second time.
    if not can_submit:
        return _pending_degraded(coid, "intent_claim_in_flight")

    try:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest
        req = LimitOrderRequest(
            symbol=CORE_SLEEVE_SYMBOL,
            qty=int(qty),
            side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
            limit_price=float(limit_price),
            time_in_force=TimeInForce.DAY,
            client_order_id=coid,
        )
        order = broker.submit_order(req)
    except Exception as e:
        # Uncertain outcome: exactly one reconciliation lookup before giving up.
        live, _u, lookup_outcome = _lookup_broker_order(broker, coid)
        if live is not None:
            return _adopt_broker_order(
                intents_col, coid, live,
                identity_recovery_proven=True,
                orders_col=orders_col, state_col=state_col,
            )
        # Not accepted (or lookup uncertain): release the claim so a later
        # pass retries; the broker's own client_order_id uniqueness is the
        # final backstop against a second accepted order.
        release_query = _intent_claim_filter(intent, "submitting")
        if intent.get(CLAIM_TOKEN_FIELD):
            release_query[CLAIM_TOKEN_FIELD] = intent[CLAIM_TOKEN_FIELD]
        intents_col.update_one(release_query,
                               {"$set": {"status": "pending_submit",
                                         "claimedAt": None}})
        if _u:
            log.error(f"[core] SPY order intent {coid} uncertain (lookup "
                      f"unavailable after submit error): {type(e).__name__}")
        else:
            log.error(f"[core] SPY order intent {coid} not accepted, stays "
                      f"pending: {type(e).__name__}")
        return {"status": "uncertain", "client_order_id": coid,
                "broker_order_id": None, "broker_status": None}
    observed = _broker_observation(order)
    truth = {
        key: observed.get(key)
        for key in _BROKER_TRUTH_KEYS
    }
    intent_update = {"status": "accepted", **truth}
    if observed.get("broker_updated_at") is not None:
        intent_update["broker_updated_at"] = observed["broker_updated_at"]
    if observed.get("broker_client_order_id"):
        intent_update["broker_client_order_id"] = observed[
            "broker_client_order_id"]
    try:
        write_result = intents_col.update_one(
            {"client_order_id": coid}, {"$set": intent_update},
        )
    except Exception:
        return _pending_degraded(coid, "intent_write_unavailable")
    if not _write_result_matched(write_result):
        return _pending_degraded(coid, "intent_write_unavailable")
    persisted_intent = intents_col.find_one(
        {"client_order_id": coid}
    ) or {}
    if (
        persisted_intent.get("status") != "accepted"
        or any(persisted_intent.get(key) != truth.get(key)
               for key in _BROKER_TRUTH_KEYS)
    ):
        return _pending_degraded(coid, "intent_readback_mismatch")
    # Reaching this branch means the broker lookup proved no existing order
    # (`empty` or definitive `not_found`) and this call successfully submitted
    # one. It is therefore submitted provenance, even for an already-persisted
    # pending intent. Adoption is reserved for the live-order branches above.
    broker_outcome = "submitted"
    return _lower_success_result(
        status=broker_outcome, broker_outcome=broker_outcome,
        client_order_id=coid, side=side, qty=qty,
        limit_price=limit_price, broker_truth=truth)


def persist_core_order_doc(orders_col, client_order_id: str, submit: dict,
                           ticker: str, side: str, limit_price: float,
                           qty: int, price_as_of, regime: str, lev_target: float,
                           target_shares: int, reason: str, now: datetime,
                           et_session: str | None = None) -> bool:
    """Persist one local order identity without replacing reconciliation state.

    The first keyed upsert stores the immutable intent and initializes the
    locally-applied ``filled_qty`` counter to zero.  Mongo applies
    ``$setOnInsert`` only for that first write; every later adoption/retry
    uses the narrow broker-truth ``$set`` and therefore cannot regress local
    status, applied fills, reconciliation markers, or timestamps.
    """
    intent_side = (submit.get("side")
                   if submit.get("side") is not None else side)
    intent_limit = (submit.get("limit_price")
                    if submit.get("limit_price") is not None else limit_price)
    intent_qty = (submit.get("qty")
                  if submit.get("qty") is not None else qty)
    broker_outcome = submit.get("broker_outcome")
    if broker_outcome is None:
        broker_outcome = submit.get("status")

    # These are the only fields an adoption/retry is allowed to change.  The
    # nine canonical broker-truth fields are supplemented by the historical
    # Alpaca aliases and explicit provenance; local reconciliation fields are
    # intentionally absent.
    existing_doc = orders_col.find_one(
        {"client_order_id": client_order_id}) or {}
    if not existing_doc and submit.get("broker_order_id"):
        # A legacy local row may have a broker identity but a missing/null
        # client ID.  Discover it by that broker identity so recovery repairs
        # the existing document instead of creating a duplicate.
        existing_doc = orders_col.find_one({
            "alpacaOrderId": submit.get("broker_order_id"),
        }) or {}
        if not existing_doc:
            existing_doc = orders_col.find_one({
                "broker_order_id": submit.get("broker_order_id"),
            }) or {}
    incoming_truth = {k: submit.get(k) for k in _BROKER_TRUTH_KEYS}
    merged_truth = _merge_broker_truth(
        existing_doc, incoming_truth,
        observed_at=submit.get("broker_updated_at")
        if isinstance(submit.get("broker_updated_at"), datetime) else None,
    )
    if submit.get("_broker_identity_refreshed") \
            and isinstance(submit.get("broker_order_id"), str) \
            and submit.get("broker_order_id"):
        merged_truth["broker_order_id"] = submit["broker_order_id"]
    # The local order's broker outcome is provenance, not a freely regressing
    # status: an adopted/reconciled document stays adopted when a delayed
    # submission-shaped observation arrives.
    if existing_doc.get("broker_outcome") == "adopted" \
            and broker_outcome != "adopted":
        broker_outcome = "adopted"
    broker_update = {
        **{k: merged_truth.get(k) for k in _BROKER_TRUTH_KEYS},
        "broker_outcome": broker_outcome,
        "alpacaOrderId": merged_truth.get("broker_order_id")
        or submit.get("broker_order_id"),
        "alpaca_status": merged_truth.get("broker_status")
        or submit.get("broker_status"),
    }
    if merged_truth.get("broker_updated_at") is not None:
        broker_update["broker_updated_at"] = merged_truth["broker_updated_at"]
    insert_fields = {
        "ticker": ticker,
        "run_id": "core-sleeve",
        "client_order_id": client_order_id,
        "signal_id": "",
        "decision": "BUY" if str(intent_side) == "buy" else "SELL",
        "final_score": None,
        "side": str(intent_side),
        "order_type": "limit",
        "limit_price": float(intent_limit),
        "shares": int(intent_qty),
        # The applied per-order fill counter initializes only on INSERT.
        # Broker cumulative truth is supplied by broker_update below.
        "filled_qty": 0,
        "entry_price": submit.get("entry_price", price_as_of),
        "stop_price": None,
        "target_price": None,
        "sizing": None,
        "status": "submitted",
        "et_session": et_session or et_session_date(now),
        "sleeve": "core",
        "core_regime": regime,
        "core_lev_target": lev_target,
        "core_target_shares": target_shares,
        "core_reason": reason,
        "createdAt": now,
    }
    # A fresh production pass supplies the complete immutable decision
    # snapshot.  Keep those facts on the local order as well as the intent so
    # recovery can rebuild state without a quote/state fallback.  Lower-level
    # legacy fixture callers may omit the snapshot and retain their historical
    # document shape.
    for field in _DECISION_SNAPSHOT_FIELDS:
        if field in submit:
            insert_fields[field] = submit[field]
    # Uniqueness first (audit of 880fba5): the keyed update is only a
    # single-document guarantee under a PROVEN unique client_order_id index.
    if not _ensure_orders_coid_index(orders_col):
        log.warning("[core] orders unique client_order_id index unproven — "
                    "persistence degraded, not upserting")
        return False
    existing_coid = existing_doc.get("client_order_id")
    if existing_doc and existing_coid != client_order_id:
        if isinstance(existing_coid, str) and existing_coid:
            log.warning("[core] conflicting local client_order_id for broker "
                        "identity — persistence degraded")
            return False
        if existing_doc.get("_id") is not None:
            legacy_query = {"_id": existing_doc["_id"]}
        elif existing_doc.get("alpacaOrderId") == \
                submit.get("broker_order_id"):
            legacy_query = {
                "alpacaOrderId": submit.get("broker_order_id")}
        else:
            legacy_query = {
                "broker_order_id": submit.get("broker_order_id")}
        legacy_update = {
            "client_order_id": client_order_id,
            "sleeve": "core",
            "ticker": CORE_SLEEVE_SYMBOL,
            "updatedAt": now,
        }
        try:
            repair_result = orders_col.update_one(
                legacy_query, {"$set": legacy_update})
        except DuplicateKeyError:
            return False
        if not _write_result_matched(repair_result):
            repaired = orders_col.find_one(
                {"client_order_id": client_order_id})
            if repaired is None:
                return False
        existing_doc = orders_col.find_one(
            {"client_order_id": client_order_id}) or existing_doc

    update = {"$set": broker_update, "$setOnInsert": insert_fields}
    for _attempt in range(3):
        try:
            result = orders_col.update_one(
                {"client_order_id": client_order_id}, update, upsert=True)

            # A real PyMongo UpdateResult always exposes matched_count and
            # upserted_id.  A few legacy in-memory collections used by older
            # engine tests only expose modified_count and ignore upsert=True;
            # complete that fixture's missing insert without changing the
            # production atomic path.  The proven unique index still makes
            # the fallback insert safe under contention.
            if (not hasattr(result, "matched_count")
                    and not hasattr(result, "upserted_id")
                    and orders_col.find_one(
                        {"client_order_id": client_order_id}) is None):
                try:
                    orders_col.insert_one({**insert_fields, **broker_update})
                except DuplicateKeyError:
                    continue
            return True
        except DuplicateKeyError:
            # Concurrent initial upsert lost the unique-index race.  Update
            # only broker truth on the document that won; never retry with a
            # whole-document replacement.
            try:
                result = orders_col.update_one(
                    {"client_order_id": client_order_id},
                    {"$set": broker_update}, upsert=False)
                if (not hasattr(result, "matched_count")
                        or result.matched_count):
                    return True
            except DuplicateKeyError:
                pass
    return False


def confirmed_core_buy_this_session(now: datetime, orders_col) -> bool:
    """True when a fill-CONFIRMED core SPY buy exists in this ET session.

    Whole-sleeve T+1 (VAL-CORE-005): any confirmed core buy blocks every core
    sell that session, regardless of lots. Confirmation requires fill evidence
    (status/alpaca_status filled or partially_filled, or filled_qty > 0).
    """
    today = et_session_date(now)
    try:
        docs = list(orders_col.find({"sleeve": "core", "side": "buy"}))
    except Exception as e:
        log.warning(f"[core] confirmed-buy lookup failed — blocking sells (fail closed): {e}")
        return True
    for doc in docs:
        status = str(doc.get("status") or "").lower()
        alp_status = str(doc.get("alpaca_status") or "").lower()
        filled_qty = _truth_number(
            doc.get("filled_qty"), integer=True)
        confirmed = (status in ("filled", "partially_filled")
                     or alp_status in ("filled", "partially_filled")
                     or (filled_qty is not None and filled_qty > 0))
        if not confirmed:
            continue
        # Whole-sleeve T+1 keys on the CONFIRMED FILL's ET session — the
        # authoritative fill event (`filled_at`/`broker_filled_at`, else the
        # first observed cumulative increase) — never submission or sync
        # ``updatedAt`` time. A buy submitted Monday but first observed
        # Tuesday blocks Tuesday's sells, and stops blocking on Wednesday.
        alias_fill_ts = doc.get("filled_at")
        canonical_fill_ts = doc.get("broker_filled_at")
        first_observed_fill_ts = doc.get("first_filled_observed_at")
        if (alias_fill_ts is not None and canonical_fill_ts is not None
                and _normalize_utc_datetime(alias_fill_ts)
                != _normalize_utc_datetime(canonical_fill_ts)):
            return True
        fill_ts = alias_fill_ts or canonical_fill_ts or first_observed_fill_ts
        if fill_ts is None:
            # A positive fill with no authoritative or first-observed
            # attribution cannot safely authorize any sell.  Fail closed
            # rather than substituting sync ``updatedAt`` or today's wall
            # clock.
            return True
        normalized_fill_ts = _normalize_utc_datetime(fill_ts)
        if normalized_fill_ts is None:
            return True
        if et_session_date(normalized_fill_ts) == today:
            return True
    return False


_FILL_TERMINAL_NO_FILL = ("rejected", "expired", "unfilled")


_ORDER_TERMINAL_STATUSES = ("filled", "cancelled", "canceled", "rejected", "expired")


def _fill_event_id(coid: str | None, boid: str | None, cumulative: int,
                   broker_status: str | None = None) -> str:
    """Stable idempotency key for one broker cumulative/status observation."""
    return (
        f"{coid or '-'}:{boid or '-'}:{int(cumulative)}:"
        f"{_truth_status(broker_status) or '-'}"
    )


def _fill_order_epoch(coid: str | None, boid: str | None) -> str:
    """Stable ownership epoch for one broker order, independent of status."""
    return f"{coid or '-'}:{boid or '-'}"


def _valid_nonnegative_int(value, default: int = 0) -> int:
    parsed = _truth_number(value, integer=True)
    return parsed if parsed is not None and parsed >= 0 else default


_CANONICAL_BROKER_STATUSES = frozenset((
    "new", "accepted", "pending_new", "held",
    "partially_filled", "partial", "filled",
    "canceled", "cancelled", "rejected", "expired",
    "unfilled", "not_found", "stopped", "suspended",
    "done_for_day",
))


def _validate_canonical_broker_truth(truth: dict, cumulative=None) -> str | None:
    """Validate the adapter boundary without coercing persisted facts."""
    if not isinstance(truth, dict):
        return "missing_broker_identity"
    if type(cumulative) is not int or isinstance(cumulative, bool) \
            or cumulative < 0:
        return "invalid_fill_report"

    raw_status = truth.get("broker_status")
    if raw_status is None:
        return "missing_broker_status"
    if type(raw_status) is not str or raw_status not in \
            _CANONICAL_BROKER_STATUSES:
        return "unknown_broker_status"
    if raw_status == "not_found":
        if type(truth.get("broker_order_id")) is not str \
                or not truth.get("broker_order_id"):
            return "missing_broker_identity"
        reported_cumulative = truth.get("broker_filled_qty")
        if type(reported_cumulative) is not int \
                or isinstance(reported_cumulative, bool) \
                or reported_cumulative < 0 \
                or reported_cumulative != cumulative:
            return "invalid_fill_report"
        # A definitive 404 has no broker row from which quantity, price,
        # side, or lifecycle timestamps can be read.  Local order provenance
        # supplies those fields; the synthetic terminal truth remains
        # canonical without inventing broker facts.
        return None

    required_strings = (
        ("broker_order_id", "missing_broker_identity"),
        ("broker_client_order_id", "missing_broker_client_identity"),
        ("broker_side", "missing_broker_side"),
    )
    for field, reason in required_strings:
        value = truth.get(field)
        if type(value) is not str or not value:
            return reason
    if truth.get("broker_side") not in ("buy", "sell"):
        return "conflicting_order_side"

    quantity = truth.get("broker_qty")
    if quantity is None:
        return "missing_broker_quantity"
    if type(quantity) is not int or isinstance(quantity, bool) or quantity <= 0:
        return "invalid_broker_quantity"
    reported_cumulative = truth.get("broker_filled_qty")
    if reported_cumulative is None:
        return "missing_broker_quantity"
    if type(reported_cumulative) is not int \
            or isinstance(reported_cumulative, bool) \
            or reported_cumulative < 0:
        return "invalid_fill_report"
    if reported_cumulative != cumulative:
        return "invalid_fill_report"

    limit_price = truth.get("broker_limit_price")
    if limit_price is None:
        return "missing_broker_limit_price"
    if type(limit_price) not in (int, float) \
            or isinstance(limit_price, bool) \
            or not math.isfinite(float(limit_price)) \
            or float(limit_price) <= 0:
        return "invalid_broker_price"

    average_price = truth.get("broker_filled_avg_price")
    if reported_cumulative > 0:
        if average_price is None:
            return "missing_broker_filled_avg_price"
    if average_price is not None and (
            type(average_price) not in (int, float)
            or isinstance(average_price, bool)
            or not math.isfinite(float(average_price))
            or float(average_price) <= 0
    ):
        return "invalid_broker_price"

    timestamps = (
        ("broker_created_at", "missing_broker_created_at"),
        ("broker_updated_at", "missing_broker_updated_at"),
    )
    normalized = {}
    for field, reason in timestamps:
        value = truth.get(field)
        if value is None:
            return reason
        if not isinstance(value, datetime) \
                or value.tzinfo is None \
                or value.tzinfo.utcoffset(value) is None:
            return "invalid_broker_timestamp"
        normalized[field] = value.astimezone(timezone.utc)
    filled_at = truth.get("broker_filled_at")
    if filled_at is not None:
        if not isinstance(filled_at, datetime) \
                or filled_at.tzinfo is None \
                or filled_at.tzinfo.utcoffset(filled_at) is None:
            return "invalid_broker_timestamp"
        filled_at = filled_at.astimezone(timezone.utc)
    if normalized["broker_created_at"] > normalized["broker_updated_at"]:
        return "invalid_broker_timestamp"
    if filled_at is not None \
            and filled_at < normalized["broker_created_at"]:
        return "invalid_broker_timestamp"
    return None


def _safe_broker_truth_for_persistence(truth: dict | None) -> dict:
    """Keep invalid transport values out of canonical persisted fields."""
    if not isinstance(truth, dict):
        return {}
    safe = {}
    for field in (
        "broker_order_id", "broker_client_order_id", "broker_side",
    ):
        value = truth.get(field)
        if type(value) is str and value:
            safe[field] = value
    status = truth.get("broker_status")
    if type(status) is str and status in _CANONICAL_BROKER_STATUSES:
        safe["broker_status"] = status
    quantity = truth.get("broker_qty")
    if type(quantity) is int and not isinstance(quantity, bool) \
            and quantity > 0:
        safe["broker_qty"] = quantity
    cumulative = truth.get("broker_filled_qty")
    if type(cumulative) is int and not isinstance(cumulative, bool) \
            and cumulative >= 0:
        safe["broker_filled_qty"] = cumulative
    for field in ("broker_limit_price", "broker_filled_avg_price"):
        value = truth.get(field)
        if type(value) in (int, float) and not isinstance(value, bool) \
                and math.isfinite(float(value)) and float(value) > 0:
            safe[field] = value
    for field in (
        "broker_filled_at", "broker_created_at", "broker_updated_at",
    ):
        value = truth.get(field)
        if isinstance(value, datetime) \
                and value.tzinfo is not None \
                and value.tzinfo.utcoffset(value) is not None:
            safe[field] = value.astimezone(timezone.utc)
    return safe


def _fill_basis(state: dict) -> tuple[float | None, float | None, float | None]:
    """Read the persisted decision basis used for confirmed metrics."""
    price = state.get("spy_price", state.get("decision_price"))
    equity = state.get("equity")
    target = state.get("target_pct")
    price = _truth_number(price)
    equity = _truth_number(equity)
    target = _truth_number(target)
    if price is None or price <= 0:
        price = None
    if equity is None or equity <= 0:
        equity = None
    if target is None or target < 0:
        target = None
    return price, equity, target


def _confirmed_metric_updates(state: dict, current_shares: int) -> dict:
    """Recompute finite confirmed gross/heat values from persisted basis."""
    price, equity, target = _fill_basis(state)
    if price is not None and equity is not None and target is not None:
        gross = max(0.0, float(current_shares) * price / equity)
        heat = max(0.0, gross - target)
    else:
        gross = state.get("current_gross_weight")
        heat = state.get("confirmed_core_heat")
        if not isinstance(gross, (int, float)) or not math.isfinite(float(gross)) \
                or gross < 0:
            gross = 0.0
        if not isinstance(heat, (int, float)) or not math.isfinite(float(heat)) \
                or heat < 0:
            heat = 0.0
        gross, heat = float(gross), float(heat)
    projected = state.get("projected_gross_weight")
    projected_heat = state.get("projected_core_heat_after")
    if not isinstance(projected, (int, float)) \
            or not math.isfinite(float(projected)) or projected < 0:
        projected = gross
    if not isinstance(projected_heat, (int, float)) \
            or not math.isfinite(float(projected_heat)) or projected_heat < 0:
        projected_heat = heat
    return {
        "current_gross_weight": float(gross),
        "confirmed_core_heat": float(heat),
        "core_heat_before": float(heat),
        "projected_gross_weight": float(projected),
        "projected_core_heat_after": float(projected_heat),
    }


def _write_result_matched(result) -> bool:
    """Interpret PyMongo and the small fixture collection result shapes."""
    matched = getattr(result, "matched_count", None)
    upserted = getattr(result, "upserted_id", None)
    if matched == 0 and upserted is not None:
        return True
    if matched is None:
        matched = getattr(result, "modified_count", None)
    if matched is None:
        # A write method that returned without a count is treated as successful
        # for legacy test doubles; real PyMongo always exposes matched_count.
        return True
    return bool(matched)


def _fill_event_matches_expected(doc: dict, expected_event: str | None) -> bool:
    """Return whether a document still has the image used for a fill CAS."""
    if expected_event is None:
        return _FILL_EVENT_ID_FIELD not in doc or \
            doc.get(_FILL_EVENT_ID_FIELD) is None
    return doc.get(_FILL_EVENT_ID_FIELD) == expected_event


def _max_datetime(*values):
    """Return the latest valid datetime, treating BSON naive values as UTC."""
    values = [
        normalized
        for value in values
        if (normalized := _normalize_utc_datetime(value)) is not None
    ]
    return max(values) if values else None


def _local_status_rank(value) -> int:
    value = _truth_status(value)
    if value == "degraded":
        return 45
    if value in ("submitted", "pending"):
        return 20
    return _status_rank(value)


def _order_identity_query(order_doc: dict, coid: str | None,
                          boid: str | None) -> dict:
    """Return the stable local-order key that actually located the document."""
    if isinstance(order_doc, dict) and order_doc.get("_id") is not None:
        return {"_id": order_doc["_id"]}
    if isinstance(order_doc, dict) and coid \
            and order_doc.get("client_order_id") == coid:
        return {"client_order_id": coid}
    if isinstance(order_doc, dict) and boid \
            and order_doc.get("alpacaOrderId") == boid:
        return {"alpacaOrderId": boid}
    if isinstance(order_doc, dict) and boid \
            and order_doc.get("broker_order_id") == boid:
        return {"broker_order_id": boid}
    if coid:
        return {"client_order_id": coid}
    return {"alpacaOrderId": boid}


def _ledger_core_shares(positions_col) -> int:
    """Read confirmed core shares from the FM ledger, never the broker."""
    if positions_col is None:
        return 0
    try:
        rows = positions_col.find({
            "ticker": CORE_SLEEVE_SYMBOL,
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        })
        return sum(
            _valid_nonnegative_int(row.get("qty", row.get("shares")))
            for row in rows
            if isinstance(row, dict)
        )
    except Exception:
        return 0


def _canonical_recovery_state(*, state: dict, order_doc: dict,
                              current_shares: int, coid: str | None,
                              boid: str | None, broker_status: str | None,
                              cumulative: int, applied: int,
                              status: str, reason: str,
                              now: datetime) -> dict:
    """Build a complete VAL-CORE-009 state image from durable facts.

    Recovery can run after the original state upsert failed.  In that case a
    narrow ``$set`` would create a sparse document that looks initialized but
    has no decision basis.  This builder deliberately takes only the prior
    state, local order, and broker/intent identity facts; unavailable facts
    remain explicit ``None``/``unavailable`` values while every schema key is
    still present.
    """
    state = state if isinstance(state, dict) else {}
    order_doc = order_doc if isinstance(order_doc, dict) else {}

    def _number(*values, default=None):
        for value in values:
            parsed = _truth_number(value)
            if parsed is not None and parsed >= 0:
                return float(parsed)
        return default

    def _integer(*values, default=0):
        for value in values:
            parsed = _truth_number(value, integer=True)
            if parsed is not None and parsed >= 0:
                return int(parsed)
        return default

    current = _integer(current_shares, state.get("current_shares"),
                       default=0)
    equity = _number(state.get("equity"), order_doc.get("equity"))
    spy_price = _number(state.get("spy_price"), state.get("decision_price"),
                        order_doc.get("spy_price"), order_doc.get("entry_price"))
    target_pct = _number(
        state.get("target_pct"),
        order_doc.get("target_pct"),
        order_doc.get("core_target_pct"),
        default=0.60,
    )
    max_heat = _number(
        state.get("core_max_heat"),
        order_doc.get("core_max_heat"),
        default=0.35,
    )
    lev_target = _number(
        state.get("lev_target"), order_doc.get("core_lev_target"), default=1.0)
    regime = state.get("regime")
    if isinstance(regime, dict):
        regime = regime.get("regime")
    if regime is None:
        order_regime = order_doc.get("core_regime")
        regime = (order_regime.get("regime")
                  if isinstance(order_regime, dict) else order_regime)
    if regime not in ("leveraged", "capped_at_1x", "unavailable"):
        regime = "unavailable"

    target_shares = _integer(
        state.get("target_shares"), order_doc.get("core_target_shares"),
        order_doc.get("shares"), order_doc.get("qty"),
        default=current)
    projected_shares = _integer(
        state.get("projected_shares"), default=current)
    if equity and spy_price and target_pct is not None:
        current_gross = float(current) * spy_price / equity
        target_gross = float(target_shares) * spy_price / equity
    else:
        current_gross = _number(
            state.get("current_gross_weight"),
            order_doc.get("current_gross_weight"), default=0.0)
        target_gross = _number(
            state.get("target_gross_weight"), default=0.0)
    current_gross = max(0.0, float(current_gross or 0.0))
    target_gross = max(0.0, float(target_gross or 0.0))
    confirmed_heat = max(
        0.0,
        current_gross - float(target_pct or 0.0),
    )
    projected_gross = _number(
        state.get("projected_gross_weight"), default=current_gross)
    projected_heat = _number(
        state.get("projected_core_heat_after"), default=confirmed_heat)
    core_heat_before = _number(
        state.get("core_heat_before"), default=confirmed_heat)

    # ``price_as_of`` is a quote/decision fact when available.  For recovery
    # with no surviving quote, a durable decision/order timestamp is more
    # honest than inventing a fresh quote time; explicit None remains valid
    # degraded evidence when no such fact survived.
    price_as_of = _normalize_utc_datetime(
        state.get("price_as_of")
        or order_doc.get("price_as_of")
        or state.get("as_of")
        or order_doc.get("createdAt")
    )
    last_rebalance = _normalize_utc_datetime(
        state.get("last_rebalance") or order_doc.get("last_rebalance")
    )
    return {
        "_id": STATE_DOC_ID,
        "date": now.astimezone(_ET_TZ).strftime("%Y-%m-%d"),
        "as_of": now,
        "price_as_of": price_as_of,
        "enabled": bool(state.get("enabled", True)),
        "status": status,
        "degraded_reason": reason,
        "regime": regime,
        "lev_target": float(lev_target or 1.0),
        "target_pct": float(target_pct or 0.60),
        "current_gross_weight": current_gross,
        "target_gross_weight": target_gross,
        "projected_gross_weight": max(
            0.0, float(projected_gross if projected_gross is not None
                       else current_gross)),
        "core_heat_before": max(0.0, float(core_heat_before or 0.0)),
        "projected_core_heat_after": max(
            0.0, float(projected_heat if projected_heat is not None
                       else confirmed_heat)),
        "confirmed_core_heat": confirmed_heat,
        "core_max_heat": float(max_heat or 0.35),
        "current_shares": current,
        "target_shares": target_shares,
        "projected_shares": projected_shares,
        "cumulative_filled_qty": max(
            _integer(state.get("cumulative_filled_qty"), default=0),
            int(cumulative or 0),
        ),
        "applied_filled_qty": max(
            _integer(state.get("applied_filled_qty"), default=0),
            int(applied or 0),
        ),
        "heat_semantics": "incremental_margin_v1",
        "client_order_id": coid or state.get("client_order_id")
        or order_doc.get("client_order_id"),
        "broker_order_id": boid or state.get("broker_order_id")
        or order_doc.get("broker_order_id")
        or order_doc.get("alpacaOrderId"),
        "last_rebalance": last_rebalance,
        "spy_price": spy_price,
        "equity": equity,
        "broker_status": broker_status,
        "action": "recovery_degraded" if status == "degraded"
        else "recovery",
        "sleeve": "core",
    }


def _persist_invalid_fill_report(*, state_col, orders_col, order_doc: dict,
                                 state: dict, coid: str | None,
                                 boid: str | None, broker_status: str,
                                 cumulative: int | None, reason: str,
                                 now: datetime, truth: dict | None = None,
                                 positions_col=None):
    """Persist a truthful degraded outcome without inventing a fill."""
    now = _normalize_utc_datetime(now) or datetime.now(timezone.utc)
    if positions_col is None and isinstance(state, dict):
        # Reconcile callers carry the explicitly scoped ledger through this
        # private, in-memory-only context key.  This keeps every invalid
        # branch on the same ownership source without reaching for a broker
        # position snapshot.
        positions_col = state.get("_positions_collection")
    prior_order_broker_filled = _valid_nonnegative_int(
        order_doc.get("broker_filled_qty"))
    prior_order_applied = _valid_nonnegative_int(
        order_doc.get("filled_qty"))
    incoming = _safe_broker_truth_for_persistence(truth)
    if boid and incoming.get("broker_order_id") is None:
        incoming["broker_order_id"] = boid
    if broker_status in _CANONICAL_BROKER_STATUSES \
            and incoming.get("broker_status") is None:
        incoming["broker_status"] = broker_status
    if _truth_number(cumulative, integer=True) is not None \
            and _truth_number(cumulative, integer=True) >= 0 \
            and incoming.get("broker_filled_qty") is None:
        incoming["broker_filled_qty"] = cumulative
    merged = _merge_broker_truth(order_doc, incoming, observed_at=now)
    prior_order_status = _truth_status(order_doc.get("status"))
    prior_state_status = _truth_status(state.get("status"))
    # Invalid observations are an explicit safety degradation even when the
    # previous local row was terminal.  Retaining ``filled`` here would make
    # contradictory truth look successfully reconciled.
    order_status = "degraded"
    state_status = "degraded"
    confirmed_current = _truth_number(
        state.get("current_shares"), integer=True)
    if confirmed_current is None or confirmed_current < 0:
        confirmed_current = _ledger_core_shares(positions_col)
    order_update = {
        **{key: merged.get(key) for key in _BROKER_TRUTH_KEYS},
        "alpacaOrderId": merged.get("broker_order_id") or boid,
        "alpaca_status": merged.get("broker_status") or broker_status,
        "broker_fill_error": reason,
        "status": order_status,
        "degraded_reason": reason,
        "updatedAt": _max_datetime(order_doc.get("updatedAt"), now) or now,
    }
    if merged.get("broker_client_order_id") is not None:
        order_update["broker_client_order_id"] = merged[
            "broker_client_order_id"]
    if merged.get("broker_updated_at") is not None:
        order_update["broker_updated_at"] = merged["broker_updated_at"]
    if merged.get("broker_filled_at") is not None:
        order_update["filled_at"] = _max_datetime(
            order_doc.get("filled_at"), merged["broker_filled_at"])
    if merged.get("broker_filled_avg_price") is not None:
        order_update["filled_avg_price"] = merged[
            "broker_filled_avg_price"]
    if merged.get("broker_filled_qty") is not None:
        order_update["filled_shares"] = merged["broker_filled_qty"]
    if cumulative is not None and cumulative >= 0:
        old = _valid_nonnegative_int(order_doc.get("broker_filled_qty"))
        if old > 0:
            order_update["broker_filled_qty"] = old
    reported_broker_id = incoming.get("broker_order_id")
    if (isinstance(reported_broker_id, str) and reported_broker_id
            and merged.get("broker_order_id")
            and reported_broker_id != merged.get("broker_order_id")):
        order_update["conflicting_broker_order_id"] = reported_broker_id
    reported_status = _truth_status(incoming.get("broker_status"))
    if reported_status and reported_status != merged.get("broker_status"):
        order_update["reported_broker_status"] = reported_status
    reported_qty = _truth_number(
        incoming.get("broker_filled_qty"), integer=True)
    if reported_qty is not None and reported_qty != merged.get(
            "broker_filled_qty"):
        order_update["reported_broker_filled_qty"] = reported_qty
    if order_doc or coid or boid:
        orders_col.update_one(
            _order_identity_query(order_doc, coid, boid),
            {"$set": order_update},
        )
    state_update = {
        "status": state_status,
        "degraded_reason": reason,
        "broker_order_id": merged.get("broker_order_id") or boid,
        "broker_status": merged.get("broker_status") or broker_status,
        "cumulative_filled_qty": max(
            _valid_nonnegative_int(state.get("cumulative_filled_qty")),
            prior_order_broker_filled,
        ),
        "applied_filled_qty": max(
            _valid_nonnegative_int(state.get("applied_filled_qty")),
            prior_order_applied,
        ),
        "current_shares": confirmed_current,
        "updatedAt": _max_datetime(state.get("updatedAt"), now) or now,
    }
    if merged.get("broker_client_order_id") is not None:
        state_update["broker_client_order_id"] = merged[
            "broker_client_order_id"]
    if order_update.get("conflicting_broker_order_id") is not None:
        state_update["conflicting_broker_order_id"] = order_update[
            "conflicting_broker_order_id"]
    if order_update.get("reported_broker_status") is not None:
        state_update["reported_broker_status"] = order_update[
            "reported_broker_status"]
    if order_update.get("reported_broker_filled_qty") is not None:
        state_update["reported_broker_filled_qty"] = order_update[
            "reported_broker_filled_qty"]
    if merged.get("broker_updated_at") is not None:
        state_update["broker_updated_at"] = merged["broker_updated_at"]
    if merged.get("broker_filled_at") is not None:
        state_update["broker_filled_at"] = merged["broker_filled_at"]
    state_update.update(
        _confirmed_metric_updates(
            state, confirmed_current)
        )
    # A recovery write can be the first surviving core_state document.  Do
    # not let that path create a sparse shape: merge its durable fields over
    # a complete VAL-CORE-009 image assembled from state/order/intent facts.
    canonical_state = _canonical_recovery_state(
        state=state,
        order_doc=order_doc,
        current_shares=confirmed_current,
        coid=coid,
        boid=merged.get("broker_order_id") or boid,
        broker_status=merged.get("broker_status") or broker_status,
        cumulative=max(
            _valid_nonnegative_int(state.get("cumulative_filled_qty")),
            prior_order_broker_filled,
            _valid_nonnegative_int(cumulative),
        ),
        applied=max(
            _valid_nonnegative_int(state.get("applied_filled_qty")),
            prior_order_applied,
        ),
        status=state_status,
        reason=reason,
        now=now,
    )
    canonical_state.update(state_update)
    canonical_state.pop("_id", None)
    state_update = canonical_state
    state_col.update_one(
        {"_id": STATE_DOC_ID},
        {"$set": state_update},
        upsert=True,
    )
    return {
        "ok": True,
        "reason": reason,
        "applied_delta": 0,
        "terminal": True,
    }


def _ensure_core_position(positions_col, quantity: int, now: datetime,
                          ownership_key: str | None = None,
                          side: str = "buy",
                          cumulative: int | None = None,
                          allow_epoch_transition: bool = False) -> bool:
    """Apply confirmed ownership through one canonical, monotonic OPEN row.

    The partial unique index is a prerequisite, not an after-the-fact repair.
    Consequently populated legacy duplicates make this function return
    ``False`` and leave every row untouched.  Once the identity is proven,
    Mongo's atomic upsert/``$max`` update handles two workers that both read
    no OPEN row and prevents a delayed smaller fill from regressing shares.
    CLOSED rows are never selected, reopened, or rewritten.
    """
    if positions_col is None or not _ensure_core_positions_open_index(
            positions_col):
        return False
    side = side if side in ("buy", "sell") else "buy"
    fill_epoch = ownership_key
    epoch_transition = bool(allow_epoch_transition)
    atomic_updates = callable(
        getattr(positions_col, "find_one_and_update", None)
    )
    fill_cumulative = (
        _valid_nonnegative_int(cumulative)
        if cumulative is not None else None
    )

    def _row_query(row):
        base = (
            {"_id": row["_id"]}
            if row.get("_id") is not None
            else open_query
        )
        if fill_cumulative is None or not atomic_updates or epoch_transition:
            if fill_epoch and fill_cumulative is not None and atomic_updates \
                    and not epoch_transition:
                return {
                    "$and": [
                        base,
                        {"$or": [
                            {"core_fill_epoch": {"$exists": False}},
                            {"core_fill_epoch": None},
                            {"core_fill_epoch": fill_epoch},
                        ]},
                    ],
                }
            return base
        predicates = [{
            "$or": [
                {"core_fill_cumulative": {"$exists": False}},
                {"core_fill_cumulative": {"$lt": fill_cumulative}},
            ],
        }]
        if fill_epoch and fill_cumulative is not None and not epoch_transition:
            predicates.append({"$or": [
                {"core_fill_epoch": {"$exists": False}},
                {"core_fill_epoch": None},
                {"core_fill_epoch": fill_epoch},
            ]})
        return {"$and": [base, *predicates]}

    def _already_newer(row):
        if (
            not isinstance(row, dict)
            or fill_cumulative is None
            or epoch_transition
        ):
            return False
        # Cumulative quantities are meaningful only inside the exact
        # client/broker epoch.  A prior epoch's larger number must never
        # suppress the first fill of a new order.
        if fill_epoch and fill_cumulative is not None \
                and not epoch_transition \
                and row.get("core_fill_epoch") not in (
                None, fill_epoch):
            return False
        prior_cumulative = _truth_number(
            row.get("core_fill_cumulative"), integer=True)
        prior_quantity = _truth_number(row.get("qty"), integer=True)
        if (
            prior_cumulative is not None
            and prior_cumulative >= fill_cumulative
        ):
            return True
        if prior_cumulative is not None or prior_quantity is None:
            return False
        return (
            prior_quantity >= quantity
            if side == "buy"
            else prior_quantity <= quantity
        )

    def _after_image_proves_quantity(result, expected_epoch):
        """Require a storage after-image before reporting ownership success."""
        image = result if isinstance(result, dict) else None
        if image is None:
            return False
        image_qty = _truth_number(image.get("qty"), integer=True)
        if image_qty is None:
            return False
        if fill_cumulative is None:
            if side == "buy" and image_qty < quantity:
                return False
            if side == "sell" and image_qty > quantity:
                return False
        elif image_qty != quantity:
            return False
        if expected_epoch and image.get("core_fill_epoch") != expected_epoch:
            return False
        if fill_cumulative is not None:
            image_cumulative = _truth_number(
                image.get("core_fill_cumulative"), integer=True)
            if image_cumulative is None or image_cumulative < fill_cumulative:
                return False
        return True

    open_query = {
        "ticker": CORE_SLEEVE_SYMBOL,
        "sleeve": "core",
        "status": {"$in": ["OPEN", "ACTIVE"]},
    }
    try:
        rows = list(positions_col.find(open_query))
    except Exception:
        return False
    if len(rows) > 1:
        # The index should make this impossible after successful proof, but
        # retain a fail-closed guard for a weak/foreign collection.
        return False

    quantity = _valid_nonnegative_int(quantity)
    if quantity <= 0:
        if not rows:
            return True
        row = rows[0]
        row_query = (
            {"_id": row["_id"]}
            if row.get("_id") is not None
            else open_query
        )
        try:
            result = positions_col.update_one(
                row_query,
                {"$set": {
                    "qty": 0,
                    "status": "CLOSED",
                    "close_reason": "core_fill_confirmed",
                    **({"core_fill_epoch": fill_epoch}
                       if fill_epoch else {}),
                    **({"core_fill_cumulative": fill_cumulative}
                       if fill_cumulative is not None else {}),
                    "core_fill_side": side,
                }, "$max": {"closedAt": now, "updatedAt": now}},
            )
            return _write_result_matched(result)
        except Exception:
            return False

    if rows:
        row = rows[0]
        if _already_newer(row):
            return True
        row_query = _row_query(row)
        quantity_operator = "$max" if side == "buy" else "$min"
        update = {
            "$max": {"updatedAt": now},
            "$set": {"status": "OPEN"},
        }
        # Keep both operators in one Mongo update document.  A duplicate
        # ``"$max"`` key would silently discard either the quantity or the
        # timestamp before PyMongo ever sees the update.
        update.setdefault(quantity_operator, {})["qty"] = quantity
        if fill_epoch:
            update["$set"]["core_fill_epoch"] = fill_epoch
        if fill_cumulative is not None:
            update["$set"]["core_fill_cumulative"] = fill_cumulative
        update["$set"]["core_fill_side"] = side
        try:
            result = positions_col.find_one_and_update(
                row_query,
                update,
                return_document=ReturnDocument.AFTER,
            ) if atomic_updates else None
            if result is not None:
                return _after_image_proves_quantity(result, fill_epoch)
            # A collection without the atomic surface is not safe for a
            # concurrent update. Existing legacy fixtures are serialized by
            # the process-level fill lock and use this bounded fallback.
            if not atomic_updates:
                result = positions_col.update_one(
                    row_query,
                    {"$set": {"qty": max(
                        quantity,
                        _valid_nonnegative_int(row.get("qty")),
                    ) if side == "buy" else min(
                        quantity,
                        _valid_nonnegative_int(row.get("qty")),
                    ), "status": "OPEN",
                              "updatedAt": _max_datetime(
                                  row.get("updatedAt"), now,
                              ) or now,
                              **({"core_fill_epoch": fill_epoch}
                                 if fill_epoch else {}),
                              **({"core_fill_cumulative": fill_cumulative}
                                 if fill_cumulative is not None else {}),
                              "core_fill_side": side}},
                )
                return _write_result_matched(result)
            # A competing writer may have committed this epoch between the
            # read and the CAS.  Only treat that as already converged after a
            # fresh after-image proves the same epoch/cumulative namespace.
            current_image = positions_col.find_one(open_query)
            if _already_newer(current_image):
                return (
                    _after_image_proves_quantity(
                        current_image, fill_epoch
                    )
                    if side == "sell"
                    else (
                        _truth_number(current_image.get("qty"), integer=True)
                        >= quantity
                    )
                )
            return False
        except DuplicateKeyError:
            return False

    if fill_epoch:
        try:
            closed_rows = positions_col.find({
                "ticker": CORE_SLEEVE_SYMBOL,
                "sleeve": "core",
                "status": "CLOSED",
            })
            if any(
                isinstance(closed, dict)
                and closed.get("core_fill_epoch") == fill_epoch
                for closed in closed_rows
            ):
                # A terminal sell closed this broker epoch already. Never
                # reopen it for a delayed lower cumulative observation.
                return True
        except Exception:
            return False

    position_id = (
        f"core:SPY:open:{ownership_key}"
        if isinstance(ownership_key, str) and ownership_key
        else "core:SPY:open"
    )
    position_doc = {
        "_id": position_id,
        "ticker": CORE_SLEEVE_SYMBOL,
        "sleeve": "core",
        "status": "OPEN",
        "side": "long",
        "source": "core_fill_bootstrap",
        "openedAt": now,
    }
    upsert_query = {
        "_id": position_id,
        "ticker": CORE_SLEEVE_SYMBOL,
        "sleeve": "core",
        "status": {"$in": ["OPEN", "ACTIVE"]},
    }
    update = {
        "$setOnInsert": position_doc,
        # Keep insert-only identity/status fields out of the regular update
        # operators. Mongo rejects an upsert when the same path appears in
        # both $setOnInsert and $set/$max before the first fill is recorded.
        "$set": {},
        "$max": {"updatedAt": now},
    }
    update.setdefault("$max", {})["updatedAt"] = now
    update.setdefault("$max" if side == "buy" else "$min", {})[
        "qty"
    ] = quantity
    if fill_epoch:
        update["$set"]["core_fill_epoch"] = fill_epoch
    if fill_cumulative is not None:
        update["$set"]["core_fill_cumulative"] = fill_cumulative
    update["$set"]["core_fill_side"] = side
    try:
        if atomic_updates:
            result = positions_col.find_one_and_update(
                upsert_query,
                update,
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            if result is not None:
                return _after_image_proves_quantity(result, fill_epoch)
        else:
            # Legacy collections cannot provide the cross-process atomic
            # surface. Their callers remain protected by _CORE_FILL_LOCK.
            # Use a plain set for quantity on this compatibility path.  The
            # atomic Mongo path above uses $max/$min, while a legacy fixture
            # or collection may not implement those operators during an
            # upsert.  ``quantity`` is already the reconciled resulting
            # holding, and the process lock serializes this fallback.
            legacy_update = {
                "$setOnInsert": position_doc,
                "$set": {
                    **update["$set"],
                    "qty": quantity,
                    "updatedAt": now,
                },
            }
            result = positions_col.update_one(
                upsert_query, legacy_update, upsert=True,
            )
            if _write_result_matched(result):
                return True
            try:
                positions_col.insert_one({
                    **position_doc,
                    "qty": quantity,
                    **update["$set"],
                    "updatedAt": now,
                })
                return True
            except DuplicateKeyError:
                # A serialized legacy fixture may still report no match for
                # an upsert while another caller has inserted the row.
                pass
    except DuplicateKeyError:
        # Another worker may have inserted a different deterministic event
        # key first, or this key may belong to immutable CLOSED history.
        pass
    try:
        open_rows = list(positions_col.find(open_query))
    except Exception:
        return False
    if len(open_rows) != 1:
        # In particular, do not create a second fallback lot after a CLOSED
        # row consumes the deterministic event key.
        return False
    row = open_rows[0]
    if _already_newer(row):
        return True
    row_query = _row_query(row)
    ownership_update = {
        "$set": {
            "status": "OPEN",
            **({"core_fill_epoch": fill_epoch}
               if fill_epoch else {}),
            **({"core_fill_cumulative": fill_cumulative}
               if fill_cumulative is not None else {}),
            "core_fill_side": side,
        },
    }
    ownership_update["$max" if side == "buy" else "$min"] = {
        "qty": quantity,
    }
    ownership_update.setdefault("$max", {})["updatedAt"] = now
    try:
        result = positions_col.find_one_and_update(
            row_query,
            ownership_update,
            return_document=ReturnDocument.AFTER,
        ) if atomic_updates else positions_col.update_one(
                row_query,
                {"$set": {
                    "qty": quantity,
                    "status": "OPEN",
                    "updatedAt": now,
                    **({"core_fill_epoch": fill_epoch}
                       if fill_epoch else {}),
                    **({"core_fill_cumulative": fill_cumulative}
                       if fill_cumulative is not None else {}),
                    "core_fill_side": side,
                }},
            )
        return (
            _after_image_proves_quantity(result, fill_epoch)
            if atomic_updates
            else _write_result_matched(result)
        )
    except DuplicateKeyError:
        return False


def reconcile_core_fill(*, client_order_id=None, broker_order_id=None,
                        cumulative_filled_qty=None, broker_status=None,
                        filled_at: datetime | None = None,
                        now: datetime | None = None, state_col, orders_col,
                        positions_col=None, broker_truth: dict | None = None,
                        persist_order: bool = True,
                        recovery_intent: dict | None = None,
                        identity_recovery_proven: bool = False) -> dict:
    """Reconcile one cumulative broker observation exactly once.

    The event marker is written with each document's resulting value.  This is
    intentionally idempotent across retries after a process crash: if state,
    order, or ownership already contains the marker/result, a retry repairs
    only the missing sibling document and never applies the delta a second
    time.  A same-process lock prevents two workers from computing the same
    delta concurrently; Mongo's document writes remain additive and scoped.
    """
    now = _normalize_utc_datetime(now or datetime.now(timezone.utc)) \
        or datetime.now(timezone.utc)
    with _CORE_FILL_LOCK:
        order_doc = None
        if client_order_id:
            order_doc = orders_col.find_one({"client_order_id": client_order_id})
        if order_doc is None and broker_order_id:
            order_doc = orders_col.find_one({"alpacaOrderId": broker_order_id})
            if order_doc is None:
                order_doc = orders_col.find_one({
                    "broker_order_id": broker_order_id})
        if order_doc is None and isinstance(recovery_intent, dict):
            # A missing local order may be unrecoverable because its unique
            # index could not be established.  The durable intent plus fresh
            # broker observation still gives reconciliation a complete order
            # contract; keep retrying from that intent rather than stranding
            # the accepted fill outside core_state.
            recovery_coid = recovery_intent.get("client_order_id") \
                or client_order_id
            recovery_boid = (
                (broker_truth or {}).get("broker_order_id")
                or broker_order_id
                or recovery_intent.get("broker_order_id")
            )
            order_doc = {
                **recovery_intent,
                "client_order_id": recovery_coid,
                "alpacaOrderId": recovery_boid,
                "broker_order_id": recovery_boid,
                "status": recovery_intent.get("status", "submitted"),
                "filled_qty": recovery_intent.get("filled_qty", 0),
                "broker_filled_qty": recovery_intent.get(
                    "broker_filled_qty", 0),
                "shares": recovery_intent.get("qty",
                                               recovery_intent.get("shares")),
            }
            persist_order = False
        if order_doc is None:
            # Without a durable matching order/intent there is no provenance
            # boundary at which to persist broker truth.  Returning without a
            # write keeps unknown observations from creating sparse or
            # invented core state.
            return {"ok": False, "reason": "unknown_order",
                    "applied_delta": 0, "terminal": False}

        observed_boid = (broker_truth or {}).get("broker_order_id")
        observed_client_id = (broker_truth or {}).get(
            "broker_client_order_id")
        coid = (
            order_doc.get("client_order_id")
            or client_order_id
            or (
                observed_client_id
                if isinstance(observed_client_id, str)
                and observed_client_id else None
            )
        )
        boid = order_doc.get("alpacaOrderId") \
            or order_doc.get("broker_order_id") or broker_order_id
        state_image = state_col.find_one({"_id": STATE_DOC_ID})
        state_exists = state_image is not None
        state = dict(state_image or {})
        # Keep the ledger dependency available to every invalid-report branch
        # without persisting a private fixture/runtime object.
        state["_positions_collection"] = positions_col
        identity_recovered = bool(
            identity_recovery_proven
            and observed_boid and boid
            and str(observed_boid) != str(boid)
            and isinstance(observed_client_id, str)
            and observed_client_id
            and observed_client_id == coid
        )
        if identity_recovered:
            # A broker-ID lookup can return a replacement ID after the stale
            # local ID was definitively 404'd. Matching client identity is
            # the only safe evidence for adopting that replacement.
            boid = observed_boid
        elif observed_boid and boid and str(observed_boid) != str(boid):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or "unknown",
                cumulative=None, reason="conflicting_broker_identity",
                now=now, truth=broker_truth,
            )
            return {"ok": False, "reason": "conflicting_broker_identity",
                    "applied_delta": 0, "terminal": False}
        st_coid = state.get("client_order_id")
        st_boid = state.get("broker_order_id")
        new_epoch = bool(
            (st_coid and coid and st_coid != coid)
            or (
                not identity_recovered
                and not st_coid and st_boid and boid
                and str(st_boid) != str(boid)
                and _status_is_terminal(state.get("status"))
            )
        )
        order_status = _truth_status(order_doc.get("status"))
        alpaca_status = _truth_status(order_doc.get("alpaca_status"))
        if (
            new_epoch
            and st_coid
            and coid
            and st_coid != coid
            and (
                _status_is_terminal(order_status)
                or _status_is_terminal(alpaca_status)
            )
        ):
            # The state image already belongs to another active epoch.  A
            # terminal observation for the old order is historical truth, not
            # permission to overwrite the current state projection.
            return {
                "ok": False,
                "reason": "stale_fill_ignored",
                "applied_delta": 0,
                "terminal": False,
            }
        if new_epoch and (_status_is_terminal(order_status)
                          or _status_is_terminal(alpaca_status)):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or
                alpaca_status or order_status or "unknown",
                cumulative=None,
                reason="duplicate_terminal_order_report", now=now,
                truth=broker_truth,
            )
            return {"ok": False, "reason": "duplicate_terminal_order_report",
                    "applied_delta": 0, "terminal": False}
        if new_epoch:
            previous = orders_col.find_one({"client_order_id": st_coid}) or {}
            prior_status = _truth_status(previous.get("status"))
            prior_alpaca = _truth_status(previous.get("alpaca_status"))
            prior_terminal = (
                _status_is_terminal(prior_status)
                or _status_is_terminal(prior_alpaca)
                or (not previous and _status_is_terminal(state.get("status")))
            )
            if not prior_terminal:
                _persist_invalid_fill_report(
                    state_col=state_col, orders_col=orders_col,
                    order_doc=order_doc, state=state, coid=coid, boid=boid,
                    broker_status=_truth_status(broker_status) or "unknown",
                    cumulative=None, reason="conflicting_order_identity",
                    now=now, truth=broker_truth,
                )
                return {"ok": False, "reason": "conflicting_order_identity",
                        "applied_delta": 0, "terminal": False}
        elif state.get("broker_order_id") and boid \
                and str(state["broker_order_id"]) != str(boid):
            if identity_recovered:
                pass
            else:
                _persist_invalid_fill_report(
                    state_col=state_col, orders_col=orders_col,
                    order_doc=order_doc, state=state, coid=coid, boid=boid,
                    broker_status=_truth_status(broker_status) or "unknown",
                    cumulative=None, reason="conflicting_broker_identity",
                    now=now, truth=broker_truth,
                )
                return {"ok": False, "reason": "conflicting_broker_identity",
                        "applied_delta": 0, "terminal": False}

        side = _truth_status(order_doc.get("side"))
        if side not in ("buy", "sell"):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or "unknown",
                cumulative=None, reason="invalid_order_side", now=now,
                truth=broker_truth,
            )
            return {"ok": False, "reason": "invalid_order_side",
                    "applied_delta": 0, "terminal": False}
        ordered = _valid_nonnegative_int(order_doc.get("shares"))
        if ordered <= 0:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or "unknown",
                cumulative=None, reason="invalid_order_quantity", now=now,
                truth=broker_truth,
            )
            return {"ok": False, "reason": "invalid_order_quantity",
                    "applied_delta": 0, "terminal": False}
        incoming_truth = dict(broker_truth or {})
        if broker_truth is None:
            incoming_truth.update({
                "broker_order_id": boid,
                "broker_status": _truth_status(broker_status),
                "broker_filled_qty": cumulative_filled_qty,
                "broker_filled_at": filled_at,
            })
        if broker_truth is not None:
            truth_reason = _validate_canonical_broker_truth(
                incoming_truth, cumulative_filled_qty,
            )
            if truth_reason is not None:
                _persist_invalid_fill_report(
                    state_col=state_col, orders_col=orders_col,
                    order_doc=order_doc, state=state, coid=coid, boid=boid,
                    broker_status=_truth_status(
                        incoming_truth.get("broker_status"))
                    or "unknown",
                    cumulative=(
                        incoming_truth.get("broker_filled_qty")
                        if type(incoming_truth.get(
                            "broker_filled_qty")) is int else None
                    ),
                    reason=truth_reason, now=now,
                    truth=_safe_broker_truth_for_persistence(incoming_truth),
                    positions_col=positions_col,
                )
                return {
                    "ok": False,
                    "reason": truth_reason,
                    "applied_delta": 0,
                    "terminal": False,
                }
        reported_status = _truth_status(
            incoming_truth.get("broker_status"))
        known_statuses = {
            "new", "accepted", "pending_new", "held",
            "partially_filled", "partial", "filled",
            "canceled", "cancelled", "rejected", "expired",
            "unfilled", "not_found", "stopped", "suspended",
            "done_for_day",
        }
        # Validate the raw broker report before monotonic merging. Otherwise
        # an unknown observation could be hidden behind an older accepted or
        # filled status and appear as a successful no-op.
        if reported_status and reported_status not in known_statuses:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=reported_status, cumulative=None,
                reason="unknown_broker_status", now=now,
                truth=incoming_truth,
            )
            return {"ok": False, "reason": "unknown_broker_status",
                    "applied_delta": 0, "terminal": False}
        observed_client_id = incoming_truth.get("broker_client_order_id")
        if (isinstance(observed_client_id, str) and observed_client_id
                and isinstance(coid, str) and coid
                and observed_client_id != coid):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or "unknown",
                cumulative=None, reason="conflicting_client_identity",
                now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "conflicting_client_identity",
                    "applied_delta": 0, "terminal": False}
        incoming_filled_at = _truth_timestamp(
            incoming_truth.get("broker_filled_at"))
        established_filled_at = next(
            (
                timestamp
                for timestamp in (
                    _truth_timestamp(order_doc.get("broker_filled_at")),
                    _truth_timestamp(order_doc.get("filled_at")),
                    _truth_timestamp(state.get("broker_filled_at")),
                )
                if timestamp is not None
            ),
            None,
        )
        if (incoming_filled_at is not None
                and established_filled_at is not None
                and incoming_filled_at != established_filled_at):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=reported_status or "unknown",
                cumulative=_truth_number(
                    cumulative_filled_qty, integer=True),
                reason="conflicting_authoritative_filled_at", now=now,
                truth=incoming_truth,
                positions_col=positions_col,
            )
            return {
                "ok": False,
                "reason": "conflicting_authoritative_filled_at",
                "applied_delta": 0,
                "terminal": False,
            }
        raw_cum = _truth_number(cumulative_filled_qty, integer=True)
        effective_terminal_statuses = _broker_terminal_statuses(
            order_doc, state, incoming_truth, recovery_intent,
            {"broker_status": broker_status},
        )
        if _terminal_status_conflict(effective_terminal_statuses):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=reported_status or "unknown",
                cumulative=raw_cum, reason="conflicting_terminal_status",
                now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "conflicting_terminal_status",
                    "applied_delta": 0, "terminal": False}
        truth = _merge_broker_truth(
            order_doc, incoming_truth, observed_at=now)
        if identity_recovered:
            truth["broker_order_id"] = boid
        cum = raw_cum
        if cum is None or cum < 0:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=_truth_status(broker_status) or "unknown",
                cumulative=None, reason="invalid_fill_report", now=now,
                truth=broker_truth,
            )
            return {"ok": False, "reason": "invalid_fill_report",
                    "applied_delta": 0, "terminal": False}
        status = _truth_status(truth.get("broker_status")) \
            or _truth_status(broker_status) or alpaca_status or order_status
        validation_status = reported_status or status
        terminal_statuses = _BROKER_TERMINAL_STATUSES
        same_terminal_status = (
            {reported_status, status} <= {"canceled", "cancelled"}
            or reported_status == status
        )
        if (reported_status in terminal_statuses
                and status in terminal_statuses
                and not same_terminal_status):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=reported_status, cumulative=cum,
                reason="conflicting_terminal_status", now=now,
                truth=incoming_truth,
            )
            return {"ok": False, "reason": "conflicting_terminal_status",
                    "applied_delta": 0, "terminal": False}
        if validation_status in ("new", "accepted", "pending_new", "held") \
                and cum > 0:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=validation_status, cumulative=cum,
                reason="impossible_status_fill", now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "impossible_status_fill",
                    "applied_delta": 0, "terminal": False}
        if validation_status in ("partially_filled", "partial") \
                and cum == 0:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=validation_status, cumulative=cum,
                reason="partial_status_zero_fill", now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "partial_status_zero_fill",
                    "applied_delta": 0, "terminal": False}
        if validation_status in ("partially_filled", "partial") \
                and cum == ordered:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=validation_status, cumulative=cum,
                reason="partial_status_full_fill", now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "partial_status_full_fill",
                    "applied_delta": 0, "terminal": False}
        if validation_status == "filled" and cum < ordered:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=validation_status, cumulative=cum,
                reason="shortfill_conflict", now=now, truth=incoming_truth,
            )
            return {"ok": False, "reason": "shortfill_conflict",
                    "applied_delta": 0, "terminal": False}
        if status not in known_statuses:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status or "unknown", cumulative=None,
                reason="unknown_broker_status", now=now, truth=truth,
            )
            return {"ok": False, "reason": "unknown_broker_status",
                    "applied_delta": 0, "terminal": False}
        observed_side = _truth_status(incoming_truth.get("broker_side"))
        if observed_side and observed_side != side:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=None,
                reason="conflicting_order_side", now=now, truth=truth,
            )
            return {"ok": False, "reason": "conflicting_order_side",
                    "applied_delta": 0, "terminal": False}
        observed_qty = _truth_number(incoming_truth.get("broker_qty"))
        raw_observed_qty = incoming_truth.get("broker_qty")
        if raw_observed_qty is not None and observed_qty is None:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=None,
                reason="invalid_broker_quantity", now=now, truth=truth,
            )
            return {"ok": False, "reason": "invalid_broker_quantity",
                    "applied_delta": 0, "terminal": False}
        if observed_qty is not None and (
                observed_qty <= 0 or not float(observed_qty).is_integer()):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=None,
                reason="invalid_broker_quantity", now=now, truth=truth,
            )
            return {"ok": False, "reason": "invalid_broker_quantity",
                    "applied_delta": 0, "terminal": False}
        if observed_qty is not None and int(observed_qty) != ordered:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=None,
                reason="conflicting_broker_quantity", now=now, truth=truth,
            )
            return {"ok": False, "reason": "conflicting_broker_quantity",
                    "applied_delta": 0, "terminal": False}
        # Ownership identity is a fill-mutation prerequisite. Establishing
        # the partial unique index after state/order writes would allow a
        # duplicate legacy OPEN row to observe a successful fill while its
        # holdings remain ambiguous. Fail closed before calculating or
        # persisting any applied delta.
        if not _ensure_core_positions_open_index(positions_col):
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=None,
                reason="core_ownership_identity_unproven", now=now,
                truth=incoming_truth,
            )
            return {
                "ok": False,
                "reason": "core_ownership_identity_unproven",
                "applied_delta": 0,
                "terminal": False,
            }
        previous_applied = (
            0 if new_epoch else max(
                _valid_nonnegative_int(state.get("applied_filled_qty")),
                _valid_nonnegative_int(order_doc.get("filled_qty")),
            )
        )
        previous_cumulative = (
            _valid_nonnegative_int(order_doc.get("broker_filled_qty"))
            if new_epoch else max(
                _valid_nonnegative_int(order_doc.get("broker_filled_qty")),
                _valid_nonnegative_int(state.get("cumulative_filled_qty")),
            )
        )
        if cum < previous_cumulative or cum < previous_applied:
            # A delayed observation from the same broker epoch is stale, not
            # a new failure. Once a larger cumulative fill is durable, a
            # smaller competing worker must be a no-op: degrading or
            # rewriting the terminal image here would regress lifecycle truth
            # even though the confirmed holdings are already correct.
            durable_cumulative = max(
                _valid_nonnegative_int(state.get("cumulative_filled_qty")),
                _valid_nonnegative_int(order_doc.get("broker_filled_qty")),
                _valid_nonnegative_int(state.get("applied_filled_qty")),
                _valid_nonnegative_int(order_doc.get("filled_qty")),
            )
            if (not new_epoch and durable_cumulative > cum
                    and callable(getattr(
                        positions_col, "find_one_and_update", None))
                    and (state.get(_FILL_EVENT_ID_FIELD) is not None
                         or order_doc.get(_FILL_EVENT_ID_FIELD) is not None)):
                return {
                    "ok": True,
                    "reason": "stale_fill_ignored",
                    "applied_delta": 0,
                    "terminal": _status_is_terminal(
                        state.get("status")
                    ) or _status_is_terminal(order_doc.get("status")),
                }
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=cum,
                reason="decreasing_fill_report", now=now, truth=broker_truth,
            )
            return {"ok": False, "reason": "decreasing_fill_report",
                    "applied_delta": 0, "terminal": False}
        if cum > ordered:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=cum, reason="overfill",
                now=now, truth=broker_truth,
            )
            return {"ok": False, "reason": "overfill",
                    "applied_delta": 0, "terminal": False}
        delta = cum - previous_applied
        state_current = _truth_number(
            state.get("current_shares"), integer=True)
        if state_current is None or state_current < 0:
            # Legacy rows may predate core_state's confirmed-share field. The
            # durable FM ownership ledger is the safe bootstrap source; never
            # enumerate broker account positions here.
            current = _ledger_core_shares(positions_col)
        else:
            current = state_current
        if side == "sell" and delta > current:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=cum, reason="oversell",
                now=now, truth=broker_truth,
            )
            return {"ok": False, "reason": "oversell",
                    "applied_delta": 0, "terminal": False}
        signed_delta = delta if side == "buy" else -delta
        resulting_shares = current + signed_delta
        if resulting_shares < 0:
            _persist_invalid_fill_report(
                state_col=state_col, orders_col=orders_col,
                order_doc=order_doc, state=state, coid=coid, boid=boid,
                broker_status=status, cumulative=cum, reason="oversell",
                now=now, truth=broker_truth,
            )
            return {"ok": False, "reason": "oversell",
                    "applied_delta": 0, "terminal": False}

        full = status == "filled" and cum == ordered
        terminal_partial = status in (
            "rejected", "expired", "unfilled", "not_found",
            "stopped", "suspended", "done_for_day",
            "canceled", "cancelled",
        ) and cum > 0
        canceled_partial = status in ("canceled", "cancelled") and cum > 0
        terminal_no_fill = status in (
            "rejected", "expired", "canceled", "cancelled", "unfilled",
            "not_found", "stopped", "suspended", "done_for_day",
        ) and cum == 0
        authoritative_fill_at = _truth_timestamp(
            truth.get("broker_filled_at") or filled_at)
        # Direct legacy callers predate broker-truth payloads and historically
        # used the reconciliation call time as their only anchor.  Keep that
        # compatibility shape, while every production broker observation
        # (which always supplies ``broker_truth``) fails closed without an
        # authoritative event timestamp.
        full_without_authoritative_time = (
            full and authoritative_fill_at is None and broker_truth is not None
        )
        if full:
            if full_without_authoritative_time:
                # A full terminal fill without a broker event timestamp may
                # update confirmed holdings, but it cannot establish a
                # trustworthy rebalance anchor.  Keep the state degraded
                # rather than retaining a stale/falsely attributable fill.
                resulting_status = "degraded"
                resulting_reason = "missing_authoritative_filled_at"
            else:
                resulting_status = "filled"
                resulting_reason = None
        elif terminal_no_fill:
            resulting_status = "degraded"
            resulting_reason = f"terminal_{status}_no_fill"
        elif terminal_partial:
            # A partial terminal broker outcome is no longer actionable.
            # Preserve the applied holdings and explicit remainder reason.
            # Canceled orders retain the established ``partial`` local
            # status for compatibility; their broker_status and
            # degraded_reason still make the terminal remainder explicit.
            resulting_status = "partial" if canceled_partial else "degraded"
            resulting_reason = f"terminal_{status}_partial"
        elif cum > 0:
            resulting_status = "partial"
            resulting_reason = None
        else:
            # Preserve a stronger terminal/local status on delayed reports.
            resulting_status = order_status if _status_is_terminal(order_status) \
                else ("pending" if status in ("new", "accepted", "pending_new")
                      else "submitted")
            resulting_reason = order_doc.get("degraded_reason")

        # A delayed partial/cancel observation must not regress an already
        # terminal local order.  Keep the explicit degraded reason as an
        # audit breadcrumb while retaining the stronger terminal status.
        if (_status_is_terminal(order_status)
                and order_status != "degraded"
                and _status_rank(order_status) > _status_rank(resulting_status)):
            resulting_status = order_status
            resulting_reason = order_doc.get("degraded_reason")
        if (_status_is_terminal(order_status)
                and order_status != "degraded"
                and resulting_status != "filled"
                and resulting_status != order_status):
            # A later read of a terminal local row must not reopen it as a
            # pending/partial/degraded lifecycle merely because the broker
            # returned a sparse or delayed status.
            resulting_status = order_status
            resulting_reason = order_doc.get("degraded_reason")
        if order_status == "degraded" and resulting_status != "filled":
            resulting_status = "degraded"
            resulting_reason = order_doc.get("degraded_reason")
        if (not new_epoch
                and _status_is_terminal(_truth_status(state.get("status")))
                and _truth_status(state.get("status")) != "degraded"
                and _status_rank(state.get("status"))
                > _status_rank(resulting_status)):
            resulting_status = _truth_status(state.get("status"))
            resulting_reason = state.get("degraded_reason")
        if (not new_epoch
                and _status_is_terminal(_truth_status(state.get("status")))
                and _truth_status(state.get("status")) != "degraded"
                and resulting_status != "filled"
                and resulting_status != _truth_status(state.get("status"))):
            resulting_status = _truth_status(state.get("status"))
            resulting_reason = state.get("degraded_reason")
        if (not new_epoch
                and _truth_status(state.get("status")) == "degraded"
                and resulting_status != "filled"):
            resulting_status = "degraded"
            resulting_reason = state.get("degraded_reason")
        if full_without_authoritative_time:
            # Terminal fill attribution is a hard safety boundary: no stale
            # local terminal status may turn this explicitly degraded report
            # back into ``filled``.
            resulting_status = "degraded"
            resulting_reason = "missing_authoritative_filled_at"

        # ``truth`` was merged before validation so stale terminal broker
        # observations cannot downgrade a stronger persisted status.
        event_id = _fill_event_id(
            coid, boid or truth.get("broker_order_id"), cum, status)
        # If this exact event already completed its state/order writes, only
        # repair ownership and return a no-op.  This handles crash-after-write
        # retries without adding another signed delta.
        state_event = state.get(_FILL_EVENT_ID_FIELD)
        order_event = order_doc.get(_FILL_EVENT_ID_FIELD)
        already_applied = (
            state_event == event_id or order_event == event_id
        )
        repairing_order_event = order_event == event_id \
            and state_event != event_id
        if already_applied:
            if repairing_order_event:
                # If a process died after the order write but before the state
                # write, recover the signed delta recorded on the order
                # marker. This repairs the sibling without applying a second
                # broker delta.
                repair_delta = _truth_number(
                    order_doc.get(_FILL_EVENT_DELTA_FIELD))
                repair_delta = int(repair_delta) \
                    if repair_delta is not None else 0
                resulting_shares = current + repair_delta
                if resulting_shares < 0:
                    return {
                        "ok": False,
                        "reason": "fill_event_repair_conflict",
                        "applied_delta": 0,
                        "terminal": False,
                    }
            else:
                resulting_shares = current
            signed_delta = 0
            delta = 0

        # Sync time is the first-observed event time only when the broker has
        # not supplied an authoritative ``filled_at``.  It is persisted once
        # and never inferred from the mutable local ``updatedAt`` field.
        if new_epoch:
            first_filled_observed_at = _normalize_utc_datetime(
                order_doc.get(_FIRST_FILL_OBSERVED_FIELD))
        else:
            first_filled_observed_at = _normalize_utc_datetime(
                state.get(_FIRST_FILL_OBSERVED_FIELD)
                or order_doc.get(_FIRST_FILL_OBSERVED_FIELD))
        if delta > 0 and first_filled_observed_at is None:
            first_filled_observed_at = now

        metrics_state = dict(state)
        metrics_state.update(_confirmed_metric_updates(
            metrics_state, resulting_shares))
        persisted_coid = coid or state.get("client_order_id")
        state_cumulative = (
            cum if new_epoch else max(
                _valid_nonnegative_int(state.get("cumulative_filled_qty")),
                cum,
            )
        )
        state_applied = (
            cum if new_epoch and delta > 0 else (
                0 if new_epoch else (
                    max(_valid_nonnegative_int(
                        state.get("applied_filled_qty")), cum)
                    if delta > 0 or repairing_order_event
                    else _valid_nonnegative_int(
                        state.get("applied_filled_qty"))
                )
            )
        )
        state_update = {
            "client_order_id": persisted_coid,
            "broker_order_id": truth.get("broker_order_id") or boid,
            "core_fill_epoch": _fill_order_epoch(
                coid, truth.get("broker_order_id") or boid,
            ),
            "broker_status": truth.get("broker_status") or status,
            "cumulative_filled_qty": state_cumulative,
            "applied_filled_qty": state_applied,
            "current_shares": resulting_shares,
            "status": "pending" if resulting_status == "submitted"
            else resulting_status,
            "degraded_reason": resulting_reason,
            _FILL_EVENT_ID_FIELD: event_id,
            _FILL_EVENT_DELTA_FIELD: signed_delta,
            "updatedAt": _max_datetime(state.get("updatedAt"), now) or now,
        }
        if new_epoch:
            # Broker fill facts are order-local.  A new identity must not
            # inherit the previous epoch's terminal timestamp.
            state_update["broker_filled_at"] = truth.get("broker_filled_at")
        elif truth.get("broker_filled_at") is not None:
            state_update["broker_filled_at"] = truth["broker_filled_at"]
        if truth.get("broker_updated_at") is not None:
            state_update["broker_updated_at"] = truth["broker_updated_at"]
        if truth.get("broker_client_order_id") is not None:
            state_update["broker_client_order_id"] = truth[
                "broker_client_order_id"]
        if new_epoch:
            state_update[_FIRST_FILL_OBSERVED_FIELD] = (
                first_filled_observed_at
            )
        elif first_filled_observed_at is not None:
            state_update[_FIRST_FILL_OBSERVED_FIELD] = (
                first_filled_observed_at
            )
        state_update.update(_confirmed_metric_updates(
            {**state, **state_update}, resulting_shares))
        if full and not full_without_authoritative_time:
            # Authoritative broker filled_at, not the sync wall clock, anchors
            # the terminal completed rebalance.  This intentionally runs even
            # when the cumulative event marker already matches: a prior
            # degraded full-fill observation may need terminal metadata repair
            # without reapplying its quantity delta.
            if authoritative_fill_at is not None:
                state_update["last_rebalance"] = _max_datetime(
                    state.get("last_rebalance"),
                    authoritative_fill_at,
                )
            elif (state.get(_FILL_EVENT_ID_FIELD) != event_id
                  and broker_truth is None):
                state_update["last_rebalance"] = now
        elif isinstance(state.get("last_rebalance"), datetime):
            state_update["last_rebalance"] = state["last_rebalance"]

        # A valid broker observation can be the first durable state write
        # after a crash before ``core_state`` was created.  Fill every
        # VAL-CORE-009 field from surviving order/state facts before the CAS
        # upsert, then overlay the event-specific confirmed values.
        canonical_state = _canonical_recovery_state(
            state=state,
            order_doc=order_doc,
            current_shares=resulting_shares,
            coid=coid,
            boid=truth.get("broker_order_id") or boid,
            broker_status=truth.get("broker_status") or status,
            cumulative=state_cumulative,
            applied=state_applied,
            status=state_update["status"],
            reason=resulting_reason,
            now=now,
        )
        canonical_state.update(state_update)
        canonical_state.pop("_id", None)
        state_update = canonical_state
        state_metadata_repair = (
            (
                authoritative_fill_at is not None
                and _truth_timestamp(state.get("broker_filled_at"))
                != authoritative_fill_at
            )
            or (
                full
                and not full_without_authoritative_time
                and authoritative_fill_at is not None
                and _max_datetime(
                    state.get("last_rebalance"),
                    authoritative_fill_at,
                ) != _truth_timestamp(state.get("last_rebalance"))
            )
            or state.get("status") != state_update.get("status")
            or state.get("degraded_reason") != state_update.get(
                "degraded_reason")
        )

        order_update = {
            **{key: truth.get(key) for key in _BROKER_TRUTH_KEYS},
            "alpacaOrderId": truth.get("broker_order_id") or boid,
            "alpaca_status": truth.get("broker_status") or status,
            "filled_qty": max(
                _valid_nonnegative_int(order_doc.get("filled_qty")),
                cum,
            ),
            "status": resulting_status,
            "degraded_reason": resulting_reason,
            _FILL_EVENT_ID_FIELD: event_id,
            _FILL_EVENT_DELTA_FIELD: signed_delta,
            "updatedAt": _max_datetime(order_doc.get("updatedAt"), now) or now,
        }
        if truth.get("broker_updated_at") is not None:
            order_update["broker_updated_at"] = truth["broker_updated_at"]
        if truth.get("broker_client_order_id") is not None:
            order_update["broker_client_order_id"] = truth[
                "broker_client_order_id"]
        if first_filled_observed_at is not None:
            order_update[_FIRST_FILL_OBSERVED_FIELD] = (
                first_filled_observed_at
            )
        if truth.get("broker_filled_avg_price") is not None:
            order_update["filled_avg_price"] = truth[
                "broker_filled_avg_price"]
        if truth.get("broker_filled_qty") is not None:
            order_update["filled_shares"] = truth["broker_filled_qty"]
        if isinstance(truth.get("broker_filled_at"), datetime):
            order_update["filled_at"] = _max_datetime(
                order_doc.get("filled_at"), truth["broker_filled_at"])
        elif signed_delta and isinstance(filled_at, datetime):
            order_update["filled_at"] = _max_datetime(
                order_doc.get("filled_at"), filled_at)

        # The order of writes is deliberate and recoverable.  Each write
        # contains the same event marker, so a failure after any boundary is
        # repaired by the next invocation without reapplying the delta.
        # CAS the per-order cumulative counter and event marker.  The process
        # lock protects threads in this worker, while this database predicate
        # prevents two independent workers from both applying different
        # cumulative observations from the same broker order based on the
        # same stale state snapshot. A loser re-reads and recomputes its
        # delta, rather than overwriting the winner's confirmed holdings.
        if state_event != event_id or state_metadata_repair:
            state_cas_query = {
                "_id": STATE_DOC_ID,
                "$and": [
                    {"$or": [
                        {"applied_filled_qty": _valid_nonnegative_int(
                            state.get("applied_filled_qty"))},
                        {"applied_filled_qty": {"$exists": False}},
                    ]},
                    {"$or": [
                        {"current_shares": _valid_nonnegative_int(
                            state.get("current_shares"))},
                        {"current_shares": {"$exists": False}},
                    ]},
                ],
            }
            if state_event is None:
                state_cas_query["$and"].append({"$or": [
                    {_FILL_EVENT_ID_FIELD: {"$exists": False}},
                    {_FILL_EVENT_ID_FIELD: None},
                ]})
            else:
                state_cas_query["$and"].append(
                    {_FILL_EVENT_ID_FIELD: state_event})
            try:
                state_result = state_col.update_one(
                    state_cas_query, {"$set": state_update},
                    upsert=not state_exists)
            except DuplicateKeyError:
                # A concurrent upsert created the state document. Re-enter
                # after the winner's image is visible; the event
                # marker/counter makes this retry idempotent.
                return reconcile_core_fill(
                    client_order_id=client_order_id,
                    broker_order_id=broker_order_id,
                    cumulative_filled_qty=cumulative_filled_qty,
                    broker_status=broker_status,
                    filled_at=filled_at, now=now, state_col=state_col,
                    orders_col=orders_col, positions_col=positions_col,
                    broker_truth=broker_truth, persist_order=persist_order,
                    recovery_intent=recovery_intent,
                    identity_recovery_proven=identity_recovery_proven,
                )
            if not _write_result_matched(state_result):
                # Narrow fixture stores may not implement Mongo's logical
                # query operators. If their latest image still has the exact
                # expected CAS values, retry through the scalar identity
                # without weakening real Mongo CAS semantics.
                latest_state = state_col.find_one(
                    {"_id": STATE_DOC_ID}) or {}
                expected_applied = _valid_nonnegative_int(
                    state.get("applied_filled_qty"))
                expected_current = _valid_nonnegative_int(
                    state.get("current_shares"))
                if (latest_state.get(_FILL_EVENT_ID_FIELD) != event_id
                        and _valid_nonnegative_int(
                            latest_state.get("applied_filled_qty"))
                        == expected_applied
                        and _valid_nonnegative_int(
                            latest_state.get("current_shares"))
                        == expected_current
                        and _fill_event_matches_expected(
                            latest_state, state_event)):
                    fallback_result = state_col.update_one(
                        {"_id": STATE_DOC_ID}, {"$set": state_update})
                    if _write_result_matched(fallback_result):
                        state_result = fallback_result
                if not _write_result_matched(state_result):
                    return reconcile_core_fill(
                        client_order_id=client_order_id,
                        broker_order_id=broker_order_id,
                        cumulative_filled_qty=cumulative_filled_qty,
                        broker_status=broker_status,
                        filled_at=filled_at, now=now, state_col=state_col,
                        orders_col=orders_col, positions_col=positions_col,
                        broker_truth=broker_truth, persist_order=persist_order,
                        recovery_intent=recovery_intent,
                        identity_recovery_proven=identity_recovery_proven,
                    )
            # Some legacy in-memory collections report a successful write
            # while ignoring logical operators in the CAS predicate. Verify
            # the event marker before proceeding; a scalar retry is safe only
            # after the fixture's latest image still matches our expected
            # counter (real Mongo takes the CAS branch above).
            persisted_state = state_col.find_one(
                {"_id": STATE_DOC_ID}) or {}
            if persisted_state.get(_FILL_EVENT_ID_FIELD) != event_id:
                if not persisted_state:
                    return {
                        "ok": False,
                        "reason": "state_write_unavailable",
                        "applied_delta": 0,
                        "terminal": False,
                    }
                expected_applied = _valid_nonnegative_int(
                    state.get("applied_filled_qty"))
                expected_current = _valid_nonnegative_int(
                    state.get("current_shares"))
                if _valid_nonnegative_int(
                        persisted_state.get("applied_filled_qty")
                ) == expected_applied and _valid_nonnegative_int(
                        persisted_state.get("current_shares")
                ) == expected_current and _fill_event_matches_expected(
                    persisted_state, state_event):
                    fallback_result = state_col.update_one(
                        {"_id": STATE_DOC_ID}, {"$set": state_update})
                    persisted_state = state_col.find_one(
                        {"_id": STATE_DOC_ID}) or {}
                    if not (_write_result_matched(fallback_result)
                            and persisted_state.get(
                                _FILL_EVENT_ID_FIELD) == event_id):
                        return reconcile_core_fill(
                            client_order_id=client_order_id,
                            broker_order_id=broker_order_id,
                            cumulative_filled_qty=cumulative_filled_qty,
                            broker_status=broker_status,
                            filled_at=filled_at, now=now, state_col=state_col,
                            orders_col=orders_col, positions_col=positions_col,
                            broker_truth=broker_truth,
                            persist_order=persist_order,
                            recovery_intent=recovery_intent,
                            identity_recovery_proven=identity_recovery_proven,
                        )
                else:
                    return reconcile_core_fill(
                        client_order_id=client_order_id,
                        broker_order_id=broker_order_id,
                        cumulative_filled_qty=cumulative_filled_qty,
                        broker_status=broker_status,
                        filled_at=filled_at, now=now, state_col=state_col,
                        orders_col=orders_col, positions_col=positions_col,
                        broker_truth=broker_truth,
                        persist_order=persist_order,
                        recovery_intent=recovery_intent,
                        identity_recovery_proven=identity_recovery_proven,
                    )
        order_identity = _order_identity_query(order_doc, coid, boid)
        expected_order_filled = _valid_nonnegative_int(
            order_doc.get("filled_qty"))
        order_cas_query = {
            "$and": [
                order_identity,
                {"$or": [
                    {"filled_qty": expected_order_filled},
                    {"filled_qty": {"$exists": False}},
                ]},
            ],
        }
        if order_event is None:
            order_cas_query["$and"].append({"$or": [
                {_FILL_EVENT_ID_FIELD: {"$exists": False}},
                {_FILL_EVENT_ID_FIELD: None},
            ]})
        else:
            order_cas_query["$and"].append(
                {_FILL_EVENT_ID_FIELD: order_event})
        order_result = None
        if persist_order:
            order_result = orders_col.update_one(
                order_cas_query,
                {"$set": order_update},
            )
        else:
            # Recovery can proceed from an intent when the local order
            # collection is unavailable or its identity index cannot be
            # proven.  The state/ownership writes remain durable and the
            # intent remains the retry index.
            order_result = type(
                "_SkippedOrderWrite", (), {"matched_count": 1})()
        if not _write_result_matched(order_result):
            persisted_order = orders_col.find_one(
                order_identity) or {}
            if persisted_order.get(_FILL_EVENT_ID_FIELD) != event_id:
                persisted_filled = _valid_nonnegative_int(
                    persisted_order.get("filled_qty"))
                if (persisted_filled > expected_order_filled
                        or (
                            persisted_filled >= cum
                            and persisted_order.get(
                                _FILL_EVENT_ID_FIELD) is not None
                        )):
                    # A competing worker already persisted this cumulative
                    # observation (or a newer one). Do not overwrite its
                    # broker truth or re-apply the state delta.
                    return {
                        "ok": True,
                        "reason": persisted_order.get("degraded_reason"),
                        "applied_delta": 0,
                        "terminal": bool(
                            persisted_order.get("status") in
                            _ORDER_TERMINAL_STATUSES),
                    }
                # Lightweight fixtures may ignore logical operators. Retry
                # the scalar identity only after confirming the expected
                # counter/event image still owns this observation.
                if (_valid_nonnegative_int(
                        persisted_order.get("filled_qty"))
                        == expected_order_filled
                        and _fill_event_matches_expected(
                            persisted_order, order_event)):
                    fallback_result = orders_col.update_one(
                        order_identity, {"$set": order_update})
                    persisted_order = orders_col.find_one(
                        order_identity) or {}
                    if (_write_result_matched(fallback_result)
                            and persisted_order.get(
                                _FILL_EVENT_ID_FIELD) == event_id):
                        order_result = fallback_result
                if (persisted_order.get(_FILL_EVENT_ID_FIELD) != event_id
                        and _write_result_matched(order_result)):
                    persisted_order = orders_col.find_one(
                        order_identity) or {}
                if persisted_order.get(_FILL_EVENT_ID_FIELD) != event_id:
                    return {
                        "ok": False,
                        "reason": "order_write_unavailable",
                        "applied_delta": 0,
                        "terminal": False,
                    }
        if positions_col is not None and (
                signed_delta or resulting_shares > 0
                or state_event == event_id or order_event == event_id):
            active_epoch = _fill_order_epoch(
                coid, truth.get("broker_order_id") or boid,
            )
            ownership_row = positions_col.find_one({
                "ticker": CORE_SLEEVE_SYMBOL,
                "sleeve": "core",
                "status": {"$in": ["OPEN", "ACTIVE"]},
            })
            if not _ensure_core_position(
                    positions_col, resulting_shares, now,
                ownership_key=active_epoch,
                side=side, cumulative=cum,
                allow_epoch_transition=(
                    new_epoch
                    or (
                        state.get("core_fill_epoch") == active_epoch
                        and isinstance(ownership_row, dict)
                        and ownership_row.get("core_fill_epoch")
                        != active_epoch
                    )
                )):
                return {
                    "ok": False,
                    "reason": "core_ownership_apply_failed",
                    "applied_delta": 0,
                    "terminal": False,
                }

    return {
            "ok": True,
            "reason": resulting_reason,
            "applied_delta": signed_delta,
            "terminal": bool(full or terminal_no_fill or terminal_partial),
        }


def _core_order_exists_this_session(now: datetime, orders_col=None) -> bool:
    """One core order per ET SESSION (churn guard, mirrors the satellite
    dedup). Session membership comes from the doc's `et_session` field, or
    from `et_session_date(createdAt)` for legacy docs — never a UTC-midnight
    window, which silently resets mid-session after 20:00 ET."""
    session = et_session_date(now)
    try:
        col = orders_col if orders_col is not None else get_collection("orders")
        docs = list(col.find({"sleeve": "core", "ticker": CORE_SLEEVE_SYMBOL}))
    except Exception as e:
        log.warning(f"core order dedup lookup failed — failing closed (skip): {e}")
        return True
    for doc in docs:
        if doc.get("et_session") == session:
            return True
        created = doc.get("createdAt")
        if "et_session" not in doc and isinstance(created, datetime) \
                and et_session_date(created) == session:
            return True
    return False


def _probe_current_session_intent(
        now: datetime, intents_col, *,
        require_decision_snapshot: bool = False,
) -> dict:
    """Resolve the stable session identity before any fresh-decision work.

    The canonical sleeve/symbol/ET-session lookup is intentionally read-only.
    It catches an alternate or missing client ID before regime, account, quote,
    ownership, calendar, or risk dependencies can run.  The atomic claim and
    broker reconciliation remain in ``submit_core_order_atomic``.
    """
    coid = deterministic_client_order_id(now)
    candidates = _current_session_intents(intents_col, coid, now)
    if candidates is None:
        return {"kind": "degraded", "client_order_id": coid,
                "reason": "intent_lookup_unavailable"}
    if not candidates:
        return {"kind": "fresh", "client_order_id": coid}
    for candidate in candidates:
        reason = _validate_persisted_intent(
            candidate, coid, now,
            require_decision_snapshot=require_decision_snapshot,
        )
        if reason is not None:
            return {"kind": "degraded", "client_order_id": coid,
                    "reason": reason}
    if len(candidates) != 1:
        return {"kind": "degraded", "client_order_id": coid,
                "reason": "ambiguous_intent_candidates"}
    return {"kind": "existing", "client_order_id": coid}


def _public_pending_result(lower: dict, coid: str) -> dict:
    """Map lower uncertainty to public pending/degraded truth.

    The lower persistence helper owns ``qty``.  The public pass exposes no
    lower quantity or local applied-fill alias, so callers cannot confuse an
    intent quantity with reconciled holdings.
    """
    status = "degraded"
    result = {
        "status": status,
        "client_order_id": lower.get("client_order_id") or coid,
        "reason": lower.get("reason") or "order_intent_uncertain",
    }
    for key in ("broker_order_id", "broker_status", "broker_outcome"):
        if key in lower:
            result[key] = lower[key]
    return result


def _public_success_result(submit: dict, *, regime: dict,
                           target_shares: int, reason: str) -> dict:
    """Build the compatibility public success shape from lower truth.

    ``status`` remains ``submitted`` for both fresh submission and adoption,
    preserving the established run-pass API.  ``broker_outcome`` is copied
    from the lower layer, so only a broker identity/order produces
    ``adopted`` provenance; a submit after definitive not-found remains
    ``submitted``.  Intent quantity is exposed as ``shares`` only.
    """
    broker_order_id = submit.get("broker_order_id")
    result = {
        "status": "submitted",
        "broker_outcome": submit.get("broker_outcome"),
        "client_order_id": submit.get("client_order_id"),
        "side": submit.get("side"),
        "shares": submit.get("qty"),
        "limit_price": submit.get("limit_price"),
        "order_id": broker_order_id,
    }
    result.update({key: submit.get(key) for key in _BROKER_TRUTH_KEYS})
    result.update({
        "regime": regime["regime"],
        "lev_target": regime["lev_target"],
        "target_shares": target_shares,
        "reason": reason,
    })
    return result


def _finalize_core_success(*, submit: dict, col_state, orders_col,
                           regime: dict, params: dict, equity: float | None,
                           spy_price: float | None, target_shares: int,
                           current: int, projected: dict, reason: str,
                           now: datetime, price_as_of: datetime | None,
                           intents_col=None) -> dict:
    """Persist and return one shared finalization for fresh/recovered orders."""
    coid = submit.get("client_order_id")
    if not isinstance(coid, str) or not coid:
        _persist_core_state(
            col_state, regime, params, equity, spy_price, target_shares,
            True, None, "order_persistence_degraded", now,
            degraded_reason="missing_client_order_id", status="degraded",
            price_as_of=price_as_of, current_shares=current,
            projected=projected,
        )
        return {"status": "degraded", "reason": "missing_client_order_id"}

    # The lower result is authoritative for immutable intent values on both
    # fresh and adopted paths.  Never use the current pass's recomputed side,
    # quantity, or limit when the identity was recovered.
    intent_side = submit.get("side")
    intent_qty = submit.get("qty")
    intent_limit = submit.get("limit_price")
    if (intent_side not in ("buy", "sell") or type(intent_qty) is not int
            or isinstance(intent_qty, bool) or intent_qty <= 0
            or not _positive_finite_number(intent_limit)):
        return _public_pending_result(
            {"status": "pending_degraded", "client_order_id": coid,
             "reason": "malformed_lower_success"},
            coid,
        )

    if intents_col is not None:
        try:
            refreshed_intent = intents_col.find_one(
                {"client_order_id": coid}) or {}
        except Exception:
            refreshed_intent = {}
        snapshot = {
            field: refreshed_intent[field]
            for field in _DECISION_SNAPSHOT_FIELDS
            if field in refreshed_intent
        }
        if set(snapshot) >= set(_DECISION_SNAPSHOT_FIELDS):
            submit = {**submit, **snapshot}
            if snapshot.get("price_as_of") is not None:
                price_as_of = snapshot["price_as_of"]
            if snapshot.get("regime") is not None:
                regime = {
                    **regime,
                    "regime": snapshot["regime"],
                    "lev_target": snapshot["lev_target"],
                }
            params = {
                **params,
                "target_pct": snapshot["target_pct"],
                "max_heat": snapshot["core_max_heat"],
            }
            equity = snapshot["equity"]
            spy_price = snapshot["spy_price"]
            target_shares = snapshot["target_shares"]
            current = snapshot["current_shares"]
            projected = {
                "projected_shares": snapshot["projected_shares"],
                "gross_weight": snapshot["projected_gross_weight"],
                "projected_heat": snapshot["projected_core_heat_after"],
            }
            reason = snapshot["action"]
        refreshed_broker_id = refreshed_intent.get("broker_order_id")
        if isinstance(refreshed_broker_id, str) and refreshed_broker_id:
            submit = {
                **submit,
                "broker_order_id": refreshed_broker_id,
                "_broker_identity_refreshed": True,
            }
        if refreshed_intent.get("broker_updated_at") is not None:
            submit = {
                **submit,
                "broker_updated_at": refreshed_intent[
                    "broker_updated_at"],
            }

    if not persist_core_order_doc(
            orders_col, coid, submit, CORE_SLEEVE_SYMBOL, intent_side,
            float(intent_limit), intent_qty, spy_price, regime["regime"],
            regime["lev_target"], target_shares, reason, now):
        _persist_core_state(
            col_state, regime, params, equity, spy_price, target_shares,
            True, None, "order_persistence_degraded", now,
            degraded_reason="orders_unique_index_unavailable", status="degraded",
            price_as_of=price_as_of, current_shares=current, projected=projected,
            client_order_id=coid, broker_order_id=submit.get("broker_order_id"),
        )
        return {"status": "error", "reason": "order_persistence_degraded",
                "client_order_id": coid}

    # Submission/adoption creates PENDING state only. Fill reconciliation
    # remains the sole owner of confirmed holdings and interval anchors.
    _persist_core_state(
        col_state, regime, params, equity, spy_price, target_shares,
        True, None, f"{intent_side}_{reason.split(':')[0]}", now,
        price_as_of=price_as_of, current_shares=current, projected=projected,
        client_order_id=coid, broker_order_id=submit.get("broker_order_id"),
        reset_fill_counters=submit.get("broker_outcome") == "submitted",
        preserve_status=submit.get("broker_outcome") == "adopted",
    )
    # Adoption may already carry a terminal or partial broker observation.
    # Route that refreshed truth through the same delta reconciler immediately
    # instead of leaving core_state pending until a later hourly sync. Fresh
    # accepted/unfilled submissions intentionally remain pending.
    observed_status = _truth_status(submit.get("broker_status"))
    observed_cumulative = _truth_number(
        submit.get("broker_filled_qty"), integer=True)
    if observed_status in {
        "filled", "canceled",
        "cancelled", "rejected", "expired", "unfilled", "not_found",
        "stopped", "suspended", "done_for_day",
    }:
        reconcile_core_fill(
            client_order_id=coid,
            broker_order_id=submit.get("broker_order_id"),
            cumulative_filled_qty=(
                observed_cumulative
                if observed_cumulative is not None else 0
            ),
            broker_status=observed_status,
            filled_at=submit.get("broker_filled_at"),
            now=now,
            state_col=col_state,
            orders_col=orders_col,
            positions_col=get_collection("positions"),
            broker_truth={
                key: submit.get(key)
                for key in _BROKER_TRUTH_KEYS
            },
        )
    return _public_success_result(
        submit, regime=regime, target_shares=target_shares, reason=reason,
    )


_STATUS_BY_ACTION = {
    "hold": "hold",
    "hold_t1": "deferred_t1",
    "no_order": "degraded",
    "blocked_risk": "degraded",
    "order_error": "degraded",
    "monitor": "monitor",
}


def _persist_core_state(col_state, regime: dict, params: dict, equity: float | None,
                        spy_price: float | None, target_shares: int, executed: bool,
                        last_rebalance: datetime | None, action: str, now: datetime,
                        degraded_reason: str | None = None, status: str | None = None,
                        price_as_of: datetime | None = None, current_shares: int | None = None,
                        projected: dict | None = None, client_order_id: str | None = None,
                        broker_order_id: str | None = None,
                        cumulative_filled_qty: int | None = None,
                        applied_filled_qty: int | None = None,
                        reset_fill_counters: bool = False,
                        preserve_status: bool = False) -> None:
    """Upsert the single core_state doc (VAL-CORE-009 schema; BSON dates only).

    Pending/partial/deferred/degraded refreshes MERGE with the prior doc so
    confirmed fields (shares, applied fills, confirmed heat, `last_rebalance`
    interval anchor, order identity) are never regressed by a non-terminal
    refresh. `last_rebalance` is only ever advanced by reconcile_core_fill.
    """
    now = _truth_timestamp(now) or datetime.now(timezone.utc)
    try:
        previous_image = col_state.find_one({"_id": STATE_DOC_ID})
        state_exists = previous_image is not None
        prev = previous_image or {}
    except Exception:
        state_exists = False
        prev = {}
    prev_anchor = _truth_timestamp(prev.get("last_rebalance"))
    last_rebalance = _truth_timestamp(last_rebalance)
    last_rebalance = _max_datetime(prev_anchor, last_rebalance)
    previous_current = _valid_nonnegative_int(
        prev.get("current_shares"), default=0)
    current_shares = _valid_nonnegative_int(
        current_shares, default=previous_current)
    if reset_fill_counters:
        cumulative_filled_qty = 0
        applied_filled_qty = 0
    elif cumulative_filled_qty is None:
        cumulative_filled_qty = _valid_nonnegative_int(
            prev.get("cumulative_filled_qty"), default=0)
    if not reset_fill_counters and applied_filled_qty is None:
        applied_filled_qty = _valid_nonnegative_int(
            prev.get("applied_filled_qty"), default=0)
    cumulative_filled_qty = _valid_nonnegative_int(
        cumulative_filled_qty, default=_valid_nonnegative_int(
            prev.get("cumulative_filled_qty"), default=0))
    applied_filled_qty = _valid_nonnegative_int(
        applied_filled_qty, default=_valid_nonnegative_int(
            prev.get("applied_filled_qty"), default=0))
    if client_order_id is None:
        client_order_id = prev.get("client_order_id")
    if broker_order_id is None:
        broker_order_id = prev.get("broker_order_id")
    st = status or ("pending" if executed else _STATUS_BY_ACTION.get(action, "hold"))
    preserve_confirmed = st in {
        "pending", "partial", "deferred_t1", "degraded",
    }
    # A delayed/non-terminal refresh must not regress a terminal observation
    # for the same order epoch.  A changed client identity starts a new epoch
    # and is allowed to move back to pending.
    same_epoch = client_order_id is None or \
        client_order_id == prev.get("client_order_id")
    previous_status = _truth_status(prev.get("status"))
    if preserve_status and same_epoch and previous_status in {
        "pending", "submitted", "partial", "filled", "degraded",
        "deferred_t1", "hold", "monitor", "reconciled",
    }:
        st = previous_status
    if same_epoch and previous_status == "degraded" \
            and st not in ("filled", "degraded"):
        st = previous_status
    if (same_epoch and st == "degraded"
            and _status_is_terminal(previous_status)
            and previous_status != "degraded"):
        st = previous_status
    if st == "degraded" and degraded_reason is None:
        degraded_reason = prev.get("degraded_reason")
    if price_as_of is None:
        price_as_of = prev.get("price_as_of")
    price_as_of = _truth_timestamp(price_as_of)
    if (not isinstance(equity, (int, float)) or not math.isfinite(float(equity))
            or float(equity) <= 0):
        prior_equity = prev.get("equity")
        equity = prior_equity if _positive_finite_number(prior_equity) else None
    if (not isinstance(spy_price, (int, float))
            or not math.isfinite(float(spy_price)) or float(spy_price) <= 0):
        prior_price = prev.get("spy_price")
        spy_price = prior_price if _positive_finite_number(prior_price) else None
    # Confirmed values are computed only from live inputs; when equity/price
    # are unavailable a pending/degraded/unavailable refresh PRESERVES the
    # prior confirmed values instead of regressing them to zero/None.
    confirmed_heat = None
    current_gross = None
    if equity and equity > 0 and spy_price:
        current_gross = current_shares * spy_price / equity
        confirmed_heat = confirmed_core_heat(current_shares, spy_price, equity, params["target_pct"])
    if current_gross is None:
        prev_gross = prev.get("current_gross_weight")
        if isinstance(prev_gross, (int, float)) and math.isfinite(float(prev_gross)) \
                and float(prev_gross) >= 0:
            current_gross = float(prev_gross)
    if confirmed_heat is None:
        prev_heat = prev.get("confirmed_core_heat")
        if isinstance(prev_heat, (int, float)) and math.isfinite(float(prev_heat)) \
                and float(prev_heat) >= 0:
            confirmed_heat = float(prev_heat)
    if current_gross is None:
        current_gross = 0.0
    if confirmed_heat is None:
        confirmed_heat = 0.0
    if preserve_confirmed:
        prior_gross = prev.get("current_gross_weight")
        if (isinstance(prior_gross, (int, float))
                and math.isfinite(float(prior_gross))
                and prior_gross >= 0):
            current_gross = float(prior_gross)
        prior_heat = prev.get("confirmed_core_heat")
        if (isinstance(prior_heat, (int, float))
                and math.isfinite(float(prior_heat))
                and prior_heat >= 0):
            confirmed_heat = float(prior_heat)
    # True decision projection: with no order the projection equals the
    # confirmed state; with a decision it is the heat-gate projection.
    if projected and projected.get("gross_weight") is not None:
        gross_after = float(projected["gross_weight"])
    elif preserve_confirmed and isinstance(
            prev.get("projected_gross_weight"), (int, float)
    ) and math.isfinite(float(prev["projected_gross_weight"])) \
            and prev["projected_gross_weight"] >= 0:
        gross_after = float(prev["projected_gross_weight"])
    else:
        gross_after = current_gross
    if projected and projected.get("projected_heat") is not None:
        heat_after = float(projected["projected_heat"])
    elif preserve_confirmed and isinstance(
            prev.get("projected_core_heat_after"), (int, float)
    ) and math.isfinite(float(prev["projected_core_heat_after"])) \
            and prev["projected_core_heat_after"] >= 0:
        heat_after = float(prev["projected_core_heat_after"])
    else:
        heat_after = confirmed_heat
    target_gross = (target_shares * spy_price / equity) \
        if (equity and equity > 0 and spy_price) else None
    if not isinstance(target_gross, (int, float)) \
            or not math.isfinite(float(target_gross)) or target_gross < 0:
        prior_target_gross = prev.get("target_gross_weight")
        target_gross = (float(prior_target_gross)
                        if isinstance(prior_target_gross, (int, float))
                        and math.isfinite(float(prior_target_gross))
                        and prior_target_gross >= 0 else 0.0)
    if not isinstance(gross_after, (int, float)) \
            or not math.isfinite(float(gross_after)) or gross_after < 0:
        gross_after = current_gross
    if not isinstance(heat_after, (int, float)) \
            or not math.isfinite(float(heat_after)) or heat_after < 0:
        heat_after = confirmed_heat
    doc = {
        "_id": STATE_DOC_ID,
        "date": now.astimezone(_ET_TZ).strftime("%Y-%m-%d"),  # ET session YYYY-MM-DD
        "as_of": now,
        "updatedAt": _max_datetime(prev.get("updatedAt"), now) or now,
        "price_as_of": price_as_of,
        "enabled": True,
        "status": st,
        "degraded_reason": degraded_reason,
        "regime": regime.get("regime", "unavailable"),
        "lev_target": float(regime.get("lev_target", 1.0)),
        "target_pct": float(params["target_pct"]),
        "current_shares": int(current_shares or 0),
        "target_shares": _valid_nonnegative_int(target_shares, default=0),
        "projected_shares": (
            _valid_nonnegative_int(
                projected.get("projected_shares"), default=current_shares)
            if projected and projected.get("projected_shares") is not None
            else (
                _valid_nonnegative_int(
                    prev.get("projected_shares"), default=current_shares)
                if preserve_confirmed else current_shares
            )
        ),
        "current_gross_weight": current_gross,
        "target_gross_weight": target_gross,
        "projected_gross_weight": gross_after,
        "projected_core_heat_after": heat_after,
        "confirmed_core_heat": confirmed_heat,
        "core_heat_before": (
            float(prev["core_heat_before"])
            if preserve_confirmed
            and isinstance(prev.get("core_heat_before"), (int, float))
            and math.isfinite(float(prev["core_heat_before"]))
            and prev["core_heat_before"] >= 0
            else confirmed_heat
        ),
        "core_max_heat": float(params["max_heat"]),
        "heat_semantics": "incremental_margin_v1",
        "cumulative_filled_qty": int(cumulative_filled_qty or 0),
        "applied_filled_qty": int(applied_filled_qty or 0),
        "client_order_id": client_order_id,
        "broker_order_id": broker_order_id,
        "spy_price": float(spy_price) if spy_price else None,
        "equity": float(equity) if equity else None,
        "last_rebalance": last_rebalance,
        _FIRST_FILL_OBSERVED_FIELD: _normalize_utc_datetime(
            prev.get(_FIRST_FILL_OBSERVED_FIELD)),
        "action": action,
        "sleeve": "core",
    }
    # Production PyMongo gets a single-document CAS so a daily/monitor
    # refresh that started before a fill cannot replace the fill-confirmed
    # counters, holdings, or terminal anchor. Older fixture stores expose only
    # ``replace_one`` and are kept on that compatibility path; the installed
    # Mongo collection exposes ``find_one_and_update`` and therefore never
    # takes it.
    if callable(getattr(col_state, "find_one_and_update", None)):
        cas_query = {"_id": STATE_DOC_ID}
        if state_exists:
            cas_query["updatedAt"] = (
                prev["updatedAt"]
                if "updatedAt" in prev else {"$exists": False}
            )
        try:
            result = col_state.update_one(
                cas_query,
                {"$set": {key: value for key, value in doc.items()
                          if key != "_id"}},
                upsert=not state_exists)
        except DuplicateKeyError:
            log.warning("[core] state CAS lost an insert race — preserving "
                        "newer state")
            return
        if not _write_result_matched(result):
            log.warning("[core] state CAS lost a refresh race — preserving "
                        "newer state")
        return
    col_state.replace_one({"_id": STATE_DOC_ID}, doc, upsert=True)


def run_core_pass(now: datetime | None = None) -> dict:
    """Daily core-sleeve pass: regime gate → target sizing → rebalance decision
    → T+1-safe marketable-limit execution → core_state persistence.

    Flag-off (CORE_SLEEVE_ENABLED unset): returns {"status": "disabled"} and
    performs zero writes and zero orders.
    """
    now = now or datetime.now(timezone.utc)
    if not core_enabled():
        return {"status": "disabled"}

    # Resolve the stable ET-session identity before loading any fresh-decision
    # dependency. A current intent may have been written with an alternate or
    # missing client ID, so this canonical read is independent of the COID.
    try:
        col_state = get_collection("core_state")
        intents_col = get_collection("core_order_intents")
        # The public production pass always uses the write-ahead snapshot,
        # including fixture-compatible collection adapters.
        require_decision_snapshot = True
        intent_probe = _probe_current_session_intent(
            now, intents_col,
            require_decision_snapshot=True,
        )
    except Exception as exc:
        log.warning("[core] session intent preflight failed — degraded: %s",
                    type(exc).__name__)
        return {
            "status": "degraded",
            "client_order_id": deterministic_client_order_id(now),
            "reason": "intent_lookup_unavailable",
        }
    if intent_probe["kind"] == "degraded":
        return {
            "status": "degraded",
            "client_order_id": intent_probe["client_order_id"],
            "reason": intent_probe["reason"],
        }
    if intent_probe["kind"] == "existing":
        # Existing-intent recovery is before regime, account, quote, ownership,
        # calendar, T+1, churn, heat, lot, and risk work. Only prior persisted
        # context is used by the shared finalizer.
        previous = col_state.find_one({"_id": STATE_DOC_ID}) or {}
        previous_params = {
            "target_pct": previous.get("target_pct")
            if isinstance(previous.get("target_pct"), (int, float))
            and math.isfinite(float(previous["target_pct"])) else 0.60,
            "max_heat": previous.get("core_max_heat")
            if isinstance(previous.get("core_max_heat"), (int, float))
            and math.isfinite(float(previous["core_max_heat"])) else 0.35,
        }
        previous_regime = {
            "regime": previous.get("regime")
            if previous.get("regime") in (
                "leveraged", "capped_at_1x", "unavailable") else "unavailable",
            "lev_target": previous.get("lev_target")
            if isinstance(previous.get("lev_target"), (int, float))
            and math.isfinite(float(previous["lev_target"])) else 1.0,
        }
        previous_equity = previous.get("equity")
        if (not isinstance(previous_equity, (int, float))
                or not math.isfinite(float(previous_equity))
                or previous_equity <= 0):
            previous_equity = 0.0
        previous_price = previous.get("spy_price")
        if (not isinstance(previous_price, (int, float))
                or not math.isfinite(float(previous_price))
                or previous_price <= 0):
            previous_price = None
        previous_target = previous.get("target_shares")
        if type(previous_target) is not int or previous_target < 0:
            previous_target = 0
        previous_current = previous.get("current_shares")
        if type(previous_current) is not int or previous_current < 0:
            previous_current = 0
        previous_price_as_of = previous.get("price_as_of")
        if not isinstance(previous_price_as_of, datetime):
            previous_price_as_of = previous.get("as_of")
        submit = submit_core_order_atomic(
            _get_broker(), None, None, None, now, col_state, intents_col,
            get_collection("orders"),
            require_decision_snapshot=True,
        )
        if submit.get("status") not in ("submitted", "adopted"):
            return _public_pending_result(
                submit, intent_probe["client_order_id"],
            )
        return _finalize_core_success(
            submit=submit, col_state=col_state,
            orders_col=get_collection("orders"), regime=previous_regime,
            params=previous_params,
            equity=float(previous_equity) if previous_equity else None,
            spy_price=float(previous_price) if previous_price is not None else None,
            target_shares=previous_target,
            current=previous_current, projected=None, reason="intent_recovery",
            now=now, price_as_of=previous_price_as_of,
            intents_col=intents_col,
        )

    try:
        params = get_core_params()
    except CoreConfigError as e:
        log.warning(f"[core] invalid configuration — degraded, no order: {e}")
        try:
            prior = get_collection("core_state").find_one(
                {"_id": STATE_DOC_ID}) or {}
            prior_target = prior.get("target_pct")
            if (not isinstance(prior_target, (int, float))
                    or not math.isfinite(float(prior_target))
                    or prior_target < 0):
                prior_target = 0.60
            prior_heat_cap = prior.get("core_max_heat")
            if (not isinstance(prior_heat_cap, (int, float))
                    or not math.isfinite(float(prior_heat_cap))
                    or prior_heat_cap < 0):
                prior_heat_cap = 0.35
            _persist_core_state(get_collection("core_state"),
                                {"regime": "unavailable", "lev_target": 1.0},
                                {"target_pct": float(prior_target),
                                 "max_heat": float(prior_heat_cap)}, None, None, 0,
                                False, None, "no_order", now,
                                degraded_reason=f"invalid_config:{e}", status="degraded")
        except Exception:
            pass
        return {"status": "degraded", "reason": f"invalid_config:{e}"}

    from execution import risk as _risk
    from execution.day_trade_guard import assert_not_day_trade

    # Regime gate — completed US-equity sessions only (current ET session excluded)
    regime = compute_regime(fetch_spx_closes_completed(now), params)
    if not regime["ok"]:
        _persist_core_state(col_state, regime, params, None, None, 0, False, None,
                            "no_order", now, degraded_reason="regime_data_unavailable",
                            status="degraded")
        # Persisted state is degraded, while the public compatibility status
        # remains the established regime_unavailable value.
        return {"status": "regime_unavailable",
                "reason": "regime_data_unavailable"}

    # Market state
    try:
        account = _risk.get_account()
    except Exception as e:
        log.warning(f"core pass: account fetch failed — no action: {e}")
        try:
            previous = col_state.find_one({"_id": STATE_DOC_ID}) or {}
            previous_target = _valid_nonnegative_int(
                previous.get("target_shares"), default=0)
            _persist_core_state(
                col_state, regime, params, None, None, previous_target,
                False, None, "no_order", now,
                degraded_reason="account_unavailable", status="degraded",
                current_shares=None,
            )
        except Exception:
            pass
        return {"status": "data_unavailable", "reason": "account"}
    equity = float(account.get("equity") or 0)

    # ONE fresh non-crossed NBBO snapshot drives target/drift/heat/state (VAL-CORE-003)
    quote = capture_decision_quote(now)

    # Ownership classification (VAL-CORE-010): unknown aborts, never assumes zero
    ownership = classify_core_ownership()

    spy_price = quote["mid"] if quote["ok"] else None
    if equity <= 0 or not quote["ok"] or ownership["classification"] == "unknown":
        if equity <= 0:
            reason = "missing_equity"
        elif not quote["ok"]:
            reason = quote["reason"]
        else:
            reason = f"ownership_unknown:{ownership['reason']}"
        _persist_core_state(col_state, regime, params, equity, spy_price, 0, False, None,
                            "no_order", now, degraded_reason=reason, status="degraded",
                            price_as_of=quote.get("as_of") if quote["ok"] else None,
                            current_shares=(
                                ownership["shares"]
                                if ownership["classification"] != "unknown"
                                and quote["ok"] and equity > 0
                                else None
                            ))
        return {"status": "degraded", "reason": reason}

    # Target + decision (target/drift/heat all reuse the same midpoint)
    target_shares = compute_target_shares(equity, params["target_pct"], regime["lev_target"], spy_price)
    current = ownership["shares"]
    prev = col_state.find_one({"_id": STATE_DOC_ID}) or {}
    last_rebalance = prev.get("last_rebalance")
    if not isinstance(last_rebalance, datetime):
        last_rebalance = None  # non-BSON garbage → interval clock unknown; drift governs

    # Authoritative exchange calendar (holidays absent, half-days carry their
    # actual close). Unavailable → degraded/no-order, never a weekday guess.
    try:
        sessions = fetch_exchange_sessions(now)
    except Exception as e:
        log.warning(f"[core] exchange calendar unavailable — degraded, no order: {e}")
        _persist_core_state(col_state, regime, params, equity, spy_price,
                            target_shares, False, None, "no_order", now,
                            degraded_reason="session_calendar_unavailable",
                            status="degraded",
                            price_as_of=quote["as_of"] if quote["ok"] else None,
                            current_shares=current)
        return {"status": "degraded", "reason": "session_calendar_unavailable"}
    if not sessions:
        _persist_core_state(col_state, regime, params, equity, spy_price,
                            target_shares, False, None, "no_order", now,
                            degraded_reason="session_calendar_unavailable",
                            status="degraded",
                            price_as_of=quote["as_of"] if quote["ok"] else None,
                            current_shares=current)
        return {"status": "degraded", "reason": "session_calendar_unavailable"}

    reason = rebalance_reason(current_shares=current, spy_price=spy_price, equity=equity,
                              target_shares=target_shares, last_rebalance=last_rebalance,
                              now=now, params=params,
                              session_dates=sessions)
    if reason is None:
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "hold", now,
                            price_as_of=quote["as_of"], current_shares=current)
        return {"status": "hold", "current_shares": current, "target_shares": target_shares,
                "regime": regime["regime"], "lev_target": regime["lev_target"]}

    side = "buy" if target_shares > current else "sell"
    qty = abs(target_shares - current)

    # Zero whole-share delta on an eligible trigger is a HOLD — submit nothing.
    if qty == 0:
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "hold", now,
                            price_as_of=quote["as_of"], current_shares=current)
        return {"status": "hold", "reason": "zero_delta", "current_shares": current,
                "target_shares": target_shares}

    # Whole-sleeve T+1 (VAL-CORE-005): ANY confirmed core buy this ET session
    # blocks every core sell; record deferred_t1 and recompute next session.
    if side == "sell" and confirmed_core_buy_this_session(now, get_collection("orders")):
        log.warning("[core] sell deferred to next session: confirmed core buy this ET session")
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "hold_t1", now, status="deferred_t1",
                            price_as_of=quote["as_of"], current_shares=current)
        return {"status": "deferred_t1", "reason": "confirmed_core_buy_this_session"}

    # Churn guard: one core order per ET session (never UTC-midnight keyed)
    if _core_order_exists_this_session(now, get_collection("orders")):
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "hold", now,
                            price_as_of=quote["as_of"], current_shares=current)
        return {"status": "skipped", "reason": "core_order_already_submitted_today"}

    # Incremental-margin projected heat gate (VAL-CORE-007): evaluated at the
    # SAME decision midpoint. Strict > cap blocks buys; equality passes; a
    # validated heat-reducing sell always passes even while still over cap.
    projected = evaluate_core_heat_gate(
        q=current, b=qty if side == "buy" else 0, s=qty if side == "sell" else 0,
        price=spy_price, equity=equity, target_pct=params["target_pct"],
        max_heat=params["max_heat"])
    # True projected shares for the persisted projection: current + b − s.
    projected["projected_shares"] = current + (qty if side == "buy" else 0) \
        - (qty if side == "sell" else 0)
    if not projected["ok"]:
        log.warning(f"[core] {side.upper()} blocked by heat gate: {projected['reason']}")
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "blocked_heat", now,
                            degraded_reason=projected["reason"], status="degraded",
                            price_as_of=quote["as_of"], current_shares=current,
                            projected=projected)
        return {"status": "blocked_heat", "reason": projected["reason"],
                "projected_core_heat": projected["projected_heat"]}

    # T+1 lot guard on rebalance-down sells (whole-sleeve check already passed)
    if side == "sell":
        ok, t1_msg = assert_not_day_trade(CORE_SLEEVE_SYMBOL, now)
        if not ok:
            log.warning(f"[core] rebalance-down blocked: {t1_msg}")
            _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                                False, last_rebalance, "hold_t1", now, status="deferred_t1",
                                price_as_of=quote["as_of"], current_shares=current)
            return {"status": "blocked_t1", "reason": t1_msg}

    # Sleeve-aware risk checks (SPY skips family/saturation; separate heat budget)
    signal = {"ticker": CORE_SLEEVE_SYMBOL, "decision": "BUY" if side == "buy" else "SELL",
              "latest_close": spy_price, "atr": None, "side": side}
    passed, reasons = _risk.run_all_checks(CORE_SLEEVE_SYMBOL, signal, sleeve="core")
    if not passed:
        log.warning(f"[core] {side.upper()} {qty}x SPY blocked by risk: {reasons}")
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "blocked_risk", now,
                            price_as_of=quote["as_of"], current_shares=current)
        return {"status": "blocked", "reasons": reasons}

    # Tick-valid marketable limit from the FRESH decision NBBO (never mid/market)
    limit_price = marketable_limit_from_quote(side, quote["bid"], quote["ask"])
    log.info(f"[core] {side.upper()} {qty}x SPY @ limit ${limit_price} "
             f"(regime={regime['regime']}, lev={regime['lev_target']}, reason={reason})")

    # Atomic intent + submit (crash/retry safe; at most one accepted order)
    decision_snapshot = None
    if require_decision_snapshot:
        decision_snapshot = _build_decision_snapshot(
            coid=deterministic_client_order_id(now, side),
            side=side,
            qty=qty,
            limit_price=limit_price,
            now=now,
            regime=regime,
            params=params,
            equity=equity,
            spy_price=spy_price,
            target_shares=target_shares,
            current=current,
            projected=projected,
            last_rebalance=last_rebalance,
            price_as_of=quote["as_of"],
            reason=reason,
        )
    submit = submit_core_order_atomic(
        _get_broker(), side, qty, limit_price, now, col_state, intents_col,
        get_collection("orders"), decision_snapshot=decision_snapshot,
        require_decision_snapshot=True,
    )
    coid = submit["client_order_id"]
    if submit["status"] == "pending_degraded":
        # A malformed/ambiguous/contended identity is already a public
        # pending-degraded truth from the lower resolver. Do not turn it into
        # a fresh state write or expose recomputed caller values.
        return _public_pending_result(submit, coid)
    if submit["status"] == "uncertain":
        _persist_core_state(col_state, regime, params, equity, spy_price, target_shares,
                            False, last_rebalance, "order_uncertain", now,
                            degraded_reason=f"order_intent_{submit['status']}",
                            status="degraded", price_as_of=quote["as_of"],
                            current_shares=current, projected=projected,
                            client_order_id=coid)
        return {"status": "error", "reason": f"order_intent_{submit['status']}",
                "client_order_id": coid}

    return _finalize_core_success(
        submit=submit, col_state=col_state,
        orders_col=get_collection("orders"), regime=regime, params=params,
        equity=equity, spy_price=spy_price, target_shares=target_shares,
        current=current, projected=projected, reason=reason, now=now,
        price_as_of=quote["as_of"], intents_col=intents_col,
    )
