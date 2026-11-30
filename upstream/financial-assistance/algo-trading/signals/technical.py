"""
Technical Analysis Signal

Fetches OHLCV bars from Alpaca and computes EMA/RSI/MACD/Volume
signals. Returns a normalized technical_score (-1.0 to +1.0).

Uses WEEKLY bars (switched from daily 2026-05-26) to align with
monthly/quarterly holding period. Daily bars produced signals
that flipped within days — too fast for strategic holding.
"""

import os
import pandas as pd
import pandas_ta as ta
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from db.log_setup import get_logger

# override=True: algo-trading/.env is authoritative over ambient env (2026-10-13
# env-precedence fix; see lessons/2026-10-13-root-env-overrides-app-env).
load_dotenv(override=True)

log = get_logger(__name__)

# TECH_MOMENTUM_V2 (default off): rebuild the technical score around the
# momentum anomaly instead of mean reversion. Evidence: 12-1 month momentum
# (Jegadeesh-Titman), 52-week-high proximity (George-Hwang), absolute/relative
# strength (dual momentum — Moskowitz; time-series momentum survives down
# markets). The v1 RSI term inverted this (RSI≥70 → −1) which systematically
# penalized the strongest stocks.
TECH_MOMENTUM_V2 = os.getenv("TECH_MOMENTUM_V2", "0").lower() in ("1", "true", "yes")

_alpaca_client: StockHistoricalDataClient | None = None

def get_alpaca_client() -> StockHistoricalDataClient:
    global _alpaca_client
    if _alpaca_client is None:
        _alpaca_client = StockHistoricalDataClient(
            api_key=os.getenv("ALPACA_API_KEY"),
            secret_key=os.getenv("ALPACA_SECRET_KEY"),
        )
    return _alpaca_client


def fetch_bars(ticker: str, days: int = 365) -> pd.DataFrame:
    """Fetch WEEKLY OHLCV bars. Primary: Alpaca; fallback: yfinance.

    Alpaca's paper tier blocks SIP data ("subscription does not permit
    querying recent SIP data"), which otherwise zeroes out all signals.
    On any Alpaca failure or empty result we fall back to yfinance weekly
    bars, normalized to the same lowercase schema callers expect.
    """
    df = _fetch_bars_alpaca(ticker, days)
    if df is not None and not df.empty:
        return df
    return _fetch_bars_yfinance(ticker, days)


def fetch_bars_daily(ticker: str, days: int = 60) -> pd.DataFrame:
    """Fetch DAILY OHLCV bars (chandelier exits, vol scaling). Same
    Alpaca→yfinance fallback chain as the weekly fetch."""
    df = _fetch_bars_alpaca(ticker, days, timeframe="day")
    if df is not None and not df.empty:
        return df
    return _fetch_bars_yfinance(ticker, days, interval="1d")


def _fetch_bars_alpaca(ticker: str, days: int, timeframe: str = "week") -> pd.DataFrame | None:
    try:
        client = get_alpaca_client()
        start = datetime.now(timezone.utc) - timedelta(days=days)
        end = datetime.now(timezone.utc)  # explicit end prevents fetching future bars
        req = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=TimeFrame.Week if timeframe == "week" else TimeFrame.Day,
            start=start,
            end=end,
        )
        bars = client.get_stock_bars(req)
        df = bars.df
        if df.empty:
            return None
        if isinstance(df.index, pd.MultiIndex):
            df = df.xs(ticker, level="symbol")
        df = df.sort_index()
        df.columns = [c.lower() for c in df.columns]
        return df
    except Exception as e:
        log.warning(f"{ticker} Alpaca bar fetch failed ({type(e).__name__}: {e}); trying yfinance")
        return None


def _fetch_bars_yfinance(ticker: str, days: int, interval: str = "1wk") -> pd.DataFrame:
    try:
        import yfinance as yf
        start = datetime.now(timezone.utc) - timedelta(days=days)
        end = datetime.now(timezone.utc)
        raw = yf.download(
            ticker,
            start=start.strftime("%Y-%m-%d"),
            end=end.strftime("%Y-%m-%d"),
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        if raw is None or raw.empty:
            return pd.DataFrame()
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        raw.columns = [str(c).lower() for c in raw.columns]
        keep = [c for c in ("open", "high", "low", "close", "volume") if c in raw.columns]
        df = raw[keep].copy()
        df = df.sort_index()
        df = df.dropna(subset=["close"])
        if not df.empty:
            log.info(f"{ticker} bars via yfinance fallback: {len(df)} {interval} bars")
        return df
    except Exception as e:
        log.warning(f"{ticker} yfinance fallback failed ({type(e).__name__}: {e})")
        return pd.DataFrame()


def detect_regime(df: pd.DataFrame) -> str:
    """ADX-based regime detection: trending or ranging."""
    if len(df) < 14:
        return "unknown"
    adx = ta.adx(df["high"], df["low"], df["close"], length=14)
    if adx is None or adx.empty:
        return "unknown"
    latest_adx = adx["ADX_14"].iloc[-1]
    return "trending" if latest_adx > 25 else "ranging"


def calc_ema_signal(df: pd.DataFrame) -> float:
    """EMA 9/21 crossover on WEEKLY bars. +1 bullish, -1 bearish."""
    if len(df) < 21:
        return 0.0
    ema9 = ta.ema(df["close"], length=9)
    ema21 = ta.ema(df["close"], length=21)
    if ema9 is None or ema21 is None:
        return 0.0
    if ema9.iloc[-1] > ema21.iloc[-1]:
        if len(ema9) > 3 and ema9.iloc[-4] < ema21.iloc[-4]:
            return 1.0  # Fresh crossover
        return 0.6
    else:
        if len(ema9) > 3 and ema9.iloc[-4] > ema21.iloc[-4]:
            return -1.0  # Fresh death cross
        return -0.6


def calc_rsi_signal(df: pd.DataFrame) -> float:
    """RSI(14) on WEEKLY bars. Overbought/oversold normalized to -1..+1."""
    if len(df) < 14:
        return 0.0
    rsi = ta.rsi(df["close"], length=14)
    if rsi is None or rsi.empty:
        return 0.0
    val = rsi.iloc[-1]
    if val >= 70:
        return -1.0
    if val <= 30:
        return 1.0
    return round((50 - val) / 20, 4)


# ─── Momentum v2 components (TECH_MOMENTUM_V2=1) ─────────────────────────────

_spy_cache: dict = {"date": None, "close": None}


def _spy_11m_return() -> float | None:
    """SPY ~11-month return (52w→1w ago), cached per day. None if unavailable."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if _spy_cache["date"] == today and _spy_cache["close"] is not None:
        return _spy_cache["close"]
    try:
        spy = fetch_bars("SPY", days=400)
        if spy is None or spy.empty or len(spy) < 10:
            return None
        c = spy["close"]
        ret = float(c.iloc[-2] / c.iloc[0] - 1)  # skip current partial week
        _spy_cache.update({"date": today, "close": ret})
        return ret
    except Exception as e:
        log.debug(f"SPY benchmark return failed: {e}")
        return None


def calc_momentum_signal(df: pd.DataFrame) -> float:
    """12-1 month momentum: 11-month return ENDING ~1 month ago.

    Strong persistent anomaly (Jegadeesh-Titman 1993; Asness et al. 2014).
    Skipping the most recent month avoids short-term reversal contamination.
    Maps ±30% 11-month return to ±1.0 (continuous, clamped).
    """
    if len(df) < 10:
        return 0.0
    c = df["close"]
    then = c.iloc[max(0, len(c) - 5)]   # ~1 month ago (reversal window end)
    first = c.iloc[0]                    # ~1 year ago (series start)
    if first <= 0:
        return 0.0
    ret = float(then / first - 1)
    return round(max(-1.0, min(1.0, ret / 0.30)), 4)


def calc_52wh_signal(df: pd.DataFrame) -> float:
    """52-week-high proximity (George-Hwang 2004): near-high → continuation.

    close/52w-high ∈ (0,1]; maps 0.80→0, 1.00→+1 (unbounded below → 0).
    """
    if len(df) < 10:
        return 0.0
    high52 = float(df["close"].tail(52).max())
    if high52 <= 0:
        return 0.0
    ratio = float(df["close"].iloc[-1]) / high52
    return round(max(0.0, min(1.0, (ratio - 0.80) / 0.20)), 4)


def calc_rs_spy_signal(df: pd.DataFrame) -> float:
    """Relative strength vs SPY over ~11 months (dual momentum, Antonacci).

    Excess return ±20% maps to ±1.0 (clamped) — requires BOTH relative and
    absolute strength for a full score (absolute handled by calc_momentum_signal).
    """
    spy_ret = _spy_11m_return()
    if spy_ret is None or len(df) < 10:
        return 0.0
    c = df["close"]
    ret = float(c.iloc[-1] / c.iloc[0] - 1)
    excess = ret - spy_ret
    return round(max(-1.0, min(1.0, excess / 0.20)), 4)


def calc_rsi_trend_signal(df: pd.DataFrame) -> float:
    """RSI(14) trend framing (v2): strength confirms momentum, weakness warns.

    Inverse of the v1 mean-reversion mapping: (val−50)/25 clamped — RSI 75 → +1,
    RSI 25 → −1. Momentum stocks sustain elevated RSI; penalizing them (v1)
    fought the momentum factor this engine's fundamental side favored.
    """
    if len(df) < 14:
        return 0.0
    rsi = ta.rsi(df["close"], length=14)
    if rsi is None or rsi.empty:
        return 0.0
    val = rsi.iloc[-1]
    return round(max(-1.0, min(1.0, (val - 50) / 25)), 4)


def calc_macd_signal(df: pd.DataFrame) -> float:
    """MACD histogram on WEEKLY bars. Positive = bullish, negative = bearish."""
    if len(df) < 26:
        return 0.0
    macd = ta.macd(df["close"])
    if macd is None or macd.empty:
        return 0.0
    hist = macd["MACDh_12_26_9"].iloc[-1]
    prev_hist = macd["MACDh_12_26_9"].iloc[-2] if len(macd) > 1 else 0
    if hist > 0 and hist > prev_hist:
        return 1.0
    if hist > 0:
        return 0.5
    if hist < 0 and hist < prev_hist:
        return -1.0
    if hist < 0:
        return -0.5
    return 0.0


def calc_volume_signal(df: pd.DataFrame) -> float:
    """Volume vs 20-week average on WEEKLY bars. Confirms price direction."""
    if len(df) < 20:
        return 0.0
    avg_vol = df["volume"].tail(20).mean()
    latest_vol = df["volume"].iloc[-1]
    latest_close = df["close"].iloc[-1]
    prev_close = df["close"].iloc[-2] if len(df) > 1 else latest_close

    vol_ratio = latest_vol / avg_vol if avg_vol > 0 else 1.0
    price_up = latest_close > prev_close

    if vol_ratio > 1.5 and price_up:
        return 1.0
    if vol_ratio > 1.5 and not price_up:
        return -1.0
    if vol_ratio > 1.2 and price_up:
        return 0.5
    if vol_ratio > 1.2 and not price_up:
        return -0.5
    return 0.0


def calc_technical_score(ticker: str) -> dict:
    """
    Compute weighted technical score for a ticker.
    Returns: { score, regime, components, avg_volume, bar_count, latest_close, atr }
    """
    try:
        df = fetch_bars(ticker, days=365)  # 52 weekly bars need ~1 year of data
    except Exception as e:
        log.warning(f"{ticker} bar fetch failed: {e}")
        return {"score": 0.0, "regime": "unknown", "error": f"fetch_failed: {e}"}

    if df.empty or len(df) < 26:
        bar_count = len(df) if not df.empty else 0
        log.warning(f"{ticker} insufficient weekly bars: {bar_count} (need 26)")
        return {"score": 0.0, "regime": "unknown", "error": "insufficient_bars", "bar_count": bar_count}

    regime = detect_regime(df)
    avg_vol = df["volume"].tail(20).mean()

    # Liquidity check on weekly volume (100k/week ≈ 20k/day)
    if avg_vol < 100_000:
        log.info(f"{ticker} rejected — low liquidity: weekly_avg_vol={avg_vol:,.0f}")
        return {"score": 0.0, "regime": regime, "error": "low_liquidity", "avg_volume": avg_vol}

    ema_s = calc_ema_signal(df)
    macd_s = calc_macd_signal(df)
    vol_s = calc_volume_signal(df)

    if TECH_MOMENTUM_V2:
        # Momentum-led blend: 60% momentum block (mom/rs/52wH) + 40% trend confirm.
        mom_s = calc_momentum_signal(df)
        rs_s = calc_rs_spy_signal(df)
        wh_s = calc_52wh_signal(df)
        rsi_s = calc_rsi_trend_signal(df)
        score = (
            mom_s * 0.30 + rs_s * 0.15 + wh_s * 0.15 +
            rsi_s * 0.10 + ema_s * 0.15 + macd_s * 0.10 + vol_s * 0.05
        )
        score = round(max(-1.0, min(1.0, score)), 4)
        components = {
            "momentum": round(mom_s, 4),
            "rs_spy": round(rs_s, 4),
            "high52w": round(wh_s, 4),
            "rsi_trend": round(rsi_s, 4),
            "ema": round(ema_s, 4),
            "macd": round(macd_s, 4),
            "volume": round(vol_s, 4),
        }
        score_version = "momentum_v2"
    else:
        rsi_s = calc_rsi_signal(df)
        score = (ema_s * 0.35) + (rsi_s * 0.25) + (macd_s * 0.25) + (vol_s * 0.15)
        score = round(max(-1.0, min(1.0, score)), 4)
        components = {
            "ema": round(ema_s, 4),
            "rsi": round(rsi_s, 4),
            "macd": round(macd_s, 4),
            "volume": round(vol_s, 4),
        }
        score_version = "mean_rev_v1"

    latest_close = round(df["close"].iloc[-1], 4)

    atr_series = ta.atr(df["high"], df["low"], df["close"], length=14)
    atr = round(atr_series.iloc[-1], 4) if atr_series is not None else None

    # RSI raw value for logging
    rsi_series = ta.rsi(df["close"], length=14)
    rsi_val = round(rsi_series.iloc[-1], 1) if rsi_series is not None and not rsi_series.empty else None

    log.debug(
        f"{ticker} tech (weekly): bars={len(df)}, regime={regime}, close={latest_close}, "
        f"atr={atr}, wkly_avg_vol={avg_vol:,.0f} | "
        f"ema={ema_s:+.2f} rsi={rsi_val}({rsi_s:+.2f}) macd={macd_s:+.2f} vol={vol_s:+.2f} → score={score:+.4f}"
    )

    return {
        "score": score,
        "score_version": score_version,
        "regime": regime,
        "components": components,
        "indicators": {
            "rsi_value": rsi_val,
            "avg_volume": round(avg_vol),
        },
        "avg_volume": round(avg_vol),
        "bar_count": len(df),
        "latest_close": latest_close,
        "atr": atr,
    }
