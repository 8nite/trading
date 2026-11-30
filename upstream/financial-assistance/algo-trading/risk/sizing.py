"""Correlation-aware position sizing — vendored from virattt/ai-hedge-fund (MIT).

Source:
    https://github.com/virattt/ai-hedge-fund/blob/main/src/agents/risk_manager.py

What was kept (pure functions only — no LangGraph coupling):
    - calculate_volatility_metrics()           — daily/annualized vol + percentile
    - calculate_volatility_adjusted_limit()    — vol-band position sizing
    - calculate_correlation_multiplier()       — corr-band multiplier (0.7x-1.1x)
    - combined_position_limit_pct()            — vol × corr combined
    - portfolio_correlation_metrics()          — pairwise corr matrix + top correlated

What was dropped (framework-coupled):
    - risk_management_agent() entry point (LangGraph state writes)
    - portfolio dict navigation (replaced with explicit args)

Wired into:
    - risk/circuit_breakers.py — extends the existing vol-targeting path to
      also apply the correlation multiplier. Names highly correlated with
      the existing book get a -30% haircut (corr ≥0.8 → 0.70× multiplier).

Position-sizing policy (combined):
    vol_adjusted_pct = calculate_volatility_adjusted_limit(annualized_vol)
    corr_multiplier  = calculate_correlation_multiplier(avg_correlation)
    final_pct        = vol_adjusted_pct × corr_multiplier

    vol tiers:
      <15%  → 25% of portfolio (1.25× baseline)
      15-30%→ 12.5-20%
      30-50%→ 5-15%
      >50%  → 10% (0.50× baseline)

    corr tiers:
      ≥0.8  → 0.70×
      ≥0.6  → 0.85×
      ≥0.4  → 1.00×
      ≥0.2  → 1.05×
      <0.2  → 1.10×
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)


def calculate_volatility_metrics(prices_df: pd.DataFrame, lookback_days: int = 60) -> dict:
    """Daily + annualized volatility + percentile rank.

    Vendored from: src/agents/risk_manager.py::calculate_volatility_metrics
    """
    if prices_df is None or len(prices_df) < 2 or "close" not in prices_df:
        return {
            "daily_volatility": 0.05,
            "annualized_volatility": 0.05 * np.sqrt(252),
            "volatility_percentile": 100,
            "data_points": 0,
        }

    daily_returns = prices_df["close"].pct_change().dropna()
    if len(daily_returns) < 2:
        return {
            "daily_volatility": 0.05,
            "annualized_volatility": 0.05 * np.sqrt(252),
            "volatility_percentile": 100,
            "data_points": len(daily_returns),
        }

    recent_returns = daily_returns.tail(min(lookback_days, len(daily_returns)))
    daily_vol = recent_returns.std()
    annualized_vol = daily_vol * np.sqrt(252)

    if len(daily_returns) >= 30:
        rolling_vol = daily_returns.rolling(window=30).std().dropna()
        if len(rolling_vol) > 0:
            current_vol_percentile = float((rolling_vol <= daily_vol).mean() * 100)
        else:
            current_vol_percentile = 50.0
    else:
        current_vol_percentile = 50.0

    return {
        "daily_volatility": float(daily_vol) if not np.isnan(daily_vol) else 0.025,
        "annualized_volatility": float(annualized_vol) if not np.isnan(annualized_vol) else 0.25,
        "volatility_percentile": float(current_vol_percentile) if not np.isnan(current_vol_percentile) else 50.0,
        "data_points": int(len(recent_returns)),
    }


def calculate_volatility_adjusted_limit(annualized_volatility: float) -> float:
    """Position limit as fraction of portfolio based on volatility.

    Vendored verbatim from: src/agents/risk_manager.py::calculate_volatility_adjusted_limit

    Logic:
        <15%   → up to 25% allocation (1.25× baseline)
        15-30% → 20% → 12.5% (linear)
        30-50% → 15% → 5% (linear)
        >50%   → max 10% allocation (0.50× baseline)
    """
    base_limit = 0.20

    if annualized_volatility < 0.15:
        vol_multiplier = 1.25
    elif annualized_volatility < 0.30:
        vol_multiplier = 1.0 - (annualized_volatility - 0.15) * 0.5
    elif annualized_volatility < 0.50:
        vol_multiplier = 0.75 - (annualized_volatility - 0.30) * 0.5
    else:
        vol_multiplier = 0.50

    vol_multiplier = max(0.25, min(1.25, vol_multiplier))
    return base_limit * vol_multiplier


def calculate_correlation_multiplier(avg_correlation: float) -> float:
    """Map average correlation to an adjustment multiplier.

    Vendored verbatim from: src/agents/risk_manager.py::calculate_correlation_multiplier

    - Very high corr (≥0.8): 0.70× (sharp reduction)
    - High corr (0.6-0.8):   0.85×
    - Moderate corr (0.4-0.6): 1.00× (neutral)
    - Low corr (0.2-0.4):    1.05× (slight increase)
    - Very low corr (<0.2):  1.10× (diversification bonus)
    """
    if avg_correlation >= 0.80:
        return 0.70
    if avg_correlation >= 0.60:
        return 0.85
    if avg_correlation >= 0.40:
        return 1.00
    if avg_correlation >= 0.20:
        return 1.05
    return 1.10


def combined_position_limit_pct(
    annualized_vol: float,
    avg_correlation: float,
) -> float:
    """Combined vol × correlation position-size fraction.

    Convenience wrapper. Always positive, always finite.
    """
    vol_pct = calculate_volatility_adjusted_limit(annualized_vol)
    corr_mult = calculate_correlation_multiplier(avg_correlation)
    return vol_pct * corr_mult


# ── Portfolio correlation analysis ─────────────────────────────────────


@dataclass
class CorrelationMetrics:
    """Per-ticker correlation metrics against the rest of the book."""

    avg_correlation: float
    max_correlation: float
    top_correlated: list[dict] = field(default_factory=list)  # [{ticker, correlation}, ...]


def portfolio_correlation_metrics(
    returns_by_ticker: dict[str, pd.Series],
    target_ticker: str,
    active_tickers: set[str] | None = None,
    top_n: int = 3,
) -> CorrelationMetrics:
    """Compute correlation metrics for one ticker vs the rest of the book.

    Args:
        returns_by_ticker: dict of {ticker: pd.Series of daily returns}
        target_ticker: the ticker to evaluate
        active_tickers: set of currently-held tickers to compare against
            (defaults to all other tickers in returns_by_ticker)
        top_n: how many top-correlated tickers to return

    Returns:
        CorrelationMetrics with avg, max, and top-N correlated peers.
    """
    if target_ticker not in returns_by_ticker or len(returns_by_ticker) < 2:
        return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)

    try:
        # Build aligned returns DataFrame
        df = pd.DataFrame(returns_by_ticker).dropna(how="any")
        if target_ticker not in df.columns or df.shape[1] < 2 or df.shape[0] < 5:
            return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)

        corr_matrix = df.corr()
        if target_ticker not in corr_matrix.columns:
            return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)

        comparable = active_tickers if active_tickers else set(df.columns)
        comparable = {t for t in comparable if t in corr_matrix.columns and t != target_ticker}
        if not comparable:
            return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)

        series = corr_matrix.loc[target_ticker, list(comparable)].dropna()
        if len(series) == 0:
            return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)

        avg_corr = float(series.mean())
        max_corr = float(series.max())
        top = series.sort_values(ascending=False).head(top_n)
        top_list = [{"ticker": idx, "correlation": float(val)} for idx, val in top.items()]

        return CorrelationMetrics(
            avg_correlation=avg_corr,
            max_correlation=max_corr,
            top_correlated=top_list,
        )
    except Exception as exc:
        log.debug(f"portfolio_correlation_metrics failed for {target_ticker}: {exc}")
        return CorrelationMetrics(avg_correlation=0.0, max_correlation=0.0)
