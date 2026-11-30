"""Macro/bonds directional factor for HSI.

Rule-based factor using US Treasury yields, VIX, S&P 500, DXY — known
macro predictors of EM equity direction. Produces P(HSI up) ∈ (0, 1)
for the decision blend.

Signal sources:
  - Yield curve (10Y - 13W): steeper = risk-on for equities
  - 10Y yield momentum (5d): rapidly rising yields = tighter conditions
  - VIX regime (z-score): high VIX = contrarian bullish
  - S&P 500 overnight lead: 1d return momentum
  - DXY momentum: strong dollar = capital outflow from EM

Usage in run_signal.py:
    from hsi.macro import analyze
    macro_prob, macro_data = analyze(macro_df)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)


def _clamp(p: float, lo: float = 0.05, hi: float = 0.95) -> float:
    return max(lo, min(hi, p))


def build_macro_features(macro: pd.DataFrame) -> pd.DataFrame:
    """Compute macro signals from raw yfinance data (tnx, irx, vix, dxy, spx, hscei).

    Call .ffill().dropna() on raw data before passing.
    """
    df = macro.copy()
    df["yield_curve"] = df["tnx"] - df["irx"]
    df["yield_curve_5d_chg"] = df["yield_curve"].diff(5)
    df["tnx_5d_chg"] = df["tnx"].diff(5)
    df["tnx_zscore"] = (
        (df["tnx"] - df["tnx"].rolling(60).mean())
        / df["tnx"].rolling(60).std()
    )
    df["vix_zscore"] = (
        (df["vix"] - df["vix"].rolling(60).mean())
        / df["vix"].rolling(60).std()
    )
    df["vix_5d_chg"] = df["vix"].pct_change(5)
    df["spx_ret_1d"] = df["spx"].pct_change(1)
    df["spx_ret_20d"] = df["spx"].pct_change(20)
    df["spx_above_ma50"] = (df["spx"] > df["spx"].rolling(50).mean()).astype(float)
    df["dxy_5d_chg"] = df["dxy"].pct_change(5)
    df["dxy_zscore"] = (
        (df["dxy"] - df["dxy"].rolling(60).mean())
        / df["dxy"].rolling(60).std()
    )
    df["hscei_ret_5d"] = df["hscei"].pct_change(5)
    return df


def analyze(macro_df: pd.DataFrame) -> tuple[float, dict]:
    """Compute macro directional probability from latest macro data.

    Args:
        macro_df: DataFrame with columns [tnx, irx, vix, dxy, spx, hscei],
                  forward-filled, daily frequency. Must have ≥200 rows for
                  rolling computations.

    Returns:
        (prob_up, data_dict) where prob_up ∈ (0, 1) and data_dict contains
        the individual signal values for logging/debugging.
    """
    feats = build_macro_features(macro_df)
    if len(feats) < 200:
        log.warning("macro_insufficient_data", rows=len(feats), min=200)
        return 0.50, {"error": "insufficient_data"}

    latest = feats.iloc[-1]
    data = {}

    prob = 0.50

    # ── Signal 1: Yield curve level (10Y - 13W) ──────────────────────
    # AUC 0.730 (strongest single predictor). Steeper curve = risk-on.
    yc = latest["yield_curve"]
    data["yield_curve"] = round(yc, 3)
    yc_median = feats["yield_curve"].rolling(252).median().iloc[-1]
    if yc > yc_median + 0.5:
        prob += 0.06  # very steep = bullish
    elif yc > yc_median:
        prob += 0.03
    elif yc < yc_median - 0.5:
        prob -= 0.06  # flat/inverted = bearish
    elif yc < yc_median:
        prob -= 0.03

    # ── Signal 2: Yield curve change (5d) ────────────────────────────
    # AUC 0.685. Rapid steepening = stress.
    yc_chg = latest["yield_curve_5d_chg"]
    data["yield_curve_5d_chg"] = round(yc_chg, 3)
    if yc_chg < -0.20:
        prob -= 0.05  # rapid flattening = bearish
    elif yc_chg > 0.20:
        prob += 0.03  # gradual steepening = ok

    # ── Signal 3: 10Y yield momentum (5d) ────────────────────────────
    # AUC 0.662. Rapid rise = tighter financial conditions.
    tnx_chg = latest["tnx_5d_chg"]
    data["tnx_5d_chg"] = round(tnx_chg, 3)
    if tnx_chg > 0.30:
        prob -= 0.06  # yields spiking = bearish
    elif tnx_chg > 0.15:
        prob -= 0.03
    elif tnx_chg < -0.15:
        prob += 0.03  # yields falling = bullish

    # ── Signal 4: VIX regime (z-score) ───────────────────────────────
    # AUC 0.590. Contrarian: high VIX = oversold, bounce likely.
    vix_z = latest["vix_zscore"]
    data["vix_zscore"] = round(vix_z, 2) if pd.notna(vix_z) else None
    if pd.notna(vix_z):
        if vix_z > 1.5:
            prob += 0.06  # extreme fear = contrarian bullish
        elif vix_z > 0.5:
            prob += 0.03
        elif vix_z < -1.0:
            prob -= 0.04  # complacency = risk

    # ── Signal 5: S&P 500 overnight lead ─────────────────────────────
    # AUC 0.566. Positive US session = positive HK open.
    spx_1d = latest["spx_ret_1d"]
    data["spx_ret_1d"] = round(spx_1d, 4) if pd.notna(spx_1d) else None
    if pd.notna(spx_1d):
        if spx_1d > 0.01:
            prob += 0.04  # +1% US rally
        elif spx_1d > 0.005:
            prob += 0.02
        elif spx_1d < -0.01:
            prob -= 0.04
        elif spx_1d < -0.005:
            prob -= 0.02

    # ── Signal 6: S&P 20d momentum (mean reversion) ──────────────────
    # AUC 0.661. After 20d rally, HSI tends to revert.
    spx_20d = latest["spx_ret_20d"]
    data["spx_ret_20d"] = round(spx_20d, 4) if pd.notna(spx_20d) else None
    if pd.notna(spx_20d):
        if spx_20d > 0.05:
            prob -= 0.04  # overbought
        elif spx_20d < -0.05:
            prob += 0.04  # oversold bounce

    # ── Signal 7: DXY momentum (5d) ──────────────────────────────────
    # AUC 0.602. Strong dollar = capital outflow from EM.
    dxy_5d = latest["dxy_5d_chg"]
    data["dxy_5d_chg"] = round(dxy_5d, 4) if pd.notna(dxy_5d) else None
    if pd.notna(dxy_5d):
        if dxy_5d > 0.01:
            prob -= 0.04  # dollar rallying
        elif dxy_5d < -0.01:
            prob += 0.03  # dollar weakening

    data["macro_prob"] = round(prob, 3)
    return _clamp(prob), data
