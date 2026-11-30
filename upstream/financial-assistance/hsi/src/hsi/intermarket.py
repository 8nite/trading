"""Inter-market factors for HSI options.

Fetches external macro data via yfinance:
  - DXY (US Dollar Index): strongly inverse to HSI
  - HSCEI (Hang Seng China Enterprises Index): HSI's twin
  - USD/CNH: yuan weakness = HSI pressure

Plus HSI futures premium from Futu (HSIF vs spot).

Each factor maps to a 0-1 directional probability.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from .logging_setup import get_logger
except ImportError:
    from hsi.logging_setup import get_logger

log = get_logger(__name__)

# ---- Constants ----
DXY_SYMBOL = "DX-Y.NYB"
HSCEI_SYMBOL = "^HSCE"
USDCNH_SYMBOL = "CNH=X"
# Fallback tickers tried in order when CNH=X returns empty. yfinance periodically
# stops serving CNH=X (offshore yuan) and serves CNY=X (onshore) instead; the
# two are tightly correlated but the symbols are not interchangeable in the API.
USDCNH_FALLBACKS = ["CNY=X", "USDCNY=X"]
# Disk cache: write the last good value with a timestamp; if all yfinance calls
# fail in a future run, fall back to the cached value up to CACHE_MAX_AGE_DAYS
# days old. Beyond that, treat as 0.0 (neutral) and surface the staleness in logs.
_CACHE_PATH = Path(__file__).resolve().parents[2] / "data" / "state" / "intermarket_cache.json"
CACHE_MAX_AGE_DAYS = 7


@dataclass
class InterMarketSignal:
    dxy_change_5d: float      # DXY % change over 5 days
    hscei_corr_20d: float     # HSI-HSCEI correlation
    usdcnh_change_5d: float   # USD/CNH % change
    hsif_premium: float       # Deprecated (0.0), now handled by src/hsi/futures.py
    direction: str
    confidence: float
    prob_up: float


def _fetch_yf_ticker(symbol: str, period: str = "1mo") -> pd.DataFrame | None:
    """Fetch recent price data from yfinance. Returns None on failure."""
    try:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        df = ticker.history(period=period)
        if df is None or df.empty:
            log.warning("yf_empty", symbol=symbol)
            return None
        return df
    except Exception as e:
        log.warning("yf_fetch_failed", symbol=symbol, err=str(e))
        return None


def _pct_change(df: pd.DataFrame, lookback: int = 5) -> float:
    """% change over last N trading days."""
    if df is None or df.empty or len(df) < lookback:
        return 0.0
    closes = df["Close"].values
    if closes[-1] <= 0 or closes[-lookback] <= 0:
        return 0.0
    return float((closes[-1] - closes[-lookback]) / closes[-lookback])


def _fetch_usdcnh_with_fallback() -> pd.DataFrame | None:
    """Try CNH=X, then CNY=X, then USDCNY=X in order. Return the first non-empty."""
    for sym in [USDCNH_SYMBOL] + USDCNH_FALLBACKS:
        df = _fetch_yf_ticker(sym)
        if df is not None and not df.empty:
            if sym != USDCNH_SYMBOL:
                log.info("intermarket_usdcnh_fallback_hit", symbol=sym)
            return df
    log.warning("intermarket_usdcnh_all_failed",
                tried=[USDCNH_SYMBOL] + USDCNH_FALLBACKS)
    return None


def _read_cache() -> dict | None:
    """Read the on-disk intermarket cache. Returns None if missing/stale."""
    if not _CACHE_PATH.exists():
        return None
    try:
        return json.loads(_CACHE_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _cached_usdcnh_chg() -> float:
    """Return the cached USD/CNH 5d change if it's < CACHE_MAX_AGE_DAYS old.

    Beyond the age limit we return 0.0 (neutral) and log the staleness. Better
    to be neutral than to anchor a real decision on week-old macro data.
    """
    cached = _read_cache()
    if not cached:
        return 0.0
    age_days = (time.time() - cached.get("ts", 0)) / 86400
    if age_days > CACHE_MAX_AGE_DAYS:
        log.warning("intermarket_usdcnh_cache_too_old", age_days=round(age_days, 1))
        return 0.0
    return float(cached.get("usdcnh_chg_5d", 0.0))


def _save_intermarket_cache(dxy_chg: float, hscei_chg: float, usdcnh_chg: float) -> None:
    """Persist the latest values so a future yfinance outage can fall back."""
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_PATH.write_text(json.dumps({
            "ts": time.time(),
            "dxy_chg_5d": dxy_chg,
            "hscei_chg_5d": hscei_chg,
            "usdcnh_chg_5d": usdcnh_chg,
        }))
    except OSError as e:
        log.warning("intermarket_cache_save_failed", err=str(e))


def _rolling_corr(df1: pd.DataFrame, df2: pd.DataFrame, lookback: int = 20) -> float:
    """Rolling correlation between two DataFrames over N days."""
    if df1 is None or df2 is None or df1.empty or df2.empty:
        return 0.5
    common = df1[["Close"]].join(df2[["Close"]], lsuffix="_a", rsuffix="_b", how="inner")
    if len(common) < lookback:
        return 0.5
    c = common.iloc[-lookback:]
    return float(c["Close_a"].corr(c["Close_b"]))


def analyze(
    client=None,
    hsi_snapshot: dict | None = None,
    use_yfinance: bool = True,
) -> InterMarketSignal:
    """Compute inter-market signal (DXY, HSCEI, USDCNH).

    client: Optional FutuClient (kept for API compatibility)
    hsi_snapshot: HSI market snapshot (optional)
    use_yfinance: if False, skip external API calls (returns neutral)
    """
    prob_up = 0.50
    confidence = 0.0
    dxy_chg = 0.0
    hscei_chg = 0.0
    hscei_corr = 0.5
    usdcnh_chg = 0.0
    hsif_prem = 0.0

    # ── External (yfinance) ──
    if use_yfinance:
        # 1. DXY: inverse to HSI. DXY up → HSI down.
        dxy = _fetch_yf_ticker(DXY_SYMBOL)
        if dxy is not None and not dxy.empty:
            dxy_chg = _pct_change(dxy, 5)
            if dxy_chg > 0.01:
                prob_up -= 0.10  # DXY spiking → HSI pressured
                confidence += 0.15
            elif dxy_chg < -0.01:
                prob_up += 0.08  # DXY falling → HSI tailwind
                confidence += 0.10

        # 2. HSCEI correlation: how tightly is HSI tracking China?
        hscei = _fetch_yf_ticker(HSCEI_SYMBOL)
        if hscei is not None and not hscei.empty:
            hscei_chg = _pct_change(hscei, 5)
            # HSCEI leading HSI: if HSCEI is up but our model is bearish, reconsider
            if hscei_chg > 0.02:
                prob_up += 0.05  # China strength → HSI lift
                confidence += 0.08
            elif hscei_chg < -0.02:
                prob_up -= 0.05
                confidence += 0.08

        # 3. USD/CNH: yuan weakness = capital flight = HSI pressure.
        usdcnh = _fetch_usdcnh_with_fallback()
        usdcnh_chg = _pct_change(usdcnh, 5) if usdcnh is not None else _cached_usdcnh_chg()
        if usdcnh_chg > 0.005:  # CNH weakening >0.5%
            prob_up -= 0.08
            confidence += 0.12
        elif usdcnh_chg < -0.005:  # CNH strengthening
            prob_up += 0.06
            confidence += 0.10
        if usdcnh is None or usdcnh.empty:
            cached = _read_cache()
            if cached:
                age_days = (time.time() - cached.get("ts", 0)) / 86400
                log.info("intermarket_usdcnh_cache_fallback",
                         age_days=round(age_days, 1),
                         chg_5d=cached.get("usdcnh_chg_5d"))
                confidence *= 0.5

    prob_up = max(0.0, min(1.0, prob_up))
    confidence = min(max(confidence, 0.0), 1.0)

    direction = "NEUTRAL"
    if prob_up > 0.55:
        direction = "BULL"
    elif prob_up < 0.45:
        direction = "BEAR"

    # Persist successful intermarket values to disk for future fallback use.
    try:
        _save_intermarket_cache(dxy_chg, hscei_chg, usdcnh_chg)
    except Exception as e:
        log.warning("intermarket_cache_save_skipped", err=str(e))

    return InterMarketSignal(
        dxy_change_5d=round(dxy_chg, 4),
        hscei_corr_20d=round(hscei_corr, 2),
        usdcnh_change_5d=round(usdcnh_chg, 4),
        hsif_premium=round(hsif_prem, 1),
        direction=direction,
        confidence=round(confidence, 2),
        prob_up=round(prob_up, 4),
    )


# ── self-test ──
if __name__ == "__main__":
    sig = analyze(use_yfinance=True)
    print(f"Inter-market: DXY_5d={sig.dxy_change_5d:+.2%}  "
          f"HSCEI_corr={sig.hscei_corr_20d}  "
          f"USDCNH_5d={sig.usdcnh_change_5d:+.3%}")
    print(f"Direction: {sig.direction}  P(up)={sig.prob_up:.4f}  conf={sig.confidence:.2f}")
