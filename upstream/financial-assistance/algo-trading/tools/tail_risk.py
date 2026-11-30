"""Tail-Risk Module — vendored from virattt/ai-hedge-fund (MIT).

Source:
    https://github.com/virattt/ai-hedge-fund/blob/main/src/agents/nassim_taleb.py

What was kept (pure functions only — no LangGraph / financialdatasets.ai coupling):
    - calculate_kurtosis()         — excess kurtosis of returns (fat tails)
    - calculate_skewness()         — skewness of returns (asymmetry)
    - calculate_tail_ratio()       — 95th-pct upside / |5th-pct downside|
    - calculate_vol_of_vol()       — stability of volatility itself
    - detect_turkey_problem()      — low-vol regime followed by sudden jump
    - calculate_max_drawdown()     — peak-to-trough drawdown
    - score_tail_risk()            — composite 0-10 antifragility score

What was dropped (coupled to framework or LLM):
    - nassim_taleb_agent() entry point
    - analyze_antifragility(), analyze_convexity(), analyze_fragility() —
      these operate on financialdatasets.ai line-item models; we keep the
      tail-risk math only. The FundManager already has financial_rigor.py
      and ai-berkshire personas for fundamental analysis.
    - LLM-driven signal generation

Wired into:
    - risk/circuit_breakers.py — adds a tail-risk gate that flags held names
      with kurtosis >5 or turkey-problem signature → surfaces in /risk
      Telegram report and tightens sizing.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)


def _safe_float(value, default: float = 0.0) -> float:
    """Convert a value to float, returning default if NaN/invalid."""
    try:
        if pd.isna(value) or np.isnan(value):
            return default
        return float(value)
    except (ValueError, TypeError, OverflowError):
        return default


def calculate_kurtosis(returns: pd.Series, window: int | None = None) -> float:
    """Excess kurtosis of the return distribution.

    Vendored from: src/agents/nassim_taleb.py::analyze_tail_risk
    Interpretation:
        > 5: extremely fat tails (high crash risk)
        2-5: moderate fat tails
        ~0: Gaussian (rare in real markets — suspiciously thin)
        < 0: thin tails (platykurtic)

    Args:
        returns: pd.Series of period returns (e.g. daily pct_change)
        window: if set, uses rolling window kurtosis of the latest value.
                If None, uses the full-series kurtosis.
    """
    if returns is None or len(returns) < 4:
        return 0.0
    try:
        if window and len(returns) >= window:
            k = returns.rolling(window).kurt().iloc[-1]
        else:
            k = returns.kurt()
        return _safe_float(k)
    except Exception as exc:
        log.debug(f"kurtosis calc failed: {exc}")
        return 0.0


def calculate_skewness(returns: pd.Series, window: int | None = None) -> float:
    """Skewness of the return distribution.

    Vendored from: src/agents/nassim_taleb.py::analyze_tail_risk
    Interpretation:
        > 0.5: positive skew (more large gains than large losses) — favors longs
        -0.5..0.5: roughly symmetric
        < -0.5: negative skew (crash-prone — many small gains, few large losses)
    """
    if returns is None or len(returns) < 4:
        return 0.0
    try:
        if window and len(returns) >= window:
            s = returns.rolling(window).skew().iloc[-1]
        else:
            s = returns.skew()
        return _safe_float(s)
    except Exception as exc:
        log.debug(f"skewness calc failed: {exc}")
        return 0.0


def calculate_tail_ratio(returns: pd.Series) -> float:
    """Asymmetry between right-tail gains and left-tail losses.

    Vendored from: src/agents/nassim_taleb.py::analyze_tail_risk
    Formula: 95th-pct upside / |5th-pct downside|
        > 1.2: asymmetric upside (convex long profile)
        0.8-1.2: balanced tails
        < 0.8: asymmetric downside (concave / crash-prone)
    """
    if returns is None or len(returns) < 20:
        return 1.0
    try:
        positive = returns[returns > 0]
        negative = returns[returns < 0]
        if len(positive) < 5 or len(negative) < 5:
            return 1.0
        right_tail = float(np.percentile(positive, 95))
        left_tail = abs(float(np.percentile(negative, 5)))
        if left_tail <= 0:
            return 1.0
        return right_tail / left_tail
    except Exception as exc:
        log.debug(f"tail_ratio calc failed: {exc}")
        return 1.0


def calculate_max_drawdown(returns: pd.Series) -> float:
    """Maximum peak-to-trough drawdown as a negative fraction.

    Returns:
        A value in [-1, 0] where -0.30 = -30% max drawdown.
        Returns 0.0 for empty input.
    """
    if returns is None or len(returns) < 2:
        return 0.0
    try:
        cumulative = (1 + returns).cumprod()
        running_max = cumulative.cummax()
        drawdown = (cumulative - running_max) / running_max
        return _safe_float(drawdown.min())
    except Exception as exc:
        log.debug(f"max_drawdown calc failed: {exc}")
        return 0.0


def calculate_vol_of_vol(returns: pd.Series, base_window: int = 21, vol_window: int = 21) -> float:
    """Volatility-of-volatility: how stable is the volatility itself?

    Vendored from: src/agents/nassim_taleb.py::analyze_volatility_regime
    High vol-of-vol means regime change is likely — Taleb's signature
    signal for antifragile opportunities.

    Args:
        returns: daily returns Series
        base_window: rolling window for the volatility series (default 21d)
        vol_window: rolling window for std-of-vol (default 21d)

    Returns:
        The latest vol-of-vol reading. Higher = more unstable vol regime.
    """
    if returns is None or len(returns) < base_window + vol_window:
        return 0.0
    try:
        hist_vol = returns.rolling(base_window).std() * math.sqrt(252)
        vol_of_vol = hist_vol.rolling(vol_window).std()
        clean = vol_of_vol.dropna()
        if len(clean) == 0:
            return 0.0
        return _safe_float(clean.iloc[-1])
    except Exception as exc:
        log.debug(f"vol_of_vol calc failed: {exc}")
        return 0.0


def detect_turkey_problem(
    returns: pd.Series,
    quiet_window: int = 63,
    shock_z_threshold: float = 4.0,
) -> dict:
    """Detect the "turkey problem" — low-vol regime broken by a sudden shock.

    Vendored from: src/agents/nassim_taleb.py::analyze_volatility_regime
    The signature of a turkey: days of artificially suppressed volatility
    followed by a dislocation many standard deviations beyond the quiet
    regime's norm. These are Taleb's favorite short-volatility / fragility
    signals.

    Args:
        returns: pd.Series of daily returns
        quiet_window: number of days to consider as the "quiet regime"
        shock_z_threshold: how many std devs beyond quiet mean counts as shock

    Returns:
        {
            "is_turkey": bool,
            "quiet_mean": float,
            "quiet_std": float,
            "shock_return": float,
            "shock_z": float,
        }
    """
    result = {
        "is_turkey": False,
        "quiet_mean": 0.0,
        "quiet_std": 0.0,
        "shock_return": 0.0,
        "shock_z": 0.0,
    }
    if returns is None or len(returns) < quiet_window + 5:
        return result
    try:
        recent = returns.iloc[-(quiet_window + 1):-1]
        shock = returns.iloc[-1]
        quiet_std = _safe_float(recent.std())
        quiet_mean = _safe_float(recent.mean())
        result["quiet_mean"] = quiet_mean
        result["quiet_std"] = quiet_std
        result["shock_return"] = _safe_float(shock)
        if quiet_std > 0:
            z = abs((float(shock) - quiet_mean) / quiet_std)
            result["shock_z"] = z
            # Turkey problem: shock >N std devs beyond quiet regime, AND
            # quiet regime was unusually calm (std < 1.5%)
            if z >= shock_z_threshold and quiet_std < 0.015:
                result["is_turkey"] = True
        return result
    except Exception as exc:
        log.debug(f"turkey_problem calc failed: {exc}")
        return result


def calculate_vol_regime_ratio(returns: pd.Series, base_window: int = 21, ma_window: int = 63) -> float:
    """Current vol vs longer-term average vol.

    Vendored from: src/agents/nassim_taleb.py::analyze_volatility_regime
    Interpretation:
        < 0.7: dangerously low vol (turkey problem risk)
        0.9-1.3: normal vol regime
        1.3-2.0: elevated vol (opportunity for the antifragile)
        > 2.0: extreme vol (crisis mode)
    """
    if returns is None or len(returns) < ma_window + base_window:
        return 1.0
    try:
        hist_vol = returns.rolling(base_window).std() * math.sqrt(252)
        vol_ma = hist_vol.rolling(ma_window).mean()
        current = _safe_float(hist_vol.iloc[-1])
        avg = _safe_float(vol_ma.iloc[-1])
        if avg <= 0:
            return 1.0
        return current / avg
    except Exception as exc:
        log.debug(f"vol_regime calc failed: {exc}")
        return 1.0


# ── Composite scoring ──────────────────────────────────────────────────


@dataclass
class TailRiskAssessment:
    """Composite tail-risk assessment for a single ticker."""

    kurtosis: float
    skewness: float
    tail_ratio: float
    max_drawdown: float
    vol_of_vol: float
    vol_regime_ratio: float
    is_turkey: bool
    score: int                  # 0-10 antifragility score (higher = more antifragile)
    flags: list[str]            # human-readable warnings


def score_tail_risk(returns: pd.Series) -> TailRiskAssessment:
    """Composite 0-10 antifragility score for a return series.

    Combines the 6 metrics into a single score where 10 = antifragile
    (low kurtosis, positive skew, asymmetric upside, low drawdown, stable
    vol, no turkey signature) and 0 = fragile.

    This is the entry point called from `risk/circuit_breakers.py` to
    flag held positions that are silently fragile.
    """
    score = 0
    flags: list[str] = []

    kurt = calculate_kurtosis(returns)
    skew = calculate_skewness(returns)
    tail_ratio = calculate_tail_ratio(returns)
    max_dd = calculate_max_drawdown(returns)
    vov = calculate_vol_of_vol(returns)
    vol_regime = calculate_vol_regime_ratio(returns)
    turkey = detect_turkey_problem(returns)

    # 1. Kurtosis (max 2 points)
    if kurt < 2:
        score += 2
    elif kurt < 5:
        score += 1
        flags.append(f"moderate fat tails (kurtosis {kurt:.1f})")
    else:
        flags.append(f"extremely fat tails (kurtosis {kurt:.1f}) — crash risk")

    # 2. Skewness (max 2 points)
    if skew > 0.5:
        score += 2
    elif skew > -0.5:
        score += 1
    else:
        flags.append(f"negative skew ({skew:.2f}) — crash-prone")

    # 3. Tail ratio (max 2 points)
    if tail_ratio > 1.2:
        score += 2
    elif tail_ratio > 0.8:
        score += 1
    else:
        flags.append(f"asymmetric downside (tail ratio {tail_ratio:.2f})")

    # 4. Max drawdown (max 2 points)
    if max_dd > -0.15:
        score += 2
    elif max_dd > -0.30:
        score += 1
    else:
        flags.append(f"severe drawdown history ({max_dd:.1%})")

    # 5. Vol regime (max 1 point)
    if 0.9 <= vol_regime <= 1.3:
        score += 1
    elif vol_regime < 0.7:
        flags.append(f"dangerously low vol regime ({vol_regime:.2f}) — turkey risk")
    elif vol_regime > 2.0:
        flags.append(f"extreme vol regime ({vol_regime:.2f}) — crisis mode")

    # 6. Turkey problem (max 1 point — 0 if detected)
    if turkey["is_turkey"]:
        flags.append(
            f"TURKEY PROBLEM: shock {turkey['shock_z']:.1f}σ beyond quiet regime "
            f"(quiet std {turkey['quiet_std']:.3f})"
        )
    else:
        score += 1

    return TailRiskAssessment(
        kurtosis=kurt,
        skewness=skew,
        tail_ratio=tail_ratio,
        max_drawdown=max_dd,
        vol_of_vol=vov,
        vol_regime_ratio=vol_regime,
        is_turkey=turkey["is_turkey"],
        score=score,
        flags=flags,
    )
