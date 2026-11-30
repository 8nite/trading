"""Fundamental valuation factor for HSI.

Rule-based factor using dividend yield (2800.HK ETF), Fed Model
(dividend yield vs US 10Y Treasury), and HSCEI/HSI relative valuation.
Produces P(HSI up) for the decision blend.

Signal sources:
  - Dividend yield z-score: high yield = cheap = bullish (value)
  - Fed Model yield gap: div yield > bond yield = underpriced equities
  - Dividend yield momentum: rising yield (falling price) = oversold

Usage:
    from hsi.fundamental import analyze
    prob, data = analyze(etf_hist_df, macro_df)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)


def _clamp(p: float, lo: float = 0.05, hi: float = 0.95) -> float:
    return max(lo, min(hi, p))


def build_fundamental_features(etf_df: pd.DataFrame, macro_df: pd.DataFrame) -> pd.DataFrame:
    """Compute fundamental features from ETF data + macro data.

    Args:
        etf_df: DataFrame with Close and Dividends columns (from yfinance history).
        macro_df: DataFrame with tnx, hscei columns.
    """
    df = etf_df[["Close", "Dividends"]].copy() if "Dividends" in etf_df.columns else etf_df[["Close"]].copy()
    if "Dividends" not in df.columns:
        df["Dividends"] = 0.0

    # Trailing 252-day dividend yield
    df["div_t12m"] = df["Dividends"].rolling(252).sum()
    df["div_yield"] = df["div_t12m"] / df["Close"]
    df = df[df["div_yield"] > 0]

    # Dividend yield z-score (relative to own 1y history)
    df["dy_zscore"] = (
        (df["div_yield"] - df["div_yield"].rolling(252).mean())
        / df["div_yield"].rolling(252).std()
    )

    # Fed Model: dividend yield (%) minus 10Y Treasury yield (%)
    if "tnx" in macro_df.columns:
        df = df.join(macro_df["tnx"], how="left").ffill()
        df["yield_gap"] = df["div_yield"] * 100 - df["tnx"]
        df["yield_gap_zscore"] = (
            (df["yield_gap"] - df["yield_gap"].rolling(252).mean())
            / df["yield_gap"].rolling(252).std()
        )

    return df


def analyze(etf_df: pd.DataFrame, macro_df: pd.DataFrame) -> tuple[float, dict]:
    """Compute fundamental directional probability.

    Args:
        etf_df: ETF (2800.HK) history with Close and Dividends columns.
        macro_df: Macro DataFrame with tnx column.

    Returns:
        (prob_up, data_dict)
    """
    feats = build_fundamental_features(etf_df, macro_df)
    if len(feats) < 252:
        log.warning("fundamental_insufficient_data", rows=len(feats), min=252)
        return 0.50, {"error": "insufficient_data"}

    latest = feats.iloc[-1]
    data = {}
    prob = 0.50

    # ── Signal 1: Dividend yield z-score (value) ─────────────────────
    # High yield (cheap) = bullish. AUC 0.584.
    dyz = latest.get("dy_zscore")
    if pd.notna(dyz):
        data["dy_zscore"] = round(float(dyz), 2)
        if dyz > 1.0:
            prob += 0.05  # very cheap
        elif dyz > 0.5:
            prob += 0.03
        elif dyz < -1.0:
            prob -= 0.05  # very expensive
        elif dyz < -0.5:
            prob -= 0.03

    # ── Signal 2: Fed Model yield gap z-score ────────────────────────
    # Dividend yield > Treasury yield = equities underpriced. AUC 0.573.
    ygz = latest.get("yield_gap_zscore")
    if pd.notna(ygz):
        data["yield_gap_zscore"] = round(float(ygz), 2)
        if ygz > 1.0:
            prob += 0.05
        elif ygz > 0.5:
            prob += 0.02
        elif ygz < -1.0:
            prob -= 0.05
        elif ygz < -0.5:
            prob -= 0.02

    # ── Signal 3: Dividend yield level (absolute cheapness) ──────────
    dy = latest.get("div_yield")
    if pd.notna(dy):
        data["div_yield"] = round(float(dy), 4)
        dy_median = feats["div_yield"].rolling(252).median().iloc[-1]
        if dy > dy_median + 0.005:  # >0.5% above median
            prob += 0.03
        elif dy < dy_median - 0.005:
            prob -= 0.03

    data["fundamental_prob"] = round(prob, 3)
    return _clamp(prob), data
