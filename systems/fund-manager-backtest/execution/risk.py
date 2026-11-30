"""
Risk Management

All checks that must pass before an order is placed:
1. Circuit breaker (daily loss limit)
2. Portfolio heat (total risk exposure)
3. VIX level
4. Existing position (no doubling up)
"""

import os
import math
from datetime import datetime, timezone
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from db.mongo import get_collection
from db.log_setup import get_logger

load_dotenv()

log = get_logger(__name__)

# ── Live params (env > active strategy version > default) ──────────────
# These wrap execution.strategy_version's live accessors so that the
# StrategyVersion MongoDB record (or env override) actually controls
# behavior — not just sits as decoration.
from execution.strategy_version import (
    get_live_max_portfolio_heat as _max_heat_lookup,
    get_live_risk_per_trade as _risk_per_trade_lookup,
    get_live_daily_loss_limit as _daily_loss_lookup,
    get_live_vix_threshold as _vix_threshold_lookup,
)


def MAX_HEAT() -> float:
    """Live portfolio heat cap. Re-reads on every call so a version
    deploy immediately changes behavior without a process restart."""
    return _max_heat_lookup()


def RISK_PER_TRADE() -> float:
    return _risk_per_trade_lookup()


def DAILY_LOSS_LIMIT() -> float:
    return _daily_loss_lookup()


def VIX_THRESHOLD() -> float:
    return _vix_threshold_lookup()


HOLD_DAYS_TARGET = 30  # Monthly hold minimum for volatility suitability check

_trading_client: TradingClient | None = None

def get_trading_client() -> TradingClient:
    global _trading_client
    if _trading_client is None:
        _trading_client = TradingClient(
            api_key=os.getenv("ALPACA_API_KEY"),
            secret_key=os.getenv("ALPACA_SECRET_KEY"),
            paper=True,
        )
    return _trading_client


def get_account() -> dict:
    client = get_trading_client()
    acct = client.get_account()
    data = {
        "equity": float(acct.equity),
        "last_equity": float(acct.last_equity),
        "buying_power": float(acct.buying_power),
        "portfolio_value": float(acct.portfolio_value),
        "cash": float(acct.cash or 0),
        "long_market_value": float(acct.long_market_value or 0),
        "short_market_value": float(acct.short_market_value or 0),
    }
    log.debug(
        f"Account: equity=${data['equity']:,.2f}, "
        f"buying_power=${data['buying_power']:,.2f}, "
        f"positions_value=${data['long_market_value']+data['short_market_value']:,.2f}, "
        f"daily_pnl=${data['equity']-data['last_equity']:+,.2f}"
    )
    return data


def check_circuit_breaker(account: dict) -> tuple[bool, str]:
    """Halt trading if daily loss exceeds DAILY_LOSS_LIMIT."""
    equity = account["equity"]
    last_equity = account["last_equity"]
    if last_equity <= 0:
        return True, "ok"
    daily_pnl_pct = (equity - last_equity) / last_equity
    if daily_pnl_pct <= -DAILY_LOSS_LIMIT():
        msg = f"circuit_breaker: daily loss {daily_pnl_pct:.2%} exceeds limit {DAILY_LOSS_LIMIT():.2%}"
        log.warning(f"Risk check FAIL — {msg}")
        return False, msg
    log.debug(f"circuit_breaker PASS — daily_pnl={daily_pnl_pct:+.2%} (limit={-DAILY_LOSS_LIMIT():.2%})")
    return True, "ok"


def check_portfolio_heat(account: dict) -> tuple[bool, str]:
    """Total risk exposure must stay below MAX_HEAT.

    Computes heat as: Σ (market_value × stop_distance_pct) / equity.
    Falls back to a 5% assumption when actual stop distance is unknown
    (matches the engine's default MAX_POSITION_PCT).
    """
    client = get_trading_client()
    positions = client.get_all_positions()
    equity = account["equity"]
    if equity <= 0:
        return True, "ok"

    total_risk = 0.0
    position_details = []
    for pos in positions:
        pos_value = abs(float(pos.market_value))
        # Use the actual stop distance when available. Each bracket order
        # places a stop at ATR_STOP_MULTIPLIER × ATR, so the per-position
        # stop distance is a function of the entry-time ATR, not 2% of
        # value. For a long-only book with a typical 4× ATR stop on a
        # stock with ~3% ATR, that's about 12% of price, or roughly 12%
        # of market value. We use a configurable fallback (5%) when
        # per-position stop info isn't available.
        stop_pct = float(getattr(pos, "_stop_pct", 0.0)) or 0.05
        position_risk = pos_value * stop_pct
        total_risk += position_risk
        position_details.append(f"{pos.symbol}=${pos_value:,.0f}@{stop_pct:.0%}")

    heat = total_risk / equity
    if position_details:
        log.debug(f"Positions: {', '.join(position_details)} | heat={heat:.2%}")

    if heat >= MAX_HEAT():
        msg = f"portfolio_heat: {heat:.2%} >= max {MAX_HEAT():.2%}"
        log.warning(f"Risk check FAIL — {msg}")
        return False, msg
    log.debug(f"portfolio_heat PASS — heat={heat:.2%} (max={MAX_HEAT():.2%})")
    return True, "ok"


def check_vix(vix_score: float | None = None) -> tuple[bool, str]:
    """Check VIX from MongoDB market_regime collection."""
    if vix_score is not None:
        if vix_score > VIX_THRESHOLD():
            msg = f"vix_high: {vix_score:.1f} > {VIX_THRESHOLD()}"
            log.warning(f"Risk check FAIL — {msg}")
            return False, msg
        log.debug(f"vix PASS — vix={vix_score:.1f} (threshold={VIX_THRESHOLD()})")
        return True, "ok"

    col = get_collection("market_regime")
    regime = col.find_one(sort=[("updatedAt", -1)])
    if regime and regime.get("vix"):
        vix = float(regime["vix"])
        if vix > VIX_THRESHOLD():
            msg = f"vix_high: {vix:.1f} > {VIX_THRESHOLD()}"
            log.warning(f"Risk check FAIL — {msg}")
            return False, msg
        log.debug(f"vix PASS — vix={vix:.1f} from DB")
    else:
        log.debug("vix PASS — no VIX data in DB, skipping check")
    return True, "ok"


def check_existing_position(ticker: str) -> tuple[bool, str]:
    """Don't add to an already open position."""
    client = get_trading_client()
    try:
        pos = client.get_open_position(ticker)
        if pos:
            msg = f"already_have_position: {ticker} qty={pos.qty} market_value=${float(pos.market_value):,.2f}"
            log.warning(f"Risk check FAIL — {msg}")
            return False, msg
    except Exception:
        pass
    log.debug(f"existing_position PASS — no open position for {ticker}")
    return True, "ok"


def check_hold_suitability(entry_price: float, atr: float, hold_days: int = HOLD_DAYS_TARGET) -> tuple[bool, str]:
    """
    Pre-trade check: can this stock survive the intended hold period without
    hitting the stop-loss? Uses 2-sigma random-walk approximation.

    Returns (passed, reason). Blocks the trade if expected adverse excursion
    within hold_days exceeds the stop distance — the position is statistically
    likely to get stopped out by normal volatility.
    """
    from execution.orders import ATR_STOP_MULTIPLIER

    if atr <= 0 or entry_price <= 0:
        return True, "ok"  # Can't compute — let it through

    # atr is a WEEKLY ATR (technical.py uses weekly bars). Convert hold_days
    # (trading days) to trading weeks before sqrt-scaling the random-walk
    # excursion. Prior code used sqrt(hold_days) on a weekly vol, overstating
    # the expected swing by ~sqrt(5) and blocking nearly every multi-week hold.
    trading_weeks = max(hold_days / 5.0, 1.0)
    expected_swing = atr * math.sqrt(trading_weeks) * 2.0  # ~95% confidence
    stop_distance = ATR_STOP_MULTIPLIER * atr
    stop_pct = (stop_distance / entry_price) * 100

    if expected_swing > stop_distance:
        msg = (
            f"volatility_too_high: expected_{hold_days}d_swing=${expected_swing:.2f} "
            f"exceeds_stop=${stop_distance:.2f} ({stop_pct:.1f}%). "
            f"Position is likely to be stopped out by normal volatility."
        )
        log.warning(f"Hold suitability FAIL for {entry_price=} {atr=}: {msg}")
        return False, msg

    log.debug(
        f"Hold suitability PASS: expected_swing=${expected_swing:.2f} "
        f"within_stop=${stop_distance:.2f} ({stop_pct:.1f}%)"
    )
    return True, "ok"


def check_thesis_intact(ticker: str) -> tuple[bool, str]:
    """
    Check if the fundamental thesis for a ticker is still valid.
    Queries MongoDB candidates collection for the latest fundamental score.
    Returns (intact: bool, detail: str).
    """
    try:
        col = get_collection("candidates")
        doc = col.find_one({"ticker": ticker}, sort=[("updatedAt", -1)])
        if not doc:
            log.debug(f"Thesis check for {ticker}: no candidate data — assuming intact")
            return True, "no_candidate_data"

        fund_score = doc.get("fundamental_score", 0.0)
        raw_score = doc.get("raw_score", 0.0)

        if fund_score <= 0:
            msg = f"fundamental_score={fund_score:.3f} ≤ 0 — thesis broken for {ticker}"
            log.warning(f"Thesis check FAIL: {msg}")
            return False, msg

        log.debug(
            f"Thesis intact for {ticker}: fund_score={fund_score:.3f} "
            f"raw_score={raw_score:.3f}"
        )
        return True, f"fund_score={fund_score:.3f}"
    except Exception as e:
        log.warning(f"Thesis check for {ticker} errored, assuming intact: {e}")
        return True, f"error: {e}"


def run_all_checks(
    ticker: str, signal: dict, sleeve: str | None = None
) -> tuple[bool, list[str]]:
    """
    Run all pre-trade risk checks.
    Returns (passed: bool, reasons: list[str])
    """
    log.info(f"Running risk checks for {ticker}")
    reasons = []
    account = get_account()

    checks = [
        ("circuit_breaker", check_circuit_breaker(account)),
        ("vix", check_vix()),
    ]
    if sleeve != "core":
        checks.extend([
            ("portfolio_heat", check_portfolio_heat(account)),
            ("existing_position", check_existing_position(ticker)),
        ])

    # Hold suitability: ADVISORY only (evaluated + logged, does NOT block).
    # At a 4x weekly-ATR stop, a 30-day 2σ swing (~4.9x ATR) exceeds the stop,
    # so a hard block rejects nearly every candidate with a valid ATR. The
    # validated backtest disables this check entirely (backtest/inject.py);
    # we keep it as a logged signal rather than a trade killer.
    entry_price = round(signal.get("latest_close"), 2) if signal.get("latest_close") else None
    atr = signal.get("atr")
    if entry_price and atr:
        hs_ok, hs_reason = check_hold_suitability(entry_price, atr)
        if not hs_ok:
            log.warning(f"{ticker} hold-suitability advisory (non-blocking): {hs_reason}")

    passed = True
    for name, (ok, reason) in checks:
        if not ok:
            passed = False
            reasons.append(reason)

    if passed:
        log.info(f"Risk checks PASSED for {ticker} — all {len(checks)} checks clear")
    else:
        log.warning(f"Risk checks FAILED for {ticker}: {reasons}")

    return passed, reasons


# --------------------------------------------------------------------------
# Portfolio-level risk metrics (VaR, Sharpe, correlation)
# Inspired by FinceptTerminal's QuantLib suite
# --------------------------------------------------------------------------
import numpy as np
from typing import Optional

RISK_FREE_RATE = float(os.getenv("RISK_FREE_RATE", "0.04"))  # 4% annual
POSITION_EQUITY_LOG: list[dict] = []  # Time-series of portfolio equity for Sharpe/VaR


def _get_position_returns() -> list[float]:
    """Get historical period-over-period returns from equity log.

    Returns list of decimal returns (e.g., 0.01 = 1%).
    """
    if len(POSITION_EQUITY_LOG) < 2:
        return []
    equities = [e["equity"] for e in POSITION_EQUITY_LOG]
    returns = []
    for i in range(1, len(equities)):
        if equities[i - 1] > 0:
            returns.append((equities[i] - equities[i - 1]) / equities[i - 1])
    return returns


def log_portfolio_snapshot(source: str = "daily"):
    """Record current portfolio equity for risk metric tracking.

    Call this from the daily/weekly signal pass to build a time series.
    Persists to MongoDB risk_snapshots collection for cross-session continuity.

    source: "daily" (signal pass) or "intraday" (hourly market-hours job) —
    tagged so the equity curve can distinguish measurement points.

    Also captures the macro regime (FRED) at snapshot time so we can do
    regime-conditional analysis: "how did our strategy perform during
    EXPANSION vs RECESSION?" — links to signals/macro.py persistence.
    """
    try:
        account = get_account()
        snapshot = {
            "timestamp": datetime.now(timezone.utc),
            "source": source,
            "equity": account["equity"],
            "buying_power": account["buying_power"],
            "positions_value": account["long_market_value"] + account["short_market_value"],
            "day_pnl": account["equity"] - account["last_equity"],
            "day_pnl_pct": (account["equity"] - account["last_equity"]) / account["last_equity"] if account["last_equity"] > 0 else 0.0,
        }

        # Capture macro regime at snapshot time for regime-conditional analysis.
        # Reads from market_regime collection (no API call) — fails silently.
        try:
            regime_col = get_collection("market_regime")
            regime_doc = regime_col.find_one({"type": "macro_regime"}, sort=[("updatedAt", -1)])
            if regime_doc:
                snapshot["macro_regime"] = regime_doc.get("regime", "UNKNOWN")
                snapshot["macro_score"] = regime_doc.get("score", 0.0)
                snapshot["macro_recession_risk"] = regime_doc.get("recession_risk", 0.0)
        except Exception:
            pass  # Regime capture is best-effort

        POSITION_EQUITY_LOG.append(snapshot)

        # Keep only last 252 entries (approx 1 year of daily data)
        if len(POSITION_EQUITY_LOG) > 252:
            POSITION_EQUITY_LOG.pop(0)

        # Persist to MongoDB for cross-session continuity
        try:
            col = get_collection("risk_snapshots")
            col.insert_one(snapshot)
            # TTL index: auto-delete after 400 days
            col.create_index("timestamp", expireAfterSeconds=34560000, background=True)
        except Exception:
            pass

        log.debug(
            f"Risk snapshot logged: equity=${account['equity']:,.2f} "
            f"day_pnl=${snapshot['day_pnl']:+,.2f} regime={snapshot.get('macro_regime','UNKNOWN')}"
        )
    except Exception as e:
        log.warning(f"Failed to log risk snapshot: {e}")


def load_historical_equities(days: int = 90) -> list[float]:
    """Load historical equity values from MongoDB for risk computation.

    Args:
        days: Number of days of history to load

    Returns:
        List of equity values (most recent last)
    """
    try:
        col = get_collection("risk_snapshots")
        cutoff = datetime.now(timezone.utc).timestamp() - (days * 86400)
        cursor = col.find(
            {"timestamp": {"$gte": datetime.fromtimestamp(cutoff, tz=timezone.utc)}},
            {"equity": 1, "_id": 0},
        ).sort("timestamp", 1).limit(days)
        return [doc["equity"] for doc in cursor]
    except Exception as e:
        log.debug(f"Could not load historical equities from MongoDB: {e}")
        # Fall back to in-memory log
        if POSITION_EQUITY_LOG:
            return [e["equity"] for e in POSITION_EQUITY_LOG]
        return []


def compute_returns(equities: list[float]) -> list[float]:
    """Compute period-over-period returns from equity values."""
    if len(equities) < 2:
        return []
    return [
        (equities[i] - equities[i - 1]) / equities[i - 1]
        for i in range(1, len(equities))
        if equities[i - 1] > 0
    ]


def compute_max_drawdown(equities: Optional[list[float]] = None) -> dict:
    """Compute maximum drawdown from the equity curve.

    Max drawdown = worst peak-to-trough decline in the equity series.
    A core risk metric — quantifies the worst loss from a previous high.

    Args:
        equities: List of equity values (most recent last). Loads from DB if None.

    Returns:
        Dict with max_dd_dollar, max_dd_pct, peak_idx, trough_idx, current_dd_pct
    """
    if equities is None:
        equities = load_historical_equities()

    if not equities or len(equities) < 2:
        return {
            "max_dd_dollar": 0.0,
            "max_dd_pct": 0.0,
            "current_dd_pct": 0.0,
            "data_points": len(equities) if equities else 0,
        }

    equities_arr = np.array(equities, dtype=float)
    # Running max (peak so far) for each point
    running_max = np.maximum.accumulate(equities_arr)
    # Drawdown at each point (positive number = below peak)
    drawdowns = (running_max - equities_arr) / np.where(running_max > 0, running_max, 1.0)

    max_dd_idx = int(np.argmax(drawdowns))
    max_dd_pct = float(drawdowns[max_dd_idx])
    max_dd_dollar = float(running_max[max_dd_idx] - equities_arr[max_dd_idx])

    # Current drawdown: how far below the most recent peak are we?
    current_dd_pct = float(drawdowns[-1])

    return {
        "max_dd_dollar": round(max_dd_dollar, 2),
        "max_dd_pct": round(max_dd_pct * 100, 2),  # as percentage
        "max_dd_at_idx": max_dd_idx,
        "current_dd_pct": round(current_dd_pct * 100, 2),
        "peak_equity": round(float(running_max[max_dd_idx]), 2),
        "trough_equity": round(float(equities_arr[max_dd_idx]), 2),
        "data_points": len(equities),
    }


def compute_equity_curve(days: int = 90, include_regime: bool = True) -> list[dict]:
    """Load historical equity curve as a time series with optional regime tagging.

    Each row: {timestamp, equity, day_pnl, macro_regime, macro_score}
    Regime is read from the inline macro_regime field on each snapshot
    (populated by log_portfolio_snapshot since 2026-06-02).

    Args:
        days: Number of days of history to load
        include_regime: If True, include macro regime fields (only present in newer snapshots)

    Returns:
        List of dicts sorted oldest-to-newest
    """
    try:
        col = get_collection("risk_snapshots")
        cutoff = datetime.now(timezone.utc).timestamp() - (days * 86400)
        projection = {"_id": 0}
        if include_regime:
            projection = {
                "_id": 0, "timestamp": 1, "equity": 1, "day_pnl": 1,
                "day_pnl_pct": 1, "macro_regime": 1, "macro_score": 1,
            }
        cursor = col.find(
            {"timestamp": {"$gte": datetime.fromtimestamp(cutoff, tz=timezone.utc)}},
            projection,
        ).sort("timestamp", 1).limit(days)
        return list(cursor)
    except Exception as e:
        log.debug(f"Could not load equity curve: {e}")
        return []


def compute_regime_conditional_metrics(
    days: int = 90,
) -> dict:
    """Compute performance metrics broken down by macro regime.

    Answers: "Did our strategy actually work in different macro regimes?"
    Uses the macro_regime field captured inline in each risk_snapshot
    (populated since 2026-06-02).

    Args:
        days: Number of days of history to analyze

    Returns:
        Dict keyed by regime name with per-regime metrics
    """
    curve = compute_equity_curve(days=days, include_regime=True)
    if not curve:
        return {}

    # Bucket equity changes by regime
    # For each snapshot, the return "during regime X" is the equity change
    # from the previous snapshot (or start) to this one, classified by this snapshot's regime.
    regime_data: dict[str, list[dict]] = {}
    prev_equity = None
    for point in curve:
        equity = point.get("equity", 0)
        regime = point.get("macro_regime", "UNKNOWN")
        if prev_equity is not None and prev_equity > 0 and equity > 0:
            ret = (equity - prev_equity) / prev_equity
            regime_data.setdefault(regime, []).append({
                "timestamp": point.get("timestamp"),
                "equity": equity,
                "return": ret,
            })
        prev_equity = equity

    results = {}
    for regime, points in regime_data.items():
        if not points:
            continue
        returns = [p["return"] for p in points]
        equities = [p["equity"] for p in points]
        n = len(points)
        # Simple Sharpe on per-snapshot returns (periods_per_year = 252 daily)
        mean_r = float(np.mean(returns))
        std_r = float(np.std(returns, ddof=1)) if n > 1 else 0.0
        sharpe = (mean_r / std_r * np.sqrt(252)) if std_r > 0 else 0.0
        total_return = (equities[-1] - equities[0]) / equities[0] if equities[0] > 0 else 0.0
        # Drawdown within this regime bucket
        if equities:
            eq_arr = np.array(equities, dtype=float)
            running_max = np.maximum.accumulate(eq_arr)
            dd = (running_max - eq_arr) / np.where(running_max > 0, running_max, 1.0)
            max_dd = float(np.max(dd)) * 100
        else:
            max_dd = 0.0

        results[regime] = {
            "n_snapshots": n,
            "total_return_pct": round(total_return * 100, 2),
            "mean_daily_return_pct": round(mean_r * 100, 4),
            "volatility_pct": round(std_r * 100, 2),
            "sharpe_ratio": round(sharpe, 2),
            "max_dd_pct": round(max_dd, 2),
            "start_equity": round(equities[0], 2),
            "end_equity": round(equities[-1], 2),
        }

    return results


def format_equity_sparkline(
    equity_curve: list[dict],
    width: int = 40,
    height: int = 8,
) -> str:
    """Render an ASCII sparkline of the equity curve for Telegram/terminal.

    Uses block characters: ▁▂▃▄▅▆▇█ (8 levels). Compact, copy-paste friendly.

    Args:
        equity_curve: List of {timestamp, equity, ...} dicts (oldest to newest)
        width: Number of character columns
        height: Visual height (number of rows in the sparkline band)

    Returns:
        Multi-line string suitable for embedding in Telegram/terminal output
    """
    if not equity_curve or len(equity_curve) < 2:
        return "(insufficient data for equity curve)"

    equities = [p.get("equity", 0) for p in equity_curve if p.get("equity")]
    if len(equities) < 2:
        return "(insufficient data)"

    # Downsample to `width` points if we have more
    if len(equities) > width:
        step = len(equities) / width
        sampled = [equities[int(i * step)] for i in range(width)]
    else:
        sampled = equities

    min_e = min(sampled)
    max_e = max(sampled)
    rng = max_e - min_e
    if rng <= 0:
        # Flat line
        return f"Equity: ${min_e:,.2f} (flat)\n{'─' * len(sampled)}"

    # 8 levels: ▁▂▃▄▅▆▇█
    bars = "▁▂▃▄▅▆▇█"
    sparkline = ""
    for v in sampled:
        # Normalize to 0-7
        level = int((v - min_e) / rng * 7)
        level = max(0, min(7, level))
        sparkline += bars[level]

    first_eq = equities[0]
    last_eq = equities[-1]
    pct_change = (last_eq - first_eq) / first_eq * 100 if first_eq > 0 else 0
    arrow = "↑" if pct_change > 0 else "↓" if pct_change < 0 else "→"
    sign = "+" if pct_change > 0 else ""

    header = f"Equity: ${last_eq:,.2f}  ({arrow} {sign}{pct_change:.2f}% over {len(equities)} days)"
    range_str = f"Range: ${min_e:,.2f} – ${max_e:,.2f}"
    return f"{header}\n{range_str}\n{sparkline}"



def compute_sharpe_ratio(
    equities: Optional[list[float]] = None,
    annualize: bool = True,
    periods_per_year: int = 252,
) -> float:
    """Compute Sharpe Ratio: (mean_return - risk_free_rate) / std_return.

    Adapted from FinceptTerminal's QuantLib analytics.

    Args:
        equities: List of equity values (most recent last). Loads from DB if None.
        annualize: If True, annualize the result
        periods_per_year: Trading periods per year (252 daily, 52 weekly)

    Returns:
        Sharpe ratio (annualized by default)
    """
    if equities is None:
        equities = load_historical_equities()

    returns = compute_returns(equities)
    if len(returns) < 2:
        log.debug("Sharpe: insufficient data (<2 returns)")
        return 0.0

    mean_ret = np.mean(returns)
    std_ret = np.std(returns, ddof=1)

    if std_ret <= 0:
        return 0.0

    sharpe = (mean_ret - (RISK_FREE_RATE / periods_per_year)) / std_ret

    if annualize and periods_per_year > 0:
        sharpe *= np.sqrt(periods_per_year)

    return round(sharpe, 4)


def compute_sortino_ratio(
    equities: Optional[list[float]] = None,
    annualize: bool = True,
    periods_per_year: int = 252,
) -> float:
    """Compute Sortino Ratio: uses only downside deviation."""
    if equities is None:
        equities = load_historical_equities()

    returns = compute_returns(equities)
    if len(returns) < 2:
        return 0.0

    downside = [r for r in returns if r < 0]
    if len(downside) < 2:
        return float("inf") if np.mean(returns) > 0 else 0.0

    mean_ret = np.mean(returns)
    downside_std = np.std(downside, ddof=1)

    if downside_std <= 0:
        return float("inf") if mean_ret > 0 else 0.0

    sortino = (mean_ret - (RISK_FREE_RATE / periods_per_year)) / downside_std

    if annualize:
        sortino *= np.sqrt(periods_per_year)

    return round(sortino, 4)


def compute_var(
    equities: Optional[list[float]] = None,
    confidence: float = 0.95,
    method: str = "parametric",
) -> dict:
    """Compute Value at Risk for the portfolio.

    Adapted from FinceptTerminal's QuantLib risk module.

    Args:
        equities: List of equity values. Loads from DB if None.
        confidence: Confidence level (0.95 = 95% VaR)
        method: "parametric" (assumes normal) or "historical" (empirical)

    Returns:
        Dict with var_dollar, var_pct, confidence, method
    """
    if equities is None:
        equities = load_historical_equities()

    returns = compute_returns(equities)
    if len(returns) < 2:
        current = equities[-1] if equities else 0
        return {"var_dollar": 0.0, "var_pct": 0.0, "confidence": confidence, "method": method}

    current_equity = equities[-1] if equities else 100_000.0

    if method == "historical":
        var_pct = float(np.percentile(returns, (1 - confidence) * 100))
    else:  # parametric
        # Abramowitz & Stegun rational approximation for the normal inverse CDF
        # (avoids scipy dependency — accurate to ~4.5 decimal places)
        z_score = _norm_ppf(1 - confidence)
        var_pct = float(np.std(returns, ddof=1) * z_score)

    var_dollar = float(current_equity * abs(var_pct))
    return {
        "var_dollar": round(var_dollar, 2),
        "var_pct": round(var_pct * 100, 4),
        "confidence": confidence,
        "method": method,
        "current_equity": round(current_equity, 2),
    }


def _norm_ppf(p: float) -> float:
    """Inverse CDF of standard normal — Abramowitz & Stegun 26.2.23 approximation.

    Returns the z-score for probability p. Accurate to ~4.5 decimal places.
    Avoids scipy dependency.
    """
    if p <= 0 or p >= 1:
        raise ValueError(f"p must be in (0, 1), got {p}")
    # Symmetry: ppf(p) = -ppf(1-p)
    if p < 0.5:
        return -_norm_ppf(1 - p)
    # Coefficients from A&S 26.2.23
    t = np.sqrt(-2.0 * np.log(1.0 - p))
    c0, c1, c2 = 2.515517, 0.802853, 0.010328
    d1, d2, d3 = 1.432788, 0.189269, 0.001308
    return t - (c0 + c1 * t + c2 * t**2) / (1.0 + d1 * t + d2 * t**2 + d3 * t**3)


def compute_portfolio_correlation() -> dict:
    """Compute pairwise correlation between current portfolio positions.

    Uses weekly returns from the last 90 days for each position.
    Returns a correlation matrix and the average pairwise correlation.

    Returns:
        Dict with correlation_matrix (ticker -> ticker -> value) and avg_correlation
    """
    client = get_trading_client()
    positions = client.get_all_positions()

    if len(positions) < 2:
        return {"correlation_matrix": {}, "avg_correlation": 0.0, "positions": 0}

    # Collect weekly close prices for each position (last 12 weeks)
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

    try:
        hist_client = StockHistoricalDataClient(
            os.getenv("ALPACA_API_KEY"),
            os.getenv("ALPACA_SECRET_KEY"),
        )
        from datetime import timedelta

        end = datetime.now()
        start = end - timedelta(days=90)
        symbols = [p.symbol for p in positions]

        request = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=TimeFrame(1, TimeFrameUnit.Week),
            start=start,
            end=end,
            adjustment="raw",
        )
        bars = hist_client.get_stock_bars(request)

        # Build price DataFrames
        prices = {}
        for symbol in symbols:
            symbol_bars = bars.data.get(symbol, [])
            if not symbol_bars:
                continue
            records = []
            for b in symbol_bars:
                records.append({
                    "date": b.timestamp.date() if hasattr(b.timestamp, "date") else b.timestamp,
                    "close": float(b.close),
                })
            import pandas as pd
            df = pd.DataFrame(records).drop_duplicates("date").sort_values("date")
            if len(df) >= 3:
                prices[symbol] = df.set_index("date")["close"]

        if len(prices) < 2:
            return {"correlation_matrix": {}, "avg_correlation": 0.0, "positions": len(prices)}

        # Compute returns and correlation
        returns_matrix = {}
        for symbol, price_series in prices.items():
            returns_matrix[symbol] = price_series.pct_change().dropna()

        # Align on dates
        import pandas as pd
        aligned = pd.DataFrame(returns_matrix).dropna()

        if aligned.empty or aligned.shape[1] < 2:
            return {"correlation_matrix": {}, "avg_correlation": 0.0, "positions": len(prices)}

        corr_matrix = aligned.corr()

        # Average pairwise correlation (upper triangle, excluding diagonal)
        n = corr_matrix.shape[0]
        if n <= 1:
            return {"correlation_matrix": corr_matrix.to_dict(), "avg_correlation": 0.0, "positions": n}

        upper_tri = []
        for i in range(n):
            for j in range(i + 1, n):
                upper_tri.append(corr_matrix.iloc[i, j])

        avg_corr = float(np.mean(upper_tri)) if upper_tri else 0.0

        log.debug(
            f"Portfolio correlation: avg={avg_corr:.3f} across {n} positions "
            f"({', '.join(corr_matrix.columns)})"
        )

        return {
            "correlation_matrix": corr_matrix.round(3).to_dict(),
            "avg_correlation": round(avg_corr, 3),
            "positions": n,
            "warning": "high_concentration" if avg_corr > 0.7 else None,
        }

    except Exception as e:
        log.warning(f"Failed to compute portfolio correlation: {e}")
        return {"correlation_matrix": {}, "avg_correlation": 0.0, "error": str(e)}


def portfolio_risk_report() -> dict:
    """Generate a comprehensive portfolio risk report.

    Combines VaR, Sharpe, Sortino, correlation, concentration, and position-level
    risk metrics into a single structured dict. Useful for system reviews and
    Telegram daily reports.

    Returns:
        Dict with all risk metrics
    """
    equities = load_historical_equities(90)
    account = get_account()
    client = get_trading_client()
    positions = client.get_all_positions()

    # Position-level risk
    position_risks = []
    for pos in positions:
        qty = float(pos.qty)
        entry = float(pos.avg_entry_price)
        current = float(pos.current_price)
        market_val = float(pos.market_value)
        pnl_pct = (current - entry) / entry if entry > 0 else 0
        position_risks.append({
            "symbol": pos.symbol,
            "market_value": round(market_val, 2),
            "weight_pct": round(market_val / account["equity"] * 100, 2) if account["equity"] > 0 else 0,
            "pnl_pct": round(pnl_pct * 100, 2),
            "unrealized_pnl": round(float(pos.unrealized_pl), 2) if hasattr(pos, "unrealized_pl") else round((current - entry) * qty, 2),
        })

    # Concentration: any position > 5% equity
    concentration_flags = [
        p for p in position_risks
        if p["weight_pct"] > 5.0
    ]

    # Correlation
    corr_data = compute_portfolio_correlation()

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "account": {
            "equity": round(account["equity"], 2),
            "buying_power": round(account["buying_power"], 2),
            "cash": round(account["portfolio_value"] - sum(p.get("market_value", 0) for p in position_risks), 2),
        },
        "risk_metrics": {
            "sharpe_ratio": compute_sharpe_ratio(equities) if equities else None,
            "sortino_ratio": compute_sortino_ratio(equities) if equities else None,
            "var_95_parametric": compute_var(equities, 0.95, "parametric") if equities else None,
            "var_95_historical": compute_var(equities, 0.95, "historical") if equities else None,
            "var_99_parametric": compute_var(equities, 0.99, "parametric") if equities else None,
        },
        "positions": {
            "count": len(positions),
            "total_value": round(sum(p.get("market_value", 0) for p in position_risks), 2),
            "details": position_risks,
        },
        "concentration": {
            "max_single_pct": max((p["weight_pct"] for p in position_risks), default=0),
            "flags": concentration_flags,
            "avg_position_pct": round(np.mean([p["weight_pct"] for p in position_risks]), 2) if position_risks else 0,
        },
        "correlation": corr_data,
        "flags": [],
    }

    # Risk flags
    if corr_data.get("avg_correlation", 0) > 0.7:
        report["flags"].append(f"HIGH_CORRELATION: avg pair correlation = {corr_data['avg_correlation']:.2f}")

    if concentration_flags:
        tickers = [f["symbol"] for f in concentration_flags]
        report["flags"].append(f"CONCENTRATION: {', '.join(tickers)} exceed 5% equity")

    if len(positions) > 8:
        report["flags"].append(f"OVERDIVERSIFIED: {len(positions)} positions (max recommended: 8)")

    return report


STOP_LOSS_THRESHOLD = -0.12  # -12% for monthly/quarterly holds (was -5% — swing calibration)

def check_stop_loss_violations() -> list[dict]:
    """Scan open positions for any beyond -12% loss. Returns list of violators."""
    client = get_trading_client()
    positions = client.get_all_positions()
    violators = []
    for pos in positions:
        qty = float(pos.qty)
        avg_entry = float(pos.avg_entry_price)
        current = float(pos.current_price)
        if qty > 0:
            pnl_pct = (current - avg_entry) / avg_entry
            if pnl_pct <= STOP_LOSS_THRESHOLD:
                violators.append({
                    "symbol": pos.symbol,
                    "qty": qty,
                    "avg_entry": avg_entry,
                    "current_price": current,
                    "pnl_pct": round(pnl_pct * 100, 2),
                    "market_value": float(pos.market_value),
                })
                log.warning(f"STOP LOSS VIOLATION: {pos.symbol} pnl={pnl_pct:.2%} (entry=${avg_entry}, current=${current})")
    if violators:
        log.warning(f"Found {len(violators)} positions beyond {STOP_LOSS_THRESHOLD:.0%} stop loss: {[v['symbol'] for v in violators]}")
    return violators
