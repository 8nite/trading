"""Technical analysis indicators + consensus signal for HSI daily bars.

Computes a panel of TA indicators on the latest HSI history and returns a
TASignal with normalized -1..+1 components and a composite overall score.

Indicators computed:
- RSI(14) — momentum oscillator
- MACD(12,26,9) — trend/momentum; signal + divergence vs price
- Bollinger %B — position within 20d band
- ADX(14) +DI/-DI — trend strength and direction
- Stochastic %K/%D — overbought/oversold
- Williams %R — momentum
- CCI(20) — cyclical trend
- ATR(14) and ATR% — volatility
- MA(5,10,20,60) distances and golden/death cross state
- Donchian channel position — breakout signal

Each component is normalized to -1..+1, then weighted into an overall score.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class TASignal:
    # Raw values (for the report)
    rsi: float
    macd: float
    macd_signal: float
    macd_hist: float
    bb_pct: float
    adx: float
    plus_di: float
    minus_di: float
    stoch_k: float
    stoch_d: float
    williams_r: float
    cci: float
    atr: float
    atr_pct: float
    ma5_dist: float
    ma10_dist: float
    ma20_dist: float
    ma60_dist: float
    ma_cross: int          # -1 death, 0 mixed, +1 golden
    donchian_pct: float
    macd_divergence: int   # -1 bearish, 0 none, +1 bullish
    # Normalized components (-1..+1)
    momentum: float        # RSI + Stoch + Williams + CCI
    trend: float           # MACD + MA cross + DI diff
    volatility: float      # 0..1, normalized ATR
    breakout: float        # Donchian position -1..+1
    overall: float         # weighted composite -1..+1
    # Decision
    direction: str         # "BULL" | "BEAR" | "NEUTRAL"
    confidence: float      # 0..1, |overall| scaled
    rationale: str


# ── Indicator helpers ────────────────────────────────────────────────────

def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window).mean()


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _macd_set(close: pd.Series, fast: int = 12, slow: int = 26, sig: int = 9):
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    macd = ema_fast - ema_slow
    signal = _ema(macd, sig)
    hist = macd - signal
    return macd, signal, hist


def _true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)


def _adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return ADX, +DI, -DI."""
    high = df["high"]
    low = df["low"]
    close = df["close"]
    prev_close = close.shift(1)
    prev_high = high.shift(1)
    prev_low = low.shift(1)

    up_move = high - prev_high
    down_move = prev_low - low
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    tr = _true_range(df)
    atr_n = tr.ewm(alpha=1 / period, adjust=False).mean()

    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr_n.replace(0, np.nan)
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr_n.replace(0, np.nan)

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / period, adjust=False).mean()
    return adx, plus_di, minus_di


def _stochastic(df: pd.DataFrame, k_period: int = 14, d_period: int = 3):
    low_n = df["low"].rolling(k_period).min()
    high_n = df["high"].rolling(k_period).max()
    k = 100 * (df["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    d = k.rolling(d_period).mean()
    return k, d


def _williams_r(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high_n = df["high"].rolling(period).max()
    low_n = df["low"].rolling(period).min()
    return -100 * (high_n - df["close"]) / (high_n - low_n).replace(0, np.nan)


def _cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    sma_tp = tp.rolling(period).mean()
    mad = tp.rolling(period).apply(lambda x: np.mean(np.abs(x - x.mean())), raw=True)
    return (tp - sma_tp) / (0.015 * mad.replace(0, np.nan))


def _donchian(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Return 0..1 position within Donchian channel (0 = at low, 1 = at high)."""
    high_n = df["high"].rolling(period).max()
    low_n = df["low"].rolling(period).min()
    return (df["close"] - low_n) / (high_n - low_n).replace(0, np.nan)


def _macd_divergence(close: pd.Series, macd: pd.Series, lookback: int = 20) -> int:
    """+1 bullish divergence (price lower low, MACD higher low),
    -1 bearish divergence (price higher high, MACD lower high),
    0 none."""
    if len(close) < lookback + 5:
        return 0
    recent_close = close.iloc[-lookback:]
    recent_macd = macd.iloc[-lookback:]
    # Find local lows/highs (last 5 bars window)
    def find_lows(s: pd.Series):
        return [i for i in range(2, len(s) - 2)
                if s.iloc[i] < s.iloc[i - 1] and s.iloc[i] < s.iloc[i + 1]
                and s.iloc[i] < s.iloc[i - 2] and s.iloc[i] < s.iloc[i + 2]]
    def find_highs(s: pd.Series):
        return [i for i in range(2, len(s) - 2)
                if s.iloc[i] > s.iloc[i - 1] and s.iloc[i] > s.iloc[i + 1]
                and s.iloc[i] > s.iloc[i - 2] and s.iloc[i] > s.iloc[i + 2]]
    # Bullish: two recent price lows where second is lower, but MACD low is higher
    p_lows = find_lows(recent_close)
    m_lows = find_lows(recent_macd)
    if len(p_lows) >= 2 and len(m_lows) >= 2:
        if recent_close.iloc[p_lows[-1]] < recent_close.iloc[p_lows[-2]] and \
           recent_macd.iloc[m_lows[-1]] > recent_macd.iloc[m_lows[-2]]:
            return 1
    # Bearish: two recent price highs where second is higher, but MACD high is lower
    p_highs = find_highs(recent_close)
    m_highs = find_highs(recent_macd)
    if len(p_highs) >= 2 and len(m_highs) >= 2:
        if recent_close.iloc[p_highs[-1]] > recent_close.iloc[p_highs[-2]] and \
           recent_macd.iloc[m_highs[-1]] < recent_macd.iloc[m_highs[-2]]:
            return -1
    return 0


# ── Normalization helpers ────────────────────────────────────────────────

def _clip_unit(x: float) -> float:
    return float(np.clip(x, -1.0, 1.0))


def _norm_rsi(rsi: float) -> float:
    """RSI 30-70 -> -1..+1 (linear, clipped)."""
    if rsi != rsi:  # NaN
        return 0.0
    return _clip_unit((rsi - 50) / 20.0)


def _norm_stoch(k: float, d: float) -> float:
    """Stoch K 20-80 -> -1..+1."""
    if k != k or d != d:
        return 0.0
    return _clip_unit((k - 50) / 30.0)


def _norm_williams(r: float) -> float:
    """Williams %R -80..-20 -> +1..-1 (inverted)."""
    if r != r:
        return 0.0
    return _clip_unit((r + 50) / 30.0)


def _norm_cci(c: float) -> float:
    """CCI -100..+100 -> -1..+1."""
    if c != c:
        return 0.0
    return _clip_unit(c / 100.0)


def _norm_macd_hist(hist: float, close: float) -> float:
    """MACD hist as % of close -> -1..+1."""
    if hist != hist or close <= 0:
        return 0.0
    pct = (hist / close) * 100
    return _clip_unit(pct * 50.0)  # ±2% of close = ±1


def _norm_di_diff(plus_di: float, minus_di: float) -> float:
    """DI difference normalized by sum (0..1 -> -1..+1)."""
    if plus_di != plus_di or minus_di != minus_di:
        return 0.0
    s = plus_di + minus_di
    if s == 0:
        return 0.0
    return _clip_unit(((plus_di - minus_di) / s) * 2.0)


def _norm_donchian(p: float) -> float:
    """0..1 -> -1..+1."""
    if p != p:
        return 0.0
    return _clip_unit((p - 0.5) * 2.0)


def _norm_bb_pct(b: float) -> float:
    """bb_pct in [-1, +1] already (Bollinger %B in 0..1 -> mapped to -1..+1)."""
    if b != b:
        return 0.0
    return _clip_unit((b - 0.5) * 2.0)


# ── Main API ─────────────────────────────────────────────────────────────

# Component weights (sum to 1.0)
DEFAULT_WEIGHTS = {
    "momentum": 0.30,   # RSI + Stoch + Williams + CCI
    "trend": 0.40,      # MACD + MA cross + DI diff
    "breakout": 0.15,   # Donchian position
    "volatility": 0.15, # ATR% (inverted: high vol = uncertain, weight down)
}


def analyze(
    hsi_df: pd.DataFrame,
    weights: dict[str, float] | None = None,
) -> TASignal:
    """Compute TASignal from HSI OHLCV df (needs ≥60 rows for stable indicators)."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    df = hsi_df.sort_values("date").reset_index(drop=True).copy()
    if len(df) < 60:
        log.warning("ta_insufficient_history", rows=len(df), min=60)
    close = df["close"]
    last = df.iloc[-1]

    # Indicators
    rsi_s = _rsi(close, 14)
    macd_s, signal_s, hist_s = _macd_set(close)
    adx_s, plus_di_s, minus_di_s = _adx(df, 14)
    stoch_k_s, stoch_d_s = _stochastic(df, 14, 3)
    wr_s = _williams_r(df, 14)
    cci_s = _cci(df, 20)
    tr = _true_range(df)
    atr_s = tr.ewm(alpha=1 / 14, adjust=False).mean()
    ma5 = _sma(close, 5)
    ma10 = _sma(close, 10)
    ma20 = _sma(close, 20)
    ma60 = _sma(close, 60)
    m20 = ma20
    s20 = close.rolling(20).std()
    bb_pct_s = (close - m20) / (2 * s20)
    donchian_s = _donchian(df, 20)

    # Latest values
    rsi = float(rsi_s.iloc[-1]) if pd.notna(rsi_s.iloc[-1]) else 50.0
    macd_v = float(macd_s.iloc[-1]) if pd.notna(macd_s.iloc[-1]) else 0.0
    macd_sig = float(signal_s.iloc[-1]) if pd.notna(signal_s.iloc[-1]) else 0.0
    macd_hist_v = float(hist_s.iloc[-1]) if pd.notna(hist_s.iloc[-1]) else 0.0
    bb_v = float(bb_pct_s.iloc[-1]) if pd.notna(bb_pct_s.iloc[-1]) else 0.5
    adx_v = float(adx_s.iloc[-1]) if pd.notna(adx_s.iloc[-1]) else 0.0
    plus_di_v = float(plus_di_s.iloc[-1]) if pd.notna(plus_di_s.iloc[-1]) else 0.0
    minus_di_v = float(minus_di_s.iloc[-1]) if pd.notna(minus_di_s.iloc[-1]) else 0.0
    stoch_k_v = float(stoch_k_s.iloc[-1]) if pd.notna(stoch_k_s.iloc[-1]) else 50.0
    stoch_d_v = float(stoch_d_s.iloc[-1]) if pd.notna(stoch_d_s.iloc[-1]) else 50.0
    wr_v = float(wr_s.iloc[-1]) if pd.notna(wr_s.iloc[-1]) else -50.0
    cci_v = float(cci_s.iloc[-1]) if pd.notna(cci_s.iloc[-1]) else 0.0
    atr_v = float(atr_s.iloc[-1]) if pd.notna(atr_s.iloc[-1]) else 0.0
    close_v = float(close.iloc[-1])
    atr_pct_v = atr_v / close_v if close_v > 0 else 0.0

    def _ma_dist(ma: pd.Series) -> float:
        v = float(ma.iloc[-1]) if pd.notna(ma.iloc[-1]) else close_v
        return (close_v - v) / close_v if close_v > 0 else 0.0

    ma5_d = _ma_dist(ma5)
    ma10_d = _ma_dist(ma10)
    ma20_d = _ma_dist(ma20)
    ma60_d = _ma_dist(ma60)

    # MA cross: 50d vs 200d not available, use 20d vs 60d
    ma_cross = 0
    if pd.notna(ma20.iloc[-1]) and pd.notna(ma60.iloc[-1]):
        if pd.notna(ma20.iloc[-2]) and pd.notna(ma60.iloc[-2]):
            if ma20.iloc[-1] > ma60.iloc[-1] and ma20.iloc[-2] <= ma60.iloc[-2]:
                ma_cross = 1   # golden
            elif ma20.iloc[-1] < ma60.iloc[-1] and ma20.iloc[-2] >= ma60.iloc[-2]:
                ma_cross = -1  # death
        # Persistent state (not just crossover)
        if ma_cross == 0:
            ma_cross = 1 if ma20.iloc[-1] > ma60.iloc[-1] else -1

    donchian_v = float(donchian_s.iloc[-1]) if pd.notna(donchian_s.iloc[-1]) else 0.5
    macd_div = _macd_divergence(close, macd_s, lookback=30)

    # Normalized components
    momentum = (
        0.30 * _norm_rsi(rsi) +
        0.30 * _norm_stoch(stoch_k_v, stoch_d_v) +
        0.20 * _norm_williams(wr_v) +
        0.20 * _norm_cci(cci_v)
    )
    trend = (
        0.40 * _norm_macd_hist(macd_hist_v, close_v) +
        0.30 * _norm_di_diff(plus_di_v, minus_di_v) +
        0.20 * (1.0 if ma_cross > 0 else -1.0) +
        0.10 * _clip_unit(0.5 * (ma20_d + ma60_d) * 100)  # avg MA dist
    )
    breakout = _norm_donchian(donchian_v)

    # Volatility: high ATR% = choppy/uncertain, so weight down for trend strength
    # ATR% typical 0.005-0.025. Map 0.005 -> 1.0 (calm), 0.025 -> 0.0 (rough)
    vol_raw = np.clip((0.025 - atr_pct_v) / 0.020, 0, 1)
    volatility = float(vol_raw)

    overall = (
        weights["momentum"] * momentum +
        weights["trend"] * trend +
        weights["breakout"] * breakout
    )
    # Modulate by volatility: in rough markets, discount the signal
    overall = overall * (0.5 + 0.5 * volatility)

    direction = "NEUTRAL"
    if overall > 0.15:
        direction = "BULL"
    elif overall < -0.15:
        direction = "BEAR"

    confidence = min(1.0, abs(overall))

    # Build rationale
    bits = []
    if abs(momentum) > 0.3:
        bits.append(f"momentum {'bull' if momentum > 0 else 'bear'} ({momentum:+.2f})")
    if abs(trend) > 0.3:
        bits.append(f"trend {'bull' if trend > 0 else 'bear'} ({trend:+.2f})")
    if adx_v > 25:
        bits.append(f"strong trend ADX={adx_v:.0f}")
    if macd_div != 0:
        bits.append(f"{'bull' if macd_div > 0 else 'bear'}ish MACD divergence")
    if ma_cross != 0:
        bits.append(f"{'golden' if ma_cross > 0 else 'death'} cross (20d/60d)")
    if atr_pct_v > 0.02:
        bits.append(f"high vol ATR%={atr_pct_v:.2%}")
    rationale = "; ".join(bits) or f"mixed signals (overall {overall:+.2f})"

    return TASignal(
        rsi=rsi, macd=macd_v, macd_signal=macd_sig, macd_hist=macd_hist_v,
        bb_pct=bb_v, adx=adx_v, plus_di=plus_di_v, minus_di=minus_di_v,
        stoch_k=stoch_k_v, stoch_d=stoch_d_v, williams_r=wr_v, cci=cci_v,
        atr=atr_v, atr_pct=atr_pct_v,
        ma5_dist=ma5_d, ma10_dist=ma10_d, ma20_dist=ma20_d, ma60_dist=ma60_d,
        ma_cross=ma_cross, donchian_pct=donchian_v, macd_divergence=macd_div,
        momentum=momentum, trend=trend, volatility=volatility, breakout=breakout,
        overall=overall, direction=direction, confidence=confidence,
        rationale=rationale,
    )
