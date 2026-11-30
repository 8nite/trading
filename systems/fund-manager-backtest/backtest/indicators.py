"""Indicator computation for backtest replay.

Adapted from FinceptTerminal's IndicatorEngine pattern:
- Takes a DataFrame of OHLCV bars
- Computes EMA/RSI/MACD/Volume/ATR on demand
- Returns structured indicator dicts matching our signals/technical.py output schema

Key difference from live signals/technical.py:
- Operates on pre-fetched DataFrames (not live API calls)
- Supports point-in-time computation to avoid lookahead bias
"""

import logging
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger("backtest.indicators")


class IndicatorEngine:
    """Replayable technical indicator computation.

    Mirrors the signal logic in signals/technical.py but on cached DataFrames.
    """

    # Component weights (must match signals/technical.py)
    WEIGHT_EMA = 0.35
    WEIGHT_RSI = 0.25
    WEIGHT_MACD = 0.25
    WEIGHT_VOLUME = 0.15

    # Liquidity gate (must match)
    MIN_WEEKLY_VOLUME = 100_000

    def __init__(self):
        self._cache: dict[str, dict] = {}  # (ticker, date) -> indicator dict

    # ------------------------------------------------------------------
    # Core computation
    # ------------------------------------------------------------------

    def compute(self, df: pd.DataFrame, ticker: str = "unknown") -> Optional[dict]:
        """Compute all technical indicators for a DataFrame of bars.

        Args:
            df: DataFrame with columns [date, open, high, low, close, volume]
            ticker: Ticker symbol for logging

        Returns:
            Dict matching signals/technical.py output schema, or None if insufficient data
        """
        if df.empty or len(df) < 30:
            logger.debug(f"{ticker}: insufficient bars ({len(df)}), need 30+")
            return None

        close = df["close"].values
        high = df["high"].values
        low = df["low"].values
        volume = df["volume"].values
        dates = df["date"].values

        # Liquidity check
        avg_vol = float(np.mean(volume[-20:])) if len(volume) >= 20 else float(np.mean(volume))
        if avg_vol < self.MIN_WEEKLY_VOLUME:
            logger.debug(f"{ticker}: low liquidity (avg_vol={avg_vol:.0f})")
            return None

        # ADX regime detection
        adx = self._compute_adx(high, low, close, period=14)
        regime = "trending" if adx > 25 else "ranging"

        # EMA crossover
        ema_9 = self._ema(close, 9)
        ema_21 = self._ema(close, 21)
        ema_score = self._score_ema_crossover(ema_9, ema_21)

        # RSI
        rsi = self._compute_rsi(close, 14)
        rsi_score = self._score_rsi(rsi)

        # MACD
        macd_line, signal_line, macd_hist = self._compute_macd(close)
        macd_score = self._score_macd(macd_line, signal_line, macd_hist)

        # Volume
        vol_ratio = float(volume[-1] / np.mean(volume[-20:])) if len(volume) >= 20 else 1.0
        price_up = close[-1] > close[-2] if len(close) >= 2 else False
        vol_score = self._score_volume(vol_ratio, price_up)

        # Weighted final score
        final = (
            ema_score * self.WEIGHT_EMA
            + rsi_score * self.WEIGHT_RSI
            + macd_score * self.WEIGHT_MACD
            + vol_score * self.WEIGHT_VOLUME
        )
        final = float(np.clip(final, -1.0, 1.0))

        # ATR
        atr = self._compute_atr(high, low, close, 14)

        return {
            "score": final,
            "regime": regime,
            "adx": float(adx),
            "components": {
                "ema": ema_score,
                "rsi": rsi_score,
                "macd": macd_score,
                "volume": vol_score,
            },
            "indicators": {
                "ema_9": float(ema_9[-1]),
                "ema_21": float(ema_21[-1]),
                "rsi": float(rsi),
                "macd_line": float(macd_line[-1]),
                "macd_signal": float(signal_line[-1]),
                "macd_histogram": float(macd_hist[-1]),
            },
            "avg_volume": avg_vol,
            "bar_count": len(df),
            "latest_close": float(close[-1]),
            "atr": float(atr),
        }

    def compute_at_index(
        self, df: pd.DataFrame, idx: int, ticker: str = "unknown"
    ) -> Optional[dict]:
        """Compute indicators using only data up to a specific index (point-in-time).

        This prevents lookahead bias in backtesting: at bar N, we can only
        see bars 0..N, not bars N+1..end.

        Args:
            df: Full DataFrame
            idx: Index into the DataFrame (0-based). Data up to idx (inclusive) is used.
            ticker: Ticker symbol

        Returns:
            Indicator dict as of bar idx, or None
        """
        if idx < 30:  # Need warmup
            return None
        subset = df.iloc[: idx + 1].copy()
        return self.compute(subset, ticker)

    # ------------------------------------------------------------------
    # Indicator primitives (pure, no external dependencies needed)
    # ------------------------------------------------------------------

    @staticmethod
    def _ema(data: np.ndarray, period: int) -> np.ndarray:
        """Exponential moving average."""
        alpha = 2.0 / (period + 1)
        result = np.zeros_like(data)
        result[0] = data[0]
        for i in range(1, len(data)):
            result[i] = alpha * data[i] + (1 - alpha) * result[i - 1]
        return result

    @staticmethod
    def _compute_rsi(data: np.ndarray, period: int = 14) -> float:
        """Relative Strength Index."""
        if len(data) < period + 1:
            return 50.0
        deltas = np.diff(data)
        gains = np.where(deltas > 0, deltas, 0)
        losses = np.where(deltas < 0, -deltas, 0)
        avg_gain = np.mean(gains[:period])
        avg_loss = np.mean(losses[:period])
        if avg_loss == 0:
            return 100.0
        for i in range(period, len(deltas)):
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        rs = avg_gain / avg_loss if avg_loss > 0 else 100.0
        return 100.0 - (100.0 / (1.0 + rs))

    @staticmethod
    def _compute_macd(data: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9):
        """MACD line, signal line, histogram."""
        ema_fast = IndicatorEngine._ema(data, fast)
        ema_slow = IndicatorEngine._ema(data, slow)
        macd_line = ema_fast - ema_slow
        signal_line = IndicatorEngine._ema(macd_line, signal)
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def _compute_adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> float:
        """Average Directional Index."""
        if len(close) < period + 1:
            return 0.0
        tr = np.zeros(len(close))
        plus_dm = np.zeros(len(close))
        minus_dm = np.zeros(len(close))
        for i in range(1, len(close)):
            tr[i] = max(
                high[i] - low[i],
                abs(high[i] - close[i - 1]),
                abs(low[i] - close[i - 1]),
            )
            up_move = high[i] - high[i - 1]
            down_move = low[i - 1] - low[i]
            plus_dm[i] = up_move if up_move > down_move and up_move > 0 else 0
            minus_dm[i] = down_move if down_move > up_move and down_move > 0 else 0

        atr = IndicatorEngine._ema(tr, period)
        plus_di = 100 * IndicatorEngine._ema(plus_dm, period) / np.where(atr > 0, atr, 1)
        minus_di = 100 * IndicatorEngine._ema(minus_dm, period) / np.where(atr > 0, atr, 1)
        dx = 100 * np.abs(plus_di - minus_di) / np.where((plus_di + minus_di) > 0, (plus_di + minus_di), 1)
        return float(IndicatorEngine._ema(dx, period)[-1])

    @staticmethod
    def _compute_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> float:
        """Average True Range."""
        if len(close) < 2:
            return 0.0
        tr = np.zeros(len(close))
        for i in range(1, len(close)):
            tr[i] = max(
                high[i] - low[i],
                abs(high[i] - close[i - 1]),
                abs(low[i] - close[i - 1]),
            )
        return float(IndicatorEngine._ema(tr, period)[-1])

    # ------------------------------------------------------------------
    # Scoring functions (must match signals/technical.py logic)
    # ------------------------------------------------------------------

    @staticmethod
    def _score_ema_crossover(ema_9: np.ndarray, ema_21: np.ndarray) -> float:
        """Score EMA 9/21 crossover."""
        if len(ema_9) < 2 or len(ema_21) < 2:
            return 0.0
        prev_9, prev_21 = ema_9[-2], ema_21[-2]
        curr_9, curr_21 = ema_9[-1], ema_21[-1]

        if prev_9 <= prev_21 and curr_9 > curr_21:
            return 1.0  # Fresh golden cross
        if prev_9 >= prev_21 and curr_9 < curr_21:
            return -1.0  # Fresh death cross
        if curr_9 > curr_21:
            return 0.6  # Ongoing uptrend
        return -0.6  # Ongoing downtrend

    @staticmethod
    def _score_rsi(rsi: float) -> float:
        """Score RSI(14)."""
        if rsi >= 70:
            return -1.0
        if rsi <= 30:
            return 1.0
        return (50.0 - rsi) / 20.0

    @staticmethod
    def _score_macd(macd_line: np.ndarray, signal_line: np.ndarray, histogram: np.ndarray) -> float:
        """Score MACD histogram trend."""
        if len(histogram) < 2:
            return 0.0
        curr, prev = histogram[-1], histogram[-2]
        if curr > 0 and curr > prev:
            return 1.0
        if curr < 0 and curr < prev:
            return -1.0
        if curr > 0:
            return 0.5
        return -0.5

    @staticmethod
    def _score_volume(vol_ratio: float, price_up: bool) -> float:
        """Score volume confirmation."""
        if vol_ratio > 1.5 and price_up:
            return 1.0
        if vol_ratio > 1.5 and not price_up:
            return -1.0
        return 0.0

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------

    def clear_cache(self):
        self._cache.clear()
