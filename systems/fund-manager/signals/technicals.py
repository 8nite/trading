"""Technical indicator library — vendored from virattt/ai-hedge-fund (MIT).

Source:
    https://github.com/virattt/ai-hedge-fund/blob/main/src/agents/technicals.py

This is a sibling module to `signals/technical.py` (singular). The singular
form is the Alpaca-driven weekly signal generator; this plural form is the
pure-function indicator library used by the MomentumSleeve.

What was kept (pure pandas functions — no LangGraph / financialdatasets.ai):
    - calculate_hurst_exponent()  — long-term memory of price series
    - calculate_adx()              — Average Directional Index (trend strength)
    - calculate_atr()              — Average True Range (volatility)
    - calculate_rsi()              — Relative Strength Index
    - calculate_bollinger_bands()  — mean-reversion envelope
    - calculate_ema()              — Exponential Moving Average

What was dropped (framework-coupled or out-of-scope):
    - technical_analyst_agent() entry point (LangGraph state writes)
    - calculate_trend_signals / mean_reversion / momentum / volatility /
      stat_arb ensemble — we lift only the indicator primitives, not the
      ensemble (MomentumSleeve already has its own scoring).

Hurst interpretation:
    < 0.5: mean-reverting series
    = 0.5: random walk
    > 0.5: trending series

ADX interpretation:
    < 20: weak / no trend
    25-50: strong trend
    > 50: very strong trend
"""

from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)


def calculate_hurst_exponent(price_series: pd.Series, max_lag: int = 20) -> float:
    """Calculate Hurst Exponent to determine long-term memory of a time series.

    Vendored from: src/agents/technicals.py::calculate_hurst_exponent
    Deviations from upstream:
      1. Convert to numpy values before np.subtract to avoid pandas
         index-alignment silently producing all-NaN (latent bug in the
         original when input is a pd.Series with a RangeIndex).
      2. Removed spurious math.sqrt() wrapper that halved the slope.
         The variance-ratio Hurst estimator is the slope of log(std) vs
         log(lag); wrapping std in sqrt gives 0.5× the true exponent.
         With the fix: random walk ≈ 0.5, trending > 0.5, mean-reverting < 0.5.

    H < 0.5: mean reverting series
    H = 0.5: random walk
    H > 0.5: trending series

    Args:
        price_series: pd.Series of prices (or any sequential values)
        max_lag: maximum lag for R/S calculation

    Returns:
        float: Hurst exponent (slope of log-log fit). Returns 0.5
        (random walk) on numerical failure.
    """
    if price_series is None or len(price_series) < max_lag + 2:
        return 0.5
    if hasattr(price_series, "values"):
        values = np.asarray(price_series.values, dtype=float)
    else:
        values = np.asarray(price_series, dtype=float)
    lags = range(2, max_lag)
    # Variance-ratio estimator: tau(lag) = std(price[lag:] - price[:-lag])
    tau = [
        max(1e-8, float(np.std(np.subtract(values[lag:], values[:-lag]))))
        for lag in lags
    ]
    try:
        reg = np.polyfit(np.log(lags), np.log(tau), 1)
        return float(reg[0])
    except (ValueError, RuntimeWarning, TypeError):
        return 0.5


def calculate_adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Calculate Average Directional Index (ADX).

    Vendored verbatim from: src/agents/technicals.py::calculate_adx
    Operates on a copy to avoid mutating the input.

    Args:
        df: DataFrame with columns ['high', 'low', 'close']
        period: ADX smoothing period (default 14)

    Returns:
        DataFrame with columns ['adx', '+di', '-di'].
    """
    if df is None or len(df) < period + 2:
        return pd.DataFrame(columns=["adx", "+di", "-di"])
    if not all(col in df.columns for col in ["high", "low", "close"]):
        raise ValueError("calculate_adx requires columns: high, low, close")

    df = df.copy()

    df["high_low"] = df["high"] - df["low"]
    df["high_close"] = (df["high"] - df["close"].shift()).abs()
    df["low_close"] = (df["low"] - df["close"].shift()).abs()
    df["tr"] = df[["high_low", "high_close", "low_close"]].max(axis=1)

    df["up_move"] = df["high"] - df["high"].shift()
    df["down_move"] = df["low"].shift() - df["low"]

    df["plus_dm"] = np.where(
        (df["up_move"] > df["down_move"]) & (df["up_move"] > 0), df["up_move"], 0
    )
    df["minus_dm"] = np.where(
        (df["down_move"] > df["up_move"]) & (df["down_move"] > 0), df["down_move"], 0
    )

    with np.errstate(divide="ignore", invalid="ignore"):
        df["+di"] = 100 * (df["plus_dm"].ewm(span=period).mean() / df["tr"].ewm(span=period).mean())
        df["-di"] = 100 * (df["minus_dm"].ewm(span=period).mean() / df["tr"].ewm(span=period).mean())
        df["dx"] = 100 * (df["+di"] - df["-di"]).abs() / (df["+di"] + df["-di"])
    df["adx"] = df["dx"].ewm(span=period).mean()

    return df[["adx", "+di", "-di"]]


def calculate_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate Average True Range.

    Vendored verbatim from: src/agents/technicals.py::calculate_atr

    Args:
        df: DataFrame with columns ['high', 'low', 'close']
        period: ATR rolling period (default 14)

    Returns:
        pd.Series of ATR values.
    """
    if df is None or len(df) < period + 2:
        return pd.Series(dtype=float)
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift()).abs()
    low_close = (df["low"] - df["close"].shift()).abs()

    ranges = pd.concat([high_low, high_close, low_close], axis=1)
    true_range = ranges.max(axis=1)
    return true_range.rolling(period).mean()


def calculate_rsi(prices_df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate Relative Strength Index.

    Vendored verbatim from: src/agents/technicals.py::calculate_rsi
    """
    if prices_df is None or len(prices_df) < period + 1:
        return pd.Series(dtype=float)
    delta = prices_df["close"].diff()
    gain = (delta.where(delta > 0, 0)).fillna(0)
    loss = (-delta.where(delta < 0, 0)).fillna(0)
    avg_gain = gain.rolling(window=period).mean()
    avg_loss = loss.rolling(window=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    return rsi


def calculate_bollinger_bands(
    prices_df: pd.DataFrame, window: int = 20
) -> tuple[pd.Series, pd.Series]:
    """Calculate Bollinger Bands.

    Vendored verbatim from: src/agents/technicals.py::calculate_bollinger_bands

    Returns:
        (upper_band, lower_band) tuple of pd.Series.
    """
    if prices_df is None or len(prices_df) < window:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    sma = prices_df["close"].rolling(window).mean()
    std_dev = prices_df["close"].rolling(window).std()
    upper_band = sma + (std_dev * 2)
    lower_band = sma - (std_dev * 2)
    return upper_band, lower_band


def calculate_ema(df: pd.DataFrame, window: int) -> pd.Series:
    """Calculate Exponential Moving Average.

    Vendored verbatim from: src/agents/technicals.py::calculate_ema
    """
    if df is None or len(df) < window:
        return pd.Series(dtype=float)
    return df["close"].ewm(span=window, adjust=False).mean()
