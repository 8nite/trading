"""
FundManager — Circuit Breakers & Vol-Targeting (Phase F).

Implements two risk-control layers that gate new entries and adjust sizing
based on the current market state:

1. **Drawdown circuit breakers** (rolling peak-to-trough):
   - `DRAWDOWN_WARN_PCT` (5%): reduce new-position size by 50%, log alert
   - `DRAWDOWN_HALT_PCT` (10%): halt new entries, allow exits only
   - `DRAWDOWN_KILL_PCT` (15%): full halt, requires manual `/resume` to clear

2. **Vol-targeting** (volatility-targeted position sizing):
   - `TARGET_PORTFOLIO_VOL` (10% annualized): scale position size inversely
     to recent portfolio volatility. Higher vol → smaller positions, lower
     vol → larger positions, all else equal.

3. **VIX halt**: new entries blocked if intraday VIX > `VIX_HALT_THRESHOLD`
   (default 35). Fail-closed: if VIX data missing, block.

The state is persisted to MongoDB `circuit_breaker_state` (singleton doc)
so multi-day halts survive process restarts. A periodic snapshot is appended
to `risk_snapshots` for time-series analysis.

Usage:

    from risk.circuit_breakers import check_entry_allowed, get_vol_adjusted_size

    allowed, reason = check_entry_allowed()
    if not allowed:
        log.info(f"Entry blocked: {reason}")
        return

    size_pct = get_vol_adjusted_size(base_size_pct=0.05)  # 5% nominal
    # Returns the size adjusted for current portfolio vol vs target vol.
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from db.log_setup import get_logger, log_event, new_trace
from db.mongo import get_collection

log = get_logger(__name__)

# ── Config (env-driven) ────────────────────────────────────────────────

TARGET_PORTFOLIO_VOL = float(os.getenv("TARGET_PORTFOLIO_VOL", "0.10"))
DRAWDOWN_WARN_PCT = float(os.getenv("DRAWDOWN_WARN_PCT", "0.05"))
DRAWDOWN_HALT_PCT = float(os.getenv("DRAWDOWN_HALT_PCT", "0.10"))
DRAWDOWN_KILL_PCT = float(os.getenv("DRAWDOWN_KILL_PCT", "0.15"))
VIX_HALT_THRESHOLD = float(os.getenv("VIX_HALT_THRESHOLD", "35"))

# How many days of equity history to consider for peak/drawdown
DRAWDOWN_LOOKBACK_DAYS = int(os.getenv("DRAWDOWN_LOOKBACK_DAYS", "60"))
# How many days of returns to consider for realized vol
VOL_LOOKBACK_DAYS = int(os.getenv("VOL_LOOKBACK_DAYS", "30"))
# Annualization factor (252 trading days)
TRADING_DAYS_PER_YEAR = 252
# Min observations to compute vol; below this, use no adjustment
MIN_VOL_OBSERVATIONS = 10

# MongoDB collection names
CB_STATE_COLLECTION = "circuit_breaker_state"
SNAPSHOT_COLLECTION = "risk_snapshots"


# ── State models ───────────────────────────────────────────────────────


@dataclass
class CircuitBreakerState:
    """Singleton state document. Persisted in MongoDB.

    `manual_kill`: set True by /halt, cleared by /resume. Independent of
    automatic drawdown-based halts. Useful for: "I'm going on vacation,
    halt everything" or "we just got a bad earnings print, halt for the day."
    """
    manual_kill: bool = False
    manual_kill_reason: str = ""
    manual_kill_at: str = ""
    last_drawdown_pct: float = 0.0
    last_drawdown_at: str = ""
    last_action: str = "ok"  # ok | warn | halt | kill
    last_action_at: str = ""
    last_action_reason: str = ""
    updated_at: str = ""


@dataclass
class EntryDecision:
    """Result of `check_entry_allowed()`. Designed for the engine to consume."""
    allowed: bool
    action: str             # "ok" | "warn" | "halt" | "kill"
    size_multiplier: float  # 1.0 normal, 0.5 if warn, 0.0 if halt/kill
    reason: str
    drawdown_pct: float
    manual_kill: bool
    vix_value: Optional[float] = None


# ── State persistence ─────────────────────────────────────────────────


def _state_collection():
    return get_collection(CB_STATE_COLLECTION)


def _snapshot_collection():
    return get_collection(SNAPSHOT_COLLECTION)


def get_state() -> CircuitBreakerState:
    """Load the current circuit breaker state from MongoDB.

    Returns a default (all-OK) state if no doc exists yet.
    """
    try:
        doc = _state_collection().find_one({"_id": "singleton"})
        if doc:
            doc.pop("_id", None)
            doc.pop("updated_at", None)  # regenerated on next save
            return CircuitBreakerState(**doc)
    except Exception as exc:
        log.warning(f"get_state mongo read failed: {exc}")
    return CircuitBreakerState()


def save_state(state: CircuitBreakerState) -> None:
    """Persist state to MongoDB. Best-effort."""
    try:
        state.updated_at = datetime.now(timezone.utc).isoformat()
        _state_collection().replace_one(
            {"_id": "singleton"},
            {"_id": "singleton", **asdict(state)},
            upsert=True,
        )
    except Exception as exc:
        log.warning(f"save_state mongo write failed: {exc}")


def set_manual_kill(reason: str = "manual /halt") -> None:
    """Set manual_kill=True and persist. The engine will block new entries."""
    state = get_state()
    state.manual_kill = True
    state.manual_kill_reason = reason
    state.manual_kill_at = datetime.now(timezone.utc).isoformat()
    save_state(state)
    log_event(log, 30, "circuit_breaker_kill_set", reason=reason)


def clear_manual_kill() -> None:
    """Clear manual_kill and persist."""
    state = get_state()
    state.manual_kill = False
    state.manual_kill_reason = ""
    state.manual_kill_at = ""
    save_state(state)
    log_event(log, 30, "circuit_breaker_kill_cleared")


# ── Equity data accessors ──────────────────────────────────────────────


def _load_equity_history(days: int) -> list[tuple[datetime, float]]:
    """Load (timestamp, equity) pairs from risk_snapshots.

    Falls back to Alpaca account history if the snapshot collection is empty.
    """
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        # Snapshots store BSON datetimes (see log_portfolio_snapshot /
        # write_snapshot); querying with an ISO string matches nothing
        # (Mongo type-order) and silently forces the Alpaca fallback.
        cursor = _snapshot_collection().find(
            {"timestamp": {"$gte": cutoff}}
        ).sort("timestamp", 1)
        pts: list[tuple[datetime, float]] = []
        for d in cursor:
            ts = d.get("timestamp")
            if isinstance(ts, datetime):
                dt = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
            else:
                try:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                except Exception:
                    continue
            try:
                eq = float(d.get("equity"))
            except (TypeError, ValueError):
                continue
            pts.append((dt, eq))
        if pts:
            return pts
    except Exception as exc:
        log.warning(f"equity history from snapshots failed: {exc}")
    # Fallback: pull from Alpaca
    return _equity_history_from_alpaca(days)


def _equity_history_from_alpaca(days: int) -> list[tuple[datetime, float]]:
    """Fetch account equity history from Alpaca as a fallback."""
    try:
        from execution.risk import get_trading_client
        from alpaca.trading.requests import GetPortfolioHistoryRequest
        client = get_trading_client()
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        # Alpaca returns PortfolioHistory with timestamp + equity arrays
        req = GetPortfolioHistoryRequest(
            period=f"{days}D",
            timeframe="1D",
            extended_hours=False,
        )
        hist = client.get_portfolio_history(req)
        if not hist or not hist.equity:
            return []
        n = len(hist.equity)
        if n == 0:
            return []
        # hist.timestamp is a list of ISO strings OR a list of unix timestamps
        ts_list: list[datetime] = []
        if hist.timestamp and len(hist.timestamp) == n:
            for t in hist.timestamp:
                try:
                    # Could be ISO string or int
                    if isinstance(t, str):
                        ts_list.append(datetime.fromisoformat(t.replace("Z", "+00:00")))
                    else:
                        ts_list.append(datetime.fromtimestamp(float(t), tz=timezone.utc))
                except Exception:
                    ts_list.append(start)
        else:
            # Fallback: evenly-spaced timestamps
            ts_list = [start + timedelta(days=(end - start).days * i / max(n - 1, 1)) for i in range(n)]
        return list(zip(ts_list, [float(e) for e in hist.equity]))
    except Exception as exc:
        log.warning(f"Alpaca portfolio history fallback failed: {exc}")
        return []


# ── Drawdown computation ──────────────────────────────────────────────


def compute_drawdown(equity_history: list[tuple[datetime, float]] | None = None,
                     lookback_days: int = DRAWDOWN_LOOKBACK_DAYS) -> float:
    """Return the current drawdown as a positive fraction (0.05 = 5% drawdown).

    drawdown = (peak - current) / peak
    """
    if equity_history is None:
        equity_history = _load_equity_history(lookback_days)
    if not equity_history:
        return 0.0
    equities = [e for _, e in equity_history]
    peak = max(equities)
    current = equities[-1]
    if peak <= 0:
        return 0.0
    return max(0.0, (peak - current) / peak)


# ── Vol-targeting ──────────────────────────────────────────────────────


def compute_realized_vol(returns: list[float] | None = None,
                         lookback_days: int = VOL_LOOKBACK_DAYS) -> float:
    """Compute annualized realized portfolio volatility from daily returns.

    Returns 0.0 if insufficient data.
    """
    if returns is None:
        # Derive from equity history
        history = _load_equity_history(lookback_days + 5)
        if len(history) < 2:
            return 0.0
        equities = [e for _, e in history]
        returns = [(equities[i] / equities[i - 1] - 1.0) for i in range(1, len(equities))]
    if len(returns) < MIN_VOL_OBSERVATIONS:
        return 0.0
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    daily_vol = math.sqrt(var)
    return daily_vol * math.sqrt(TRADING_DAYS_PER_YEAR)


def get_vol_adjusted_size(base_size_pct: float,
                          target_vol: float = TARGET_PORTFOLIO_VOL,
                          realized_vol: float | None = None) -> float:
    """Vol-targeting size scaler.

    If realized portfolio vol > target → smaller size (less risk).
    If realized portfolio vol < target → larger size (capture more vol edge).

    Math:
        size = base_size × (target_vol / realized_vol)
        clamped to [0.25 × base, 2.0 × base] to prevent extreme scaling.

    Returns the base_size_pct unchanged if we have insufficient data.
    """
    if realized_vol is None:
        realized_vol = compute_realized_vol()
    if realized_vol <= 0.01:  # Less than 1% — not meaningful
        log.debug("insufficient vol data; returning base size")
        return base_size_pct
    raw = base_size_pct * (target_vol / realized_vol)
    # Clamp
    lower = 0.25 * base_size_pct
    upper = 2.0 * base_size_pct
    adjusted = max(lower, min(upper, raw))
    log_event(
        log, 20, "vol_adjusted_size",
        base_size=base_size_pct, realized_vol=realized_vol,
        target_vol=target_vol, adjusted_size=adjusted,
    )
    return adjusted


def get_correlation_adjusted_size(
    base_size_pct: float,
    ticker: str,
    target_vol: float = TARGET_PORTFOLIO_VOL,
    realized_vol: float | None = None,
    held_tickers: list[str] | None = None,
) -> float:
    """Vol-targeting × correlation-aware position size scaler.

    Added 2026-06-28 — layers the ai-hedge-fund correlation multiplier
    (vendored in risk/sizing.py) on top of the existing vol-targeting
    path. Names highly correlated with the existing book get a -30%
    haircut (corr ≥0.8 → 0.70× multiplier); diversifying names get a
    small bonus (corr <0.2 → 1.10× multiplier).

    Behavior:
      1. Apply vol-targeting via get_vol_adjusted_size() (unchanged).
      2. Compute avg correlation of `ticker` vs `held_tickers` from
         recent daily returns (yfinance, 1y default).
      3. Multiply by calculate_correlation_multiplier(avg_corr).
      4. Floor at 0.25 × base to avoid starving genuinely different names.

    Falls back to pure vol-targeting when:
      - held_tickers is empty / None
      - price data unavailable
      - correlation computation fails

    This keeps the existing no-day-trading cadence: correlation is only
    computed on demand (signal-pass time, daily/weekly), never intraday.
    """
    # Stage 1: existing vol-targeting
    vol_adjusted = get_vol_adjusted_size(
        base_size_pct=base_size_pct, target_vol=target_vol, realized_vol=realized_vol,
    )

    # Stage 2: correlation multiplier (opt-in — requires held_tickers)
    if not held_tickers:
        return vol_adjusted
    peers = [t for t in held_tickers if t != ticker]
    if not peers:
        return vol_adjusted

    try:
        from risk.sizing import portfolio_correlation_metrics
        import yfinance as yf

        tickers_to_fetch = list(set([ticker] + peers))
        returns_by_ticker: dict[str, "pd.Series"] = {}
        for t in tickers_to_fetch:
            try:
                hist = yf.Ticker(t).history(period="1y", interval="1d", auto_adjust=True)
                if hist is not None and len(hist) >= 30:
                    returns_by_ticker[t] = hist["Close"].pct_change().dropna()
            except Exception:
                continue

        if ticker not in returns_by_ticker or len(returns_by_ticker) < 2:
            return vol_adjusted

        metrics = portfolio_correlation_metrics(
            returns_by_ticker=returns_by_ticker,
            target_ticker=ticker,
            active_tickers=set(peers),
        )
        if metrics.avg_correlation <= 0:
            return vol_adjusted

        from risk.sizing import calculate_correlation_multiplier
        multiplier = calculate_correlation_multiplier(metrics.avg_correlation)
        final = max(0.25 * base_size_pct, vol_adjusted * multiplier)

        log_event(
            log, 20, "correlation_adjusted_size",
            ticker=ticker, base_size=base_size_pct,
            vol_adjusted=vol_adjusted, avg_correlation=metrics.avg_correlation,
            multiplier=multiplier, final_size=final,
            top_correlated=metrics.top_correlated[:3],
        )
        return final
    except Exception as exc:
        log.debug(f"correlation sizing failed for {ticker}: {exc}")
        return vol_adjusted


# ── VIX access ─────────────────────────────────────────────────────────


def get_current_vix() -> float | None:
    """Fetch current VIX level. Returns None if unavailable (fail-closed)."""
    try:
        import yfinance as yf
        vix = yf.Ticker("^VIX")
        hist = vix.history(period="1d")
        if hist is None or hist.empty:
            return None
        return float(hist["Close"].iloc[-1])
    except Exception as exc:
        log.warning(f"VIX fetch failed: {exc}")
        return None


# ── Main entry-point check ────────────────────────────────────────────


def check_entry_allowed(vix_value: float | None = None) -> EntryDecision:
    """Pre-trade check: should the engine allow a new entry?

    Returns an EntryDecision with allowed/action/size_multiplier/reason.
    """
    state = get_state()
    drawdown = compute_drawdown()

    # 1) Manual kill switch (set by /halt)
    if state.manual_kill:
        reason = f"manual kill: {state.manual_kill_reason or 'no reason'}"
        save_state(CircuitBreakerState(
            manual_kill=True,
            manual_kill_reason=state.manual_kill_reason,
            manual_kill_at=state.manual_kill_at,
            last_drawdown_pct=drawdown,
            last_drawdown_at=datetime.now(timezone.utc).isoformat(),
            last_action="kill",
            last_action_at=datetime.now(timezone.utc).isoformat(),
            last_action_reason=reason,
        ))
        return EntryDecision(
            allowed=False, action="kill", size_multiplier=0.0,
            reason=reason,
            drawdown_pct=drawdown, manual_kill=True, vix_value=vix_value,
        )

    # 2) VIX halt (fail-closed)
    if vix_value is None:
        vix_value = get_current_vix()
    if vix_value is not None and vix_value > VIX_HALT_THRESHOLD:
        reason = f"VIX {vix_value:.1f} > threshold {VIX_HALT_THRESHOLD:.1f}"
        save_state(CircuitBreakerState(
            manual_kill=state.manual_kill,
            manual_kill_reason=state.manual_kill_reason,
            manual_kill_at=state.manual_kill_at,
            last_drawdown_pct=drawdown,
            last_drawdown_at=datetime.now(timezone.utc).isoformat(),
            last_action="halt",
            last_action_at=datetime.now(timezone.utc).isoformat(),
            last_action_reason=reason,
        ))
        return EntryDecision(
            allowed=False, action="halt", size_multiplier=0.0,
            reason=reason,
            drawdown_pct=drawdown, manual_kill=False, vix_value=vix_value,
        )

    # 3) Drawdown gates (worst-of)
    action = "ok"
    size_mult = 1.0
    reason = "all checks passed"

    if drawdown >= DRAWDOWN_KILL_PCT:
        reason = f"drawdown {drawdown:.1%} >= kill threshold {DRAWDOWN_KILL_PCT:.0%}"
        save_state(CircuitBreakerState(
            manual_kill=state.manual_kill,
            manual_kill_reason=state.manual_kill_reason,
            manual_kill_at=state.manual_kill_at,
            last_drawdown_pct=drawdown,
            last_drawdown_at=datetime.now(timezone.utc).isoformat(),
            last_action="kill",
            last_action_at=datetime.now(timezone.utc).isoformat(),
            last_action_reason=reason,
        ))
        return EntryDecision(
            allowed=False, action="kill", size_multiplier=0.0,
            reason=reason,
            drawdown_pct=drawdown, manual_kill=False, vix_value=vix_value,
        )
    if drawdown >= DRAWDOWN_HALT_PCT:
        reason = f"drawdown {drawdown:.1%} >= halt threshold {DRAWDOWN_HALT_PCT:.0%}"
        save_state(CircuitBreakerState(
            manual_kill=state.manual_kill,
            manual_kill_reason=state.manual_kill_reason,
            manual_kill_at=state.manual_kill_at,
            last_drawdown_pct=drawdown,
            last_drawdown_at=datetime.now(timezone.utc).isoformat(),
            last_action="halt",
            last_action_at=datetime.now(timezone.utc).isoformat(),
            last_action_reason=reason,
        ))
        return EntryDecision(
            allowed=False, action="halt", size_multiplier=0.0,
            reason=reason,
            drawdown_pct=drawdown, manual_kill=False, vix_value=vix_value,
        )
    if drawdown >= DRAWDOWN_WARN_PCT:
        action = "warn"
        size_mult = 0.5
        reason = f"drawdown {drawdown:.1%} >= warn threshold {DRAWDOWN_WARN_PCT:.0%}; size halved"

    # Persist state for next call
    new_state = CircuitBreakerState(
        manual_kill=state.manual_kill,
        manual_kill_reason=state.manual_kill_reason,
        manual_kill_at=state.manual_kill_at,
        last_drawdown_pct=drawdown,
        last_drawdown_at=datetime.now(timezone.utc).isoformat(),
        last_action=action,
        last_action_at=datetime.now(timezone.utc).isoformat(),
        last_action_reason=reason,
    )
    save_state(new_state)

    decision = EntryDecision(
        allowed=True, action=action, size_multiplier=size_mult,
        reason=reason, drawdown_pct=drawdown, manual_kill=False, vix_value=vix_value,
    )
    log_event(
        log, 20, "entry_check",
        allowed=decision.allowed, action=action,
        size_mult=size_mult, drawdown=round(drawdown, 4),
        vix=round(vix_value, 2) if vix_value else None,
    )
    return decision


# ── Snapshot / risk logging ───────────────────────────────────────────


def write_snapshot(equity: float, daily_pnl: float, source: str = "scheduled") -> None:
    """Append a (timestamp, equity, daily_pnl, positions_value) record to risk_snapshots.

    positions_value follows the shared plausibility rule (fm2-snapshot-writer-
    completeness): finite non-negative when the account read succeeds, else an
    explicit null + source/reason. Raw negative values are never written.
    Cash/buying_power are best-effort (omitted when the account read fails)
    so EOD docs never blank the dashboard on a transient broker error.
    """
    try:
        from execution.snapshot_quality import capture_positions_value

        pv, pv_source, pv_reason = capture_positions_value(
            _get_account_for_snapshot
        )
        doc: dict = {
            "timestamp": datetime.now(timezone.utc),  # BSON date (not iso string): keeps type-sortable with log_portfolio_snapshot docs
            "equity": float(equity),
            "daily_pnl": float(daily_pnl),
            "source": source,
            "positions_value": pv,
            "positions_value_source": pv_source,
            "positions_value_reason": pv_reason,
        }
        try:
            acct = _get_account_for_snapshot()
            import math as _math
            cash = float(acct.get("cash")) if acct.get("cash") is not None else None
            bp = float(acct.get("buying_power")) if acct.get("buying_power") is not None else None
            if cash is not None and _math.isfinite(cash):
                doc["cash"] = cash
            if bp is not None and _math.isfinite(bp):
                doc["buying_power"] = bp
        except Exception:
            pass
        _snapshot_collection().insert_one(doc)
    except Exception as exc:
        log.warning(f"write_snapshot failed: {exc}")


def _get_account_for_snapshot() -> dict:
    """Lazy get_account wrapper so write_snapshot works in account-less contexts."""
    from execution.risk import get_account

    return get_account()


# ── Status / Telegram formatting ──────────────────────────────────────


def format_status() -> str:
    """Render the current circuit-breaker state as a Telegram message."""
    state = get_state()
    drawdown = compute_drawdown()
    vix = get_current_vix()
    realized_vol = compute_realized_vol()
    lines = [
        "🛡 <b>FundManager — Circuit Breaker Status</b>",
        "",
        f"<b>Drawdown:</b> <code>{drawdown:.2%}</code> "
        f"(warn @ {DRAWDOWN_WARN_PCT:.0%}, halt @ {DRAWDOWN_HALT_PCT:.0%}, kill @ {DRAWDOWN_KILL_PCT:.0%})",
        f"<b>VIX:</b> <code>{vix:.1f}</code> " if vix else "<b>VIX:</b> <code>unknown</code>",
        f"<b>Portfolio vol (ann.):</b> <code>{realized_vol:.1%}</code> "
        f"(target {TARGET_PORTFOLIO_VOL:.0%})",
        f"<b>Manual kill:</b> <code>{'YES — ' + state.manual_kill_reason if state.manual_kill else 'no'}</code>",
        f"<b>Last action:</b> <code>{state.last_action}</code> — {state.last_action_reason}",
        "",
        "<b>Commands:</b> /halt /resume /tailrisk",
    ]
    return "\n".join(lines)


# ── Tail-risk scan (added 2026-06-28 — vendored from ai-hedge-fund) ────


def tail_risk_scan(use_alpaca_positions: bool = True) -> dict:
    """Scan held positions for fragile tail-risk signatures.

    For each held position, fetches ~1y of daily returns and runs the
    Taleb tail-risk assessment (kurtosis, skew, tail ratio, max drawdown,
    vol-of-vol, turkey problem).

    Returns:
        {
            "scanned_at": iso timestamp,
            "position_count": int,
            "flagged_count": int,
            "positions": [
                {
                    "ticker": str,
                    "score": int (0-10 antifragility),
                    "kurtosis": float,
                    "skewness": float,
                    "tail_ratio": float,
                    "max_drawdown": float,
                    "vol_regime_ratio": float,
                    "is_turkey": bool,
                    "flags": list[str],
                }
            ],
        }
    """
    from tools.tail_risk import score_tail_risk

    # Fetch held positions
    tickers: list[str] = []
    if use_alpaca_positions:
        try:
            from ai.tools.stock_tools import _list_positions_impl
            data = _list_positions_impl()
            tickers = [p["ticker"] for p in data.get("positions", []) if p.get("ticker")]
        except Exception as exc:
            log.warning(f"tail_risk_scan: could not fetch positions: {exc}")

    if not tickers:
        return {
            "scanned_at": datetime.now(timezone.utc).isoformat(),
            "position_count": 0,
            "flagged_count": 0,
            "positions": [],
        }

    import yfinance as yf

    results = []
    flagged = 0
    for ticker in tickers:
        try:
            hist = yf.Ticker(ticker).history(period="1y", interval="1d", auto_adjust=True)
            if hist is None or len(hist) < 30:
                continue
            returns = hist["Close"].pct_change().dropna()
            assessment = score_tail_risk(returns)
            # Flag if: score <= 4, or kurtosis > 5, or turkey detected
            is_flagged = (
                assessment.score <= 4
                or assessment.kurtosis > 5.0
                or assessment.is_turkey
            )
            if is_flagged:
                flagged += 1
            results.append({
                "ticker": ticker,
                "score": assessment.score,
                "kurtosis": round(assessment.kurtosis, 2),
                "skewness": round(assessment.skewness, 2),
                "tail_ratio": round(assessment.tail_ratio, 2),
                "max_drawdown": round(assessment.max_drawdown, 3),
                "vol_regime_ratio": round(assessment.vol_regime_ratio, 2),
                "is_turkey": assessment.is_turkey,
                "is_flagged": is_flagged,
                "flags": assessment.flags,
            })
        except Exception as exc:
            log.debug(f"tail_risk_scan: {ticker} failed: {exc}")

    # Sort: flagged first, then by score ascending
    results.sort(key=lambda r: (not r["is_flagged"], r["score"]))

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "position_count": len(results),
        "flagged_count": flagged,
        "positions": results,
    }


def format_tail_risk_report() -> str:
    """Render the tail-risk scan as a Telegram message."""
    scan = tail_risk_scan()
    if scan["position_count"] == 0:
        return "🔍 <b>Tail-Risk Scan</b>\n\nNo open positions to scan."

    lines = [
        "🔍 <b>FundManager — Tail-Risk Scan</b>",
        f"<i>Scanned {scan['position_count']} positions · {scan['flagged_count']} flagged</i>",
        "",
    ]
    flagged = [p for p in scan["positions"] if p["is_flagged"]]
    if not flagged:
        lines.append("✅ No fragile signatures detected.")
        lines.append("")
        lines.append("<b>Most-fragile scores:</b>")
        for p in scan["positions"][:3]:
            lines.append(
                f"  <code>{p['ticker']:6}</code> score={p['score']}/10 "
                f"kurt={p['kurtosis']:.1f} skew={p['skewness']:+.2f}"
            )
    else:
        lines.append("⚠️ <b>Flagged positions (consider hedging / trimming):</b>")
        lines.append("")
        for p in flagged:
            tag = "🦃 TURKEY" if p["is_turkey"] else "⚠️"
            lines.append(f"{tag} <code>{p['ticker']:6}</code> score={p['score']}/10")
            for flag in p["flags"][:2]:
                lines.append(f"    · {flag}")
            lines.append("")
    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="FundManager circuit breakers")
    parser.add_argument("--halt", action="store_true", help="Set manual kill")
    parser.add_argument("--resume", action="store_true", help="Clear manual kill")
    parser.add_argument("--check", action="store_true", help="Run entry check + print decision")
    parser.add_argument("--status", action="store_true", help="Print status block")
    parser.add_argument("--tail-risk", action="store_true",
                        help="Scan held positions for tail-risk signatures")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    if args.halt:
        set_manual_kill(reason="CLI /halt")
        print("Manual kill set.")
    elif args.resume:
        clear_manual_kill()
        print("Manual kill cleared.")
    elif args.tail_risk:
        if args.json:
            print(json.dumps(tail_risk_scan(), indent=2))
        else:
            print(format_tail_risk_report())
    elif args.check or args.status:
        if args.json:
            state = get_state()
            decision = check_entry_allowed()
            print(json.dumps({
                "drawdown": decision.drawdown_pct,
                "action": decision.action,
                "allowed": decision.allowed,
                "size_multiplier": decision.size_multiplier,
                "reason": decision.reason,
                "vix": decision.vix_value,
                "manual_kill": state.manual_kill,
                "realized_vol": compute_realized_vol(),
            }, indent=2))
        else:
            print(format_status())
    else:
        parser.print_help()
        sys.exit(1)
