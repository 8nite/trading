"""Feature engineering for HSI direction model — multi-horizon.

Builds a tabular feature set from HSI daily history:
- Returns (1d, 5d, 10d, 60d)
- RSI (7d, 14d, 28d)
- MACD
- MA distance (5d, 20d, 60d, 120d)
- Trend slope (20d, 60d)
- Volatility (5d, 20d, 60d) + vol ratio (5d/20d)
- Swing high/low
- Calendar (month)

Targets: forward N-day return sign for 4 horizons (7d, 10d, 14d, 28d).
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _macd(close: pd.Series, fast: int = 12, slow: int = 26, sig: int = 9):
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    signal = macd.ewm(span=sig, adjust=False).mean()
    return macd, signal, macd - signal


# All supported prediction horizons (trading days)
HORIZONS = [7, 10, 14, 28]

def _trend_slope(close: pd.Series, window: int) -> pd.Series:
    """Linear regression slope of the last `window` closes, normalized by mean.

    Captures trend direction/strength — more robust than raw returns for
    identifying sustained moves. Normalized by mean price so the metric is
    scale-free across different price regimes.
    """
    def _slope(x):
        if len(x) != window:
            return np.nan
        slope = np.polyfit(np.arange(window), x, 1)[0]
        mean = x.mean()
        return slope / mean if mean != 0 else np.nan
    return close.rolling(window).apply(_slope, raw=True)


# Feature columns (shared across all horizons).
# Selected via walk-forward permutation importance + greedy pruning (2026-07-10).
# Reduced from 24 (original base) to 21 (base + momentum + mean-reversion
# signals). Dropped: ret_3d, ret_20d, macd_signal, macd_hist, bb_pct, ma10_dist,
# lo_20, dist_lo_20, dow (all had zero or negative permutation importance).
# Added: ret_60d, rsi_7, rsi_28, ma120_dist, trend_slope_20, trend_slope_60.
FEATURE_COLS = [
    # returns
    "ret_1d", "ret_5d", "ret_10d", "ret_60d",
    # volatility
    "vol_5d", "vol_20d", "vol_60d",
    # oscillators
    "rsi_7", "rsi_14", "rsi_28", "macd",
    # MA distance
    "ma5_dist", "ma20_dist", "ma60_dist", "ma120_dist",
    # trend
    "trend_slope_20", "trend_slope_60",
    # volume
    "vol_ratio_5_20",
    # swing levels
    "hi_20", "dist_hi_20",
    # calendar
    "month",
]


def build_features(df: pd.DataFrame, horizon: int = 7) -> pd.DataFrame:
    """Take raw HSI OHLCV df; return feature matrix with a single 'target' column.

    Kept for backward compatibility — wraps build_features_multi().
    """
    return build_features_multi(df, horizons=[horizon])


def build_features_multi(
    df: pd.DataFrame,
    horizons: list[int] | None = None,
) -> pd.DataFrame:
    """Take raw HSI OHLCV df; return feature matrix with target_{N}d columns.

    Args:
        df: Raw HSI daily OHLCV DataFrame with columns [date, open, high, low, close, turnover]
        horizons: List of forward-day horizons for target columns (default: HORIZONS)

    Returns:
        DataFrame with FEATURE_COLS + target_{N}d columns, NaN rows dropped.
        The maximum NaN gap is max(horizons) rows at the tail (forward-looking target).
    """
    horizons = horizons or HORIZONS
    df = df.copy()
    df = df.sort_values("date").reset_index(drop=True)

    # Returns
    for w in (1, 3, 5, 10, 20, 60):
        df[f"ret_{w}d"] = df["close"].pct_change(w)

    # Volatility (rolling std of 1d returns)
    r1 = df["close"].pct_change()
    for w in (5, 20, 60):
        df[f"vol_{w}d"] = r1.rolling(w).std()

    # RSI
    df["rsi_14"] = _rsi(df["close"], 14)
    df["rsi_7"] = _rsi(df["close"], 7)
    df["rsi_28"] = _rsi(df["close"], 28)

    # MACD
    macd, signal, hist = _macd(df["close"])
    df["macd"] = macd
    df["macd_signal"] = signal
    df["macd_hist"] = hist

    # Bollinger (20d, 2σ)
    m20 = df["close"].rolling(20).mean()
    s20 = df["close"].rolling(20).std()
    df["bb_pct"] = (df["close"] - m20) / (2 * s20)

    # Distance from MAs
    for w in (5, 10, 20, 60, 120):
        df[f"ma{w}_dist"] = (df["close"] - df["close"].rolling(w).mean()) / df["close"]

    # Trend slopes (linear regression slope, normalized by mean price)
    df["trend_slope_20"] = _trend_slope(df["close"], 20)
    df["trend_slope_60"] = _trend_slope(df["close"], 60)

    # Volume proxy: HSI has no traded volume (0s), use turnover instead.
    # Backfilled rows (yfinance) lack turnover -> vol_ratio becomes NaN; fill
    # with 1.0 (neutral = average turnover) so legitimate trading days are not
    # dropped solely for a missing volume metric.
    df["vol_ratio_5_20"] = (
        df["turnover"] / df["turnover"].rolling(20).mean()
    ).replace([np.inf, -np.inf, 0], np.nan).fillna(1.0)

    # Swing levels (PRIOR 20d — exclude current bar to avoid target leakage).
    # At row t, hi_20 = max(high[0..t-1]) over the prior 20 bars, NOT including t.
    # This is critical: including the current bar's high/low in the swing high/low
    # leaks future information (e.g. dist_hi_20 = 0 on a new high = free signal).
    df["hi_20"] = df["high"].rolling(20).max().shift(1)
    df["lo_20"] = df["low"].rolling(20).min().shift(1)
    df["dist_hi_20"] = (df["close"] - df["hi_20"]) / df["hi_20"]
    df["dist_lo_20"] = (df["close"] - df["lo_20"]) / df["lo_20"]

    # Calendar
    d = pd.to_datetime(df["date"])
    df["dow"] = d.dt.dayofweek
    df["month"] = d.dt.month

    # Targets: forward N-day return signs for each horizon
    target_cols = []
    for h in horizons:
        col = f"target_{h}d"
        target_cols.append(col)
        fwd = df["close"].shift(-h) / df["close"] - 1
        df[col] = (fwd > 0).astype(int)

    # Keep only feature cols + target cols for dropna
    keep_cols = FEATURE_COLS + target_cols
    df = df[keep_cols].dropna().reset_index(drop=True)
    return df
