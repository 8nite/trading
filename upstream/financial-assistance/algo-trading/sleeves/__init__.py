"""
FundManager — Sleeve Framework (Phase B).

A fund manager runs multiple uncorrelated strategies (sleeves) under one
risk budget. Each sleeve has:
- its own universe
- its own signal logic / scoring
- its own sizing rule
- its own typical holding period

The PortfolioAggregator merges sleeve signals under a unified risk budget,
enforcing per-sleeve capital allocation, sector caps, and per-position caps.

Default 3 sleeves (per architecture v2):
- Momentum (40%) — multi-TF TA, price trends, RSI/MACD
- Catalyst  (30%) — insider buys, news, earnings surprises
- Value     (20%) — P/E, P/B, FCF yield, debt/equity
- MacroTilt (10%) — regime-driven directional bets (initialized as 0% by default)

Each sleeve produces a ranked list of (ticker, score, weight) candidates.
The aggregator then enforces constraints and produces the final order list.

Per-sleeve P&L attribution is computed by `attribute_pnl_by_sleeve()` and
written to MongoDB on each run.
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

import yfinance as yf

from db.log_setup import get_logger, log_event, new_trace
from db.mongo import get_collection

log = get_logger(__name__)

# ── Config (env-driven) ────────────────────────────────────────────────

SLEEVE_MOMENTUM_PCT = float(os.getenv("SLEEVE_MOMENTUM_PCT", "0.40"))
SLEEVE_CATALYST_PCT = float(os.getenv("SLEEVE_CATALYST_PCT", "0.30"))
SLEEVE_VALUE_PCT = float(os.getenv("SLEEVE_VALUE_PCT", "0.20"))
SLEEVE_MACROTILT_PCT = float(os.getenv("SLEEVE_MACROTILT_PCT", "0.10"))
SECTOR_CAP_PCT = float(os.getenv("SECTOR_CAP_PCT", "0.30"))
MAX_POSITION_PCT = float(os.getenv("MAX_POSITION_PCT", "0.05"))

# MongoDB collections
SLEEVE_CANDIDATES_COLLECTION = "sleeve_candidates"
SLEEVE_ATTRIBUTION_COLLECTION = "sleeve_attribution"


# ── Data classes ───────────────────────────────────────────────────────


@dataclass
class SleeveCandidate:
    """A single (ticker, score) candidate from a sleeve."""
    ticker: str
    sleeve: str
    score: float               # in [-1, +1]; higher = stronger signal
    weight: float = 0.0        # fraction of equity to allocate, set by aggregator
    sector: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class AggregatedOrder:
    """Final order from the aggregator after risk budget + caps applied."""
    ticker: str
    sleeve: str
    score: float
    target_weight: float       # fraction of equity
    target_dollar: float       # = target_weight × equity
    sector: str | None = None
    reason: str = ""


# ── Sleeve protocol ────────────────────────────────────────────────────


@runtime_checkable
class Sleeve(Protocol):
    """Protocol that every sleeve must implement.

    A sleeve is a self-contained signal generator. It does not know about
    the rest of the portfolio — it just produces ranked candidates.
    """
    name: str
    capital_weight: float      # fraction of total equity this sleeve can deploy
    holding_period_days: int   # typical hold
    description: str

    def score_ticker(self, ticker: str) -> SleeveCandidate | None:
        """Return a SleeveCandidate with a score in [-1, +1], or None to skip.

        Should be fast (no network) — caller is expected to have data ready.
        """
        ...

    def universe(self) -> list[str]:
        """Return the candidate universe (list of tickers) for this sleeve."""
        ...


# ── Default sleeves ────────────────────────────────────────────────────


class MomentumSleeve:
    """Multi-timeframe momentum: SMA distance + Hurst regime + ADX strength.

    Score range: -1 (strong downtrend) to +1 (strong uptrend).

    Multi-strategy blend (upgraded 2026-06-28 with ai-hedge-fund indicators):
      1. SMA-50 distance — direction of trend (existing logic)
      2. Hurst exponent — regime gate (is the series trending or mean-reverting?)
      3. ADX — trend-strength gate (boost strong trends, dampen chop)

    The Hurst and ADX gates scale the SMA-distance score so the sleeve
    fires stronger signals on clean trends and dampens signals on
    mean-reverting or choppy names.
    """
    name = "Momentum"
    capital_weight = SLEEVE_MOMENTUM_PCT
    holding_period_days = 60
    description = "Multi-timeframe technical momentum (SMA + Hurst regime + ADX)"

    def universe(self) -> list[str]:
        return []

    def score_ticker(self, ticker: str) -> SleeveCandidate | None:
        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="6mo", interval="1d", auto_adjust=True)
            if hist is None or len(hist) < 30:
                return None
            close = hist["Close"]
            sma_50 = close.rolling(50).mean().iloc[-1]
            sma_20 = close.rolling(20).mean().iloc[-1]
            current = float(close.iloc[-1])
            if sma_50 <= 0 or current <= 0:
                return None
            # Direction from SMA-50 distance
            sma_score = (current - sma_50) / sma_50
            sma_score = max(-1.0, min(1.0, float(sma_score) * 5.0))

            # --- Hurst regime gate (added 2026-06-28) ---
            # H > 0.5: trending → momentum signals are reliable
            # H < 0.4: mean-reverting → dampen momentum (it's noise)
            hurst_gate = 0.7
            hurst_val: float | None = None
            try:
                from signals.technicals import calculate_hurst_exponent
                if len(close) >= 22:
                    hurst_val = calculate_hurst_exponent(close)
                    if hurst_val > 0.5:
                        hurst_gate = 1.0
                    elif hurst_val < 0.4:
                        hurst_gate = 0.3
                    else:
                        hurst_gate = 0.7
            except Exception as exc:
                log.debug(f"Hurst gate skipped for {ticker}: {exc}")

            # --- ADX trend-strength gate (added 2026-06-28) ---
            # ADX > 25: strong trend → boost
            # ADX < 20: weak/no trend → dampen
            adx_gate = 1.0
            adx_val: float | None = None
            try:
                from signals.technicals import calculate_adx
                if all(col in hist.columns for col in ["High", "Low", "Close"]):
                    adx_df = hist.rename(columns={"High": "high", "Low": "low", "Close": "close"})
                    adx_out = calculate_adx(adx_df, period=14)
                    if len(adx_out) > 0:
                        adx_val = float(adx_out["adx"].iloc[-1])
                        if not math.isnan(adx_val):
                            if adx_val > 25:
                                adx_gate = 1.2
                            elif adx_val < 20:
                                adx_gate = 0.5
                            else:
                                adx_gate = 1.0
            except Exception as exc:
                log.debug(f"ADX gate skipped for {ticker}: {exc}")

            # Combined: SMA direction × Hurst regime × ADX strength
            score = sma_score * hurst_gate * adx_gate
            score = max(-1.0, min(1.0, float(score)))
            sector = _get_sector(ticker)
            metadata: dict = {
                "price": current,
                "sma_20": float(sma_20),
                "sma_50": float(sma_50),
                "above_sma50_pct": round((current - sma_50) / sma_50 * 100, 2),
                "sma_score": round(sma_score, 3),
                "hurst_gate": round(hurst_gate, 2),
                "adx_gate": round(adx_gate, 2),
            }
            if hurst_val is not None:
                metadata["hurst"] = round(hurst_val, 3)
            if adx_val is not None and not math.isnan(adx_val):
                metadata["adx"] = round(adx_val, 1)
            return SleeveCandidate(
                ticker=ticker, sleeve=self.name, score=round(score, 3),
                sector=sector, metadata=metadata,
            )
        except Exception as exc:
            log.warning(f"MomentumSleeve.score_ticker({ticker}) failed: {exc}")
            return None


class CatalystSleeve:
    """Insider + news + earnings catalyst sleeve.

    Score range: -1 (heavy insider selling + bearish news) to +1 (heavy
    insider buying + bullish news + imminent earnings beat).
    """
    name = "Catalyst"
    capital_weight = SLEEVE_CATALYST_PCT
    holding_period_days = 21
    description = "Insider transactions, news sentiment, upcoming earnings"

    def universe(self) -> list[str]:
        return []

    def score_ticker(self, ticker: str) -> SleeveCandidate | None:
        # Pull insider activity (form 4) and recent news, combine
        try:
            insider_score = 0.0
            news_score = 0.0
            metadata: dict = {}

            # Insider score
            try:
                from signals.catalysts import get_insider_signal
                insider = get_insider_signal(ticker, force=False)
                if insider and insider.get("net_value"):
                    # Scale to [-1, +1] with $1M = strong signal
                    insider_score = max(-1.0, min(1.0, float(insider["net_value"]) / 5_000_000))
                    metadata["insider_net_value"] = float(insider["net_value"])
                    metadata["insider_buyers"] = insider.get("top_buyers", [])
            except Exception as exc:
                log.debug(f"insider signal unavailable for {ticker}: {exc}")

            # News score (cached)
            try:
                from signals.news import get_news_score
                news = get_news_score(ticker, force=False)
                if news and news.get("compound") is not None:
                    # VADER compound is already in [-1, +1]
                    news_score = float(news["compound"])
                    metadata["news_compound"] = news_score
                    metadata["news_articles"] = news.get("article_count", 0)
            except Exception as exc:
                log.debug(f"news signal unavailable for {ticker}: {exc}")

            # Combined catalyst score (equal weight, unless one is missing)
            components = []
            if insider_score != 0.0 or metadata.get("insider_buyers"):
                components.append(insider_score)
            if news_score != 0.0:
                components.append(news_score)
            if not components:
                return None
            score = sum(components) / len(components)
            return SleeveCandidate(
                ticker=ticker, sleeve=self.name, score=round(score, 3),
                sector=_get_sector(ticker), metadata=metadata,
            )
        except Exception as exc:
            log.warning(f"CatalystSleeve.score_ticker({ticker}) failed: {exc}")
            return None


class ValueSleeve:
    """Value sleeve: P/E, P/B, FCF yield, debt/equity + intrinsic-value MOS.

    Two-stage scoring:
      1. Relative-multiple screen (PE / PB / FCF yield / D/E) — unchanged
         behavior, original FundManager logic.
      2. Intrinsic-value MOS boost — added 2026-06-28, vendored from
         virattt/ai-hedge-fund valuation.py. When fundamentals data is
         available, compute the 4-method blended intrinsic value and add
         a margin-of-safety score boost.

    Boost map (additive, not replacement):
      MOS > +25%  → +0.5  (deep value, Buffett-style)
      MOS +5..25% → +0.2  (fair value)
      MOS -5..+5% → 0.0   (neutral)
      MOS < -5%   → -0.3  (overvalued → penalty)

    The final score is clamped to [-1, +1] and degrades gracefully to
    relative-multiple-only when fundamentals data is missing.
    """
    name = "Value"
    capital_weight = SLEEVE_VALUE_PCT
    holding_period_days = 120
    description = "Relative multiples + intrinsic-value MOS (ai-hedge-fund valuation blend)"

    def universe(self) -> list[str]:
        return []

    def score_ticker(self, ticker: str) -> SleeveCandidate | None:
        try:
            t = yf.Ticker(ticker)
            info = t.info or {}
            pe = info.get("trailingPE") or info.get("forwardPE")
            pb = info.get("priceToBook")
            fcf_yield = info.get("freeCashflowYield")
            de = info.get("debtToEquity")
            if pe is None and pb is None and fcf_yield is None:
                return None

            # --- Stage 1: relative-multiple screen (unchanged) ---
            components = []
            metadata: dict = {}
            if pe is not None and pe > 0:
                pe_score = max(-1.0, min(1.0, (30.0 - float(pe)) / 30.0))
                components.append(pe_score)
                metadata["pe"] = float(pe)
            if pb is not None and pb > 0:
                pb_score = max(-1.0, min(1.0, (3.0 - float(pb)) / 3.0))
                components.append(pb_score)
                metadata["pb"] = float(pb)
            if fcf_yield is not None:
                fcf_score = max(-1.0, min(1.0, float(fcf_yield) * 5.0))
                components.append(fcf_score)
                metadata["fcf_yield"] = float(fcf_yield)
            if de is not None:
                de_score = max(-1.0, min(1.0, (1.0 - float(de) / 200.0)))
                components.append(de_score)
                metadata["de"] = float(de)
            if not components:
                return None
            score = sum(components) / len(components)

            # --- Stage 2: intrinsic-value MOS boost (added 2026-06-28) ---
            try:
                from tools.intrinsic_value import (
                    compute_blended_intrinsic_value,
                    get_financial_line_items,
                )
                line_items = get_financial_line_items(ticker)
                if line_items:
                    valuation = compute_blended_intrinsic_value(line_items)
                    if valuation is not None:
                        metadata["mos_pct"] = round(valuation.margin_of_safety_pct * 100, 2)
                        metadata["intrinsic_value"] = round(valuation.blended_value, 0)
                        metadata["methods_used"] = valuation.methods_used
                        if valuation.wacc:
                            metadata["wacc"] = round(valuation.wacc * 100, 2)
                        # Boost map
                        mos = valuation.margin_of_safety_pct
                        if mos > 0.25:
                            score += 0.5
                        elif mos > 0.05:
                            score += 0.2
                        elif mos < -0.05:
                            score -= 0.3
                        # -5%..+5% is neutral (no boost)
            except Exception as exc:
                log.debug(f"intrinsic-value boost skipped for {ticker}: {exc}")

            score = max(-1.0, min(1.0, float(score)))
            return SleeveCandidate(
                ticker=ticker, sleeve=self.name, score=round(score, 3),
                sector=info.get("sector"), metadata=metadata,
            )
        except Exception as exc:
            log.warning(f"ValueSleeve.score_ticker({ticker}) failed: {exc}")
            return None


# ── Sleeve registry ────────────────────────────────────────────────────


# ── MacroTilt sleeve (4th, regime-driven) ────────────────────────────
#
# Idea: rather than picking individual names, MacroTilt overweight
# the *sectors* that historically do well in the current macro regime.
# The sleeve then surfaces 2-3 large-cap names per favored sector.
#
# Regime → sector tilt map (simplified Bridgewater All Weather):
#   EXPANSION   → overweight cyclicals, financials, tech
#                  underweight defensives, utilities
#   TIGHTENING  → overweight financials (steepener), commodities
#                  underweight long-duration tech/growth
#   STAGFLATION → overweight commodities, energy, materials
#                  underweight bonds, long-duration growth
#   RECESSION   → overweight defensives, healthcare, staples
#                  underweight cyclicals, discretionary
#   TRANSITION  → neutral (mid-cycle; no tilt)
#
# Within each favored sector, we pick 2-3 large-cap names by market cap
# (yfinance.info.market_cap) so the sleeve focuses on liquid, investable
# names rather than penny stocks. Names are scored by sector alignment
# (always positive if sector is favored) and recent momentum (so the
# sleeve isn't a pure top-down bet — it also respects the tape).
#


# Static universe — 3 large-caps per sector that are well-known and
# liquid. The "best 3" may change over time; this is a deliberately
# conservative pick set that the sleeve rotates through.
SECTOR_TICKER_UNIVERSE: dict[str, list[str]] = {
    "Energy": ["XOM", "CVX", "COP"],
    "Materials": ["LIN", "APD", "ECL"],
    "Industrials": ["HON", "UNP", "CAT"],
    "Consumer Discretionary": ["AMZN", "HD", "MCD"],
    "Consumer Staples": ["PG", "KO", "WMT"],
    "Health Care": ["UNH", "JNJ", "LLY"],
    "Financials": ["JPM", "BAC", "GS"],
    "Real Estate": ["PLD", "AMT", "CCI"],
    "Information Technology": ["AAPL", "MSFT", "NVDA"],
    "Communication Services": ["GOOGL", "META", "NFLX"],
    "Utilities": ["NEE", "DUK", "SO"],
}

# Sector tilt per regime: weight per sector. Sum is normalized to 1.0
# at scoring time. Positive = overweight, negative = underweight.
REGIME_SECTOR_TILT: dict[str, dict[str, float]] = {
    "EXPANSION": {
        "Information Technology": +0.30, "Financials": +0.25,
        "Consumer Discretionary": +0.20, "Industrials": +0.20,
        "Materials": +0.15,
        "Utilities": -0.30, "Consumer Staples": -0.25,
        "Real Estate": -0.15, "Health Care": -0.10,
    },
    "TIGHTENING": {
        "Financials": +0.35, "Energy": +0.25, "Materials": +0.20,
        "Information Technology": -0.10,
        "Real Estate": -0.30, "Utilities": -0.15,
        "Consumer Staples": -0.10,
    },
    "STAGFLATION": {
        "Energy": +0.40, "Materials": +0.30, "Consumer Staples": +0.15,
        "Information Technology": -0.25, "Consumer Discretionary": -0.25,
        "Real Estate": -0.20,
    },
    "RECESSION": {
        "Health Care": +0.30, "Consumer Staples": +0.30, "Utilities": +0.20,
        "Communication Services": +0.10,
        "Consumer Discretionary": -0.30, "Industrials": -0.25,
        "Materials": -0.20, "Financials": -0.20, "Real Estate": -0.15,
    },
    "TRANSITION": {},  # neutral, no tilt
    "UNKNOWN": {},      # neutral, no tilt
}


class MacroTiltSleeve:
    """Regime-driven directional bets at the sector level.

    Picks 2-3 large-cap names per favored sector and assigns scores
    based on (a) the sector's regime tilt and (b) the stock's recent
    momentum (so we don't fight the tape).

    Returns no candidates if the regime is UNKNOWN/TRANSITION.
    """
    name = "MacroTilt"
    capital_weight = SLEEVE_MACROTILT_PCT
    holding_period_days = 45
    description = "Regime-driven sector tilt (cyclicals in EXPANSION, defensives in RECESSION)"

    # Cache the regime for the lifetime of the process
    _cached_regime: str | None = None
    _cached_at: float = 0.0

    @classmethod
    def _get_regime(cls, max_age_sec: int = 3600) -> str:
        """Get current macro regime, cached for 1h."""
        if cls._cached_regime is not None and (time.time() - cls._cached_at) < max_age_sec:
            return cls._cached_regime
        try:
            from signals.macro import get_macro_signal
            signal = get_macro_signal()
            cls._cached_regime = signal.regime
            cls._cached_at = time.time()
            return cls._cached_regime
        except Exception as exc:
            log.warning(f"MacroTiltSleeve: regime fetch failed: {exc}")
            return "UNKNOWN"

    def universe(self) -> list[str]:
        regime = self._get_regime()
        tilt = REGIME_SECTOR_TILT.get(regime, {})
        if not tilt:
            return []
        # Pick sectors with positive tilt (overweights)
        favored_sectors = [s for s, w in tilt.items() if w > 0]
        # 2-3 large-caps per favored sector
        tickers: list[str] = []
        for sector in favored_sectors:
            tickers.extend(SECTOR_TICKER_UNIVERSE.get(sector, [])[:3])
        return tickers

    def score_ticker(self, ticker: str) -> SleeveCandidate | None:
        try:
            regime = self._get_regime()
            tilt = REGIME_SECTOR_TILT.get(regime, {})
            if not tilt:
                return None  # neutral regime → no MacroTilt bets
            # Find this ticker's sector
            sector = _get_sector(ticker)
            if not sector or sector not in tilt:
                return None
            sector_tilt = tilt[sector]  # [-1, +1]-ish
            # Combine with recent momentum (5-day price change) so we
            # don't pick a sector that just had a big rally
            try:
                hist = yf.Ticker(ticker).history(period="1mo", interval="1d", auto_adjust=True)
                if hist is None or len(hist) < 5:
                    momentum = 0.0
                else:
                    closes = hist["Close"].dropna()
                    momentum = (float(closes.iloc[-1]) / float(closes.iloc[-5]) - 1.0)
                    # Clamp to [-0.2, +0.2] so a single stock's recent move
                    # doesn't dominate the sector tilt
                    momentum = max(-0.2, min(0.2, momentum))
            except Exception:
                momentum = 0.0
            # Combined score: sector_tilt (sign + magnitude) is the
            # primary signal; momentum adds a small confirmation/filter
            # (don't buy into a sector that's been falling this week).
            # Map sector_tilt from [-1, +1] roughly to score range, and
            # if momentum is strongly negative (>5% in 5d), penalize.
            score = sector_tilt * 0.7
            if momentum < -0.05:
                score -= 0.2
            elif momentum > 0.05:
                score += 0.1
            # Only emit candidates with positive final score
            if score <= 0:
                return None
            return SleeveCandidate(
                ticker=ticker,
                sleeve=self.name,
                score=round(max(0.0, min(1.0, score)), 3),
                sector=sector,
                metadata={
                    "regime": regime,
                    "sector_tilt": sector_tilt,
                    "momentum_5d": round(momentum, 4),
                },
            )
        except Exception as exc:
            log.warning(f"MacroTiltSleeve.score_ticker({ticker}) failed: {exc}")
            return None


# Add the macro_tilt capital to the default sleeves
SLEEVE_DEFAULT_ALLOC: dict[str, float] = {
    "Momentum": SLEEVE_MOMENTUM_PCT,
    "Catalyst": SLEEVE_CATALYST_PCT,
    "Value": SLEEVE_VALUE_PCT,
    "MacroTilt": SLEEVE_MACROTILT_PCT,
}


def default_sleeves() -> list[Sleeve]:
    """Return the default 4-sleeve set (Momentum + Catalyst + Value + MacroTilt)."""
    return [MomentumSleeve(), CatalystSleeve(), ValueSleeve(), MacroTiltSleeve()]


# ── Portfolio aggregator ───────────────────────────────────────────────


@dataclass
class AggregatorConfig:
    """Configuration for the PortfolioAggregator."""
    equity: float                          # current account equity
    capital_per_sleeve: dict[str, float]   # sleeve_name → $ allocated
    max_position_pct: float = MAX_POSITION_PCT
    sector_cap_pct: float = SECTOR_CAP_PCT
    max_orders: int = 5                    # hard cap on number of new orders per run


class PortfolioAggregator:
    """Merges sleeve candidates into a final order list under a risk budget.

    Rules enforced (in order):
    1. Per-sleeve capital cap (sleeve can only deploy its capital_weight)
    2. Per-position cap (max_position_pct of equity)
    3. Sector cap (no more than sector_cap_pct of equity in any GICS sector)
    4. Cross-sleeve dedup (same ticker, take highest score)
    5. Hard cap on number of orders per run
    """

    def __init__(self, config: AggregatorConfig):
        self.config = config

    def aggregate(self, candidates: list[SleeveCandidate]) -> list[AggregatedOrder]:
        """Return final aggregated orders, sorted by score (highest first)."""
        trace_id = new_trace("aggregator")
        log_event(log, 20, "aggregate_start",
                  n_candidates=len(candidates), equity=self.config.equity,
                  sleeve_alloc=self.config.capital_per_sleeve)

        # 1) Cross-sleeve dedup: keep highest-score version per ticker
        by_ticker: dict[str, SleeveCandidate] = {}
        for c in candidates:
            if c.ticker not in by_ticker or c.score > by_ticker[c.ticker].score:
                by_ticker[c.ticker] = c
        deduped = list(by_ticker.values())
        log_event(log, 20, "dedup", before=len(candidates), after=len(deduped))

        # 2) Filter to positive-score only (BUY-only book)
        longs = [c for c in deduped if c.score > 0]
        longs.sort(key=lambda c: c.score, reverse=True)

        # 3) Track sleeve $ deployed and sector $ deployed
        sleeve_deployed: dict[str, float] = {s: 0.0 for s in self.config.capital_per_sleeve}
        sector_deployed: dict[str, float] = {}
        orders: list[AggregatedOrder] = []

        for c in longs:
            if len(orders) >= self.config.max_orders:
                break
            sleeve_capital = self.config.capital_per_sleeve.get(c.sleeve, 0.0)
            sleeve_remaining = sleeve_capital - sleeve_deployed[c.sleeve]
            if sleeve_remaining <= 0:
                continue
            # Sector check
            sector = c.sector or "Unknown"
            sector_remaining = self.config.equity * self.config.sector_cap_pct - sector_deployed.get(sector, 0.0)
            if sector_remaining <= 0:
                continue
            # Compute target weight
            max_dollar = min(
                self.config.equity * self.config.max_position_pct,
                sleeve_remaining,
                sector_remaining,
            )
            # Scale by score (a 0.5 score gets half the max)
            target_dollar = max_dollar * min(1.0, c.score)
            target_weight = target_dollar / self.config.equity if self.config.equity > 0 else 0.0
            if target_dollar < 100:  # de minimis
                continue
            order = AggregatedOrder(
                ticker=c.ticker,
                sleeve=c.sleeve,
                score=c.score,
                target_weight=round(target_weight, 4),
                target_dollar=round(target_dollar, 2),
                sector=c.sector,
                reason=(
                    f"sleeve={c.sleeve} score={c.score:+.2f} "
                    f"sleeve_cap=${sleeve_remaining:,.0f} sector_cap=${sector_remaining:,.0f}"
                ),
            )
            orders.append(order)
            sleeve_deployed[c.sleeve] += target_dollar
            sector_deployed[sector] = sector_deployed.get(sector, 0.0) + target_dollar

        log_event(
            log, 20, "aggregate_end",
            n_orders=len(orders), sleeve_deployed=sleeve_deployed,
            sector_deployed=sector_deployed, total_dollar=sum(o.target_dollar for o in orders),
        )
        return orders


# ── Sleeve → Order Adapter ────────────────────────────────────────────
#
# Converts AggregatedOrder (sleeve output) into the signal dict shape
# that `execution.orders.place_order()` expects. This lets the sleeve
# engine place real orders without bypassing the existing risk gates,
# position-sizing, and dedup logic.
#
# Usage:
#   from sleeves import build_sleeve_signal, get_sleeve_candidates_for_signal
#   orders = aggregate(candidates)
#   for o in orders:
#       signal = build_sleeve_signal(o, run_id="sleeve_daily_20260614")
#       place_order(signal)
#
# The signal has all the same fields the engine's process_candidate()
# produces (ticker, side, decision, latest_close, atr, scores, etc.)
# so place_order() can't tell it came from a sleeve vs the engine.


# Cache technical scores per ticker per run to avoid duplicate yfinance calls
_TECH_CACHE: dict[str, dict] = {}


def get_technical_for_signal(ticker: str) -> dict | None:
    """Get {latest_close, atr, ...} for a ticker, with a per-process cache.

    Returns None if technical data is unavailable (low liquidity, etc.)
    """
    if ticker in _TECH_CACHE:
        return _TECH_CACHE[ticker]
    try:
        from signals.technical import calc_technical_score
        result = calc_technical_score(ticker)
        if result.get("error"):
            log.debug(f"tech fetch failed for {ticker}: {result.get('error')}")
            return None
        _TECH_CACHE[ticker] = result
        return result
    except Exception as exc:
        log.warning(f"get_technical_for_signal({ticker}) failed: {exc}")
        return None


def clear_technical_cache() -> None:
    """Drop the in-process technical cache. Useful between runs."""
    _TECH_CACHE.clear()


def build_sleeve_signal(order: AggregatedOrder, run_id: str) -> dict | None:
    """Convert an AggregatedOrder into a signal dict ready for place_order().

    Returns None if the order lacks price/ATR data (cannot size position).
    The returned dict is shaped exactly like the engine's signals so
    place_order() can process it uniformly.

    The signal is NOT yet persisted to MongoDB — the caller must do that
    (via `persist_sleeve_signal`) before calling `place_order()`, because
    place_order() updates the signal doc with order status.
    """
    ticker = order.ticker
    tech = get_technical_for_signal(ticker)
    if not tech:
        log.warning(f"[sleeve] {ticker} skipped — no technical data (price/ATR)")
        return None
    latest_close = tech.get("latest_close")
    atr = tech.get("atr")
    if not latest_close or not atr:
        log.warning(f"[sleeve] {ticker} skipped — missing price/ATR (price={latest_close}, atr={atr})")
        return None

    final_score = order.score  # already in [0, 1]

    if final_score >= 0.50:
        decision = "STRONG_BUY"
    elif final_score >= 0.30:
        decision = "BUY"
    else:
        decision = "HOLD"

    return {
        "ticker": ticker,
        "run_id": run_id,
        "sector": order.sector,
        "decision": decision,
        "side": "buy",
        "order_type": "limit" if final_score < 0.70 else "market",
        "final_score": round(final_score, 4),
        "scores": {
            "sleeve": order.score,
        },
        "regime": tech.get("regime"),
        "latest_close": latest_close,
        "atr": atr,
        "avg_volume": tech.get("avg_volume"),
        "news_detail": {"source": "sleeve_engine", "sleeve": order.sleeve},
        "status": "ready",
        "ejecucion_path": "sleeve",  # distinguish from "direct" engine orders
        "sleeve": order.sleeve,        # preserve sleeve name in signal doc
        "sleeve_reason": order.reason,
        "target_dollar": order.target_dollar,
        "createdAt": datetime.now(timezone.utc),
    }


def persist_sleeve_signal(signal: dict) -> dict:
    """Insert the sleeve signal into MongoDB and return the doc with _id.

    Mimics what the engine does in process_candidate() — place_order()
    requires `signal["_id"]` to be set so it can update the doc with order
    status. Without persistence, the order placement path crashes.
    """
    col = get_collection("signals")
    result = col.insert_one(signal)
    signal["_id"] = result.inserted_id
    signal["id"] = str(result.inserted_id)
    log_event(
        log, 20, "sleeve_signal_persisted",
        ticker=signal["ticker"], sleeve=signal.get("sleeve"),
        signal_id=str(result.inserted_id),
    )
    return signal


# ── Per-sleeve P&L attribution ────────────────────────────────────────


def attribute_pnl_by_sleeve() -> dict[str, dict[str, float]]:
    """Compute realized + unrealized P&L per sleeve, from current positions.

    Sleeve attribution: each held position is tagged with the sleeve that
    originated it. The attribution table is keyed on (sleeve, ticker). For
    existing positions without a sleeve tag, we infer the sleeve from the
    most recent run's candidates document.

    Returns a dict {sleeve: {realized_pnl, unrealized_pnl, n_positions, market_value}}.
    """
    try:
        from risk.hedge import fetch_current_positions
        from execution.risk import get_trading_client
        client = get_trading_client()
        positions = client.get_all_positions()
    except Exception as exc:
        log.warning(f"attribute_pnl_by_sleeve: position fetch failed: {exc}")
        return {}

    # Try to load sleeve tags from the most recent candidates run
    tags: dict[str, str] = {}
    try:
        col = get_collection(SLEEVE_CANDIDATES_COLLECTION)
        # Find the most recent run with sleeve tags
        recent = list(col.find().sort("ts", -1).limit(1))
        if recent:
            for c in recent[0].get("candidates", []):
                if c.get("ticker") and c.get("sleeve"):
                    tags[c["ticker"]] = c["sleeve"]
    except Exception as exc:
        log.debug(f"sleeve tag fetch failed: {exc}")

    # Bucket P&L by sleeve
    by_sleeve: dict[str, dict[str, float]] = {}
    for p in positions:
        sleeve = tags.get(p.symbol, "Untagged")
        bucket = by_sleeve.setdefault(sleeve, {
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "n_positions": 0,
            "market_value": 0.0,
        })
        try:
            bucket["unrealized_pnl"] += float(p.unrealized_pl)
            bucket["market_value"] += float(p.market_value)
            bucket["n_positions"] += 1
        except Exception as e:
            log.debug(f"sleeve attribution skip position: {e}")

    # Realized P&L from closed orders (FIFO) — pull last 60d
    try:
        from alpaca.trading.requests import GetOrdersRequest
        from datetime import timedelta
        req = GetOrdersRequest(
            status="closed",
            side="sell",
            after=(datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%d"),
        )
        for o in client.get_orders(req):
            sleeve = tags.get(o.symbol, "Untagged")
            if sleeve in by_sleeve:
                # No realized_pnl field on order, but we can use the FIFO
                # basis lookup from risk/hedge. For now, leave at 0 — the
                # attribution is more useful for live positions.
                pass
    except Exception as e:
        log.debug(f"sleeve closed-order fetch skipped: {e}")

    # Persist
    try:
        get_collection(SLEEVE_ATTRIBUTION_COLLECTION).insert_one({
            "ts": datetime.now(timezone.utc),
            "by_sleeve": {k: dict(v) for k, v in by_sleeve.items()},
        })
    except Exception as exc:
        log.warning(f"attribute_pnl_by_sleeve: persist failed: {exc}")

    return by_sleeve


# ── Helper ─────────────────────────────────────────────────────────────


def _get_sector(ticker: str) -> str | None:
    """Look up a sector for `ticker` via yfinance."""
    try:
        info = yf.Ticker(ticker).info or {}
        return info.get("sector")
    except Exception:
        return None


# ── Format status ──────────────────────────────────────────────────────


def format_sleeve_status() -> str:
    """Render the current sleeve state as a Telegram message."""
    attr = attribute_pnl_by_sleeve()
    if not attr:
        return "📭 <b>No positions to attribute</b>"
    lines = ["🎯 <b>FundManager — Sleeve Attribution</b>\n"]
    total_mv = sum(b["market_value"] for b in attr.values())
    total_unrealized = sum(b["unrealized_pnl"] for b in attr.values())
    for sleeve in sorted(attr.keys()):
        b = attr[sleeve]
        weight = (b["market_value"] / total_mv * 100) if total_mv > 0 else 0
        pnl_sign = "+" if b["unrealized_pnl"] >= 0 else ""
        lines.append(
            f"<b>{sleeve}</b> — {b['n_positions']} pos, ${b['market_value']:,.0f} ({weight:.0f}% of book)\n"
            f"   Unrealized: <code>{pnl_sign}${b['unrealized_pnl']:,.2f}</code>"
        )
    lines.append("")
    sign = "+" if total_unrealized >= 0 else ""
    lines.append(
        f"<b>Total:</b> ${total_mv:,.0f} deployed, "
        f"<code>{sign}${total_unrealized:,.2f}</code> unrealized"
    )
    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="FundManager sleeve framework")
    parser.add_argument("--sleeves", action="store_true", help="List default sleeves")
    parser.add_argument("--attribution", action="store_true", help="Show P&L by sleeve")
    parser.add_argument("--status", action="store_true", help="Telegram-style status block")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    if args.sleeves:
        sleeves = default_sleeves()
        if args.json:
            print(json.dumps([{
                "name": s.name,
                "capital_weight": s.capital_weight,
                "holding_period_days": s.holding_period_days,
                "description": s.description,
            } for s in sleeves], indent=2))
        else:
            for s in sleeves:
                print(f"{s.name:10} {s.capital_weight:.0%}  hold={s.holding_period_days}d  {s.description}")
    elif args.attribution or args.status:
        attr = attribute_pnl_by_sleeve()
        if args.json:
            print(json.dumps({k: dict(v) for k, v in attr.items()}, indent=2))
        else:
            print(format_sleeve_status())
    else:
        parser.print_help()
        sys.exit(1)
