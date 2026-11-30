"""FRED Macro Data Connector

Fetches key macroeconomic indicators from the Federal Reserve Economic Data
(FRED) API and produces a macro regime signal for trading decisions.

Inspired by FinceptTerminal's economic data connectors (FRED, World Bank, IMF).

Key series tracked:
  - GDP (GDP) — quarterly economic output
  - Unemployment (UNRATE) — labor market health
  - CPI (CPIAUCSL) — inflation gauge
  - Federal Funds Rate (FEDFUNDS) — monetary policy stance
  - 10Y Treasury (DGS10) — long-term rate expectations
  - 2Y Treasury (DGS2) — short-term rate expectations
  - Yield curve = 10Y - 2Y (recession predictor when inverted)
  - VIXCLS — CBOE Volatility Index (backup for our VIX check)

Macro regime classification:
  - EXPANSION: GDP up, unemployment low, inflation moderate
  - STAGFLATION: GDP flat/down, inflation high
  - RECESSION: Yield curve inverted, unemployment rising
  - TIGHTENING: Fed funds rising, yield curve flattening

Usage:
    from signals.macro import MacroRegime, get_macro_signal
    regime = get_macro_signal()
    print(f"Current regime: {regime.regime}, score: {regime.score}")
"""

import os
import sys
import logging
from bisect import bisect_right
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Optional

import requests
import numpy as np
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.mongo import get_db, get_collection
from db.log_setup import get_logger

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

FRED_API_KEY = os.getenv("FRED_API_KEY", "")
FRED_BASE_URL = "https://api.stlouisfed.org/fred"

# Key FRED series we track
MONITORED_SERIES = {
    "GDP": "Gross Domestic Product (quarterly)",
    "UNRATE": "Unemployment Rate",
    "CPIAUCSL": "Consumer Price Index (all urban)",
    "FEDFUNDS": "Federal Funds Rate",
    "DGS10": "10-Year Treasury Yield",
    "DGS2": "2-Year Treasury Yield",
    "M2SL": "M2 Money Supply",
    "INDPRO": "Industrial Production Index",
}


def change_over_months(values, dates, months):
    """Date-aligned change for daily, monthly AND quarterly FRED series."""
    if not values or len(values) != len(dates):
        return None
    latest = datetime.fromisoformat(dates[-1]).date()
    month_index = latest.year * 12 + latest.month - 1 - months
    year, month0 = divmod(month_index, 12)
    target = latest.replace(year=year, month=month0 + 1,
                            day=min(latest.day, monthrange(year, month0 + 1)[1]))
    index = bisect_right(dates, target.isoformat()) - 1
    if index < 0 or values[index] == 0:
        return None
    return (values[-1] - values[index]) / abs(values[index])

# Cache TTL: how long before re-fetching (hours)
CACHE_TTL_HOURS = 24

# FRED API call limit: 120/minute, but we batch into single calls
# The /series/observations endpoint returns paginated results


@dataclass
class MacroSeries:
    """A single FRED data series with metadata."""
    series_id: str
    title: str
    values: list[float] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    latest_value: float = 0.0
    latest_date: str = ""
    trend: str = "flat"  # "up", "down", "flat"
    change_3m_pct: Optional[float] = None
    change_12m_pct: Optional[float] = None
    z_score: float = 0.0  # Deviation from 5-year mean


@dataclass
class MacroRegime:
    """Current macroeconomic regime classification."""
    regime: str = "UNKNOWN"  # EXPANSION, STAGFLATION, RECESSION, TIGHTENING, UNKNOWN
    score: float = 0.0       # -1 (bearish) to +1 (bullish)
    confidence: float = 0.0
    yield_curve: float = 0.0  # 10Y - 2Y spread
    inflation_trend: str = "stable"
    growth_trend: str = "stable"
    details: dict = field(default_factory=dict)
    fetched_at: str = ""

    # Sub-scores for different regimes
    expansion_score: float = 0.0
    recession_risk: float = 0.0
    inflation_pressure: float = 0.0


class FredConnector:
    """Fetches and caches FRED macroeconomic data."""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or FRED_API_KEY
        self._cache: dict[str, MacroSeries] = {}
        self._last_fetch: Optional[datetime] = None

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_series(
        self,
        series_id: str,
        observation_start: str = "2020-01-01",
    ) -> list[dict]:
        """Fetch observations for a single FRED series.

        Args:
            series_id: FRED series identifier (e.g., "GDP", "UNRATE")
            observation_start: Start date in YYYY-MM-DD format

        Returns:
            List of {date, value} dicts
        """
        if not self.api_key:
            log.warning("No FRED_API_KEY set — skipping macro data fetch")
            return []

        params = {
            "series_id": series_id,
            "api_key": self.api_key,
            "file_type": "json",
            "observation_start": observation_start,
            "sort_order": "asc",
        }

        try:
            resp = requests.get(
                f"{FRED_BASE_URL}/series/observations",
                params=params,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            observations = data.get("observations", [])
            result = []
            for obs in observations:
                val_str = obs.get("value", ".")
                if val_str == "." or val_str == "":  # Missing data
                    continue
                try:
                    result.append({
                        "date": obs["date"],
                        "value": float(val_str),
                    })
                except ValueError:
                    continue

            log.debug(f"FRED: {series_id} — {len(result)} observations fetched")
            return result

        except requests.exceptions.RequestException as e:
            log.error(f"FRED fetch failed for {series_id}: {e}")
            return []

    def fetch_all(self, force: bool = False) -> dict[str, MacroSeries]:
        """Fetch all monitored series, using cache if fresh.

        Returns:
            Dict of series_id -> MacroSeries
        """
        # Check cache freshness
        if not force and self._last_fetch:
            age = (datetime.now(timezone.utc) - self._last_fetch).total_seconds() / 3600
            if age < CACHE_TTL_HOURS and self._cache:
                log.debug(f"Using cached FRED data ({age:.1f}h old)")
                return self._cache

        log.info(f"Fetching FRED data for {len(MONITORED_SERIES)} series...")

        for series_id, title in MONITORED_SERIES.items():
            observations = self.fetch_series(series_id)

            if not observations:
                self._cache.pop(series_id, None)
                continue

            values = [o["value"] for o in observations]
            dates = [o["date"] for o in observations]
            latest = values[-1] if values else 0.0

            # Compute trend (3-month change)
            change_3m = change_over_months(values, dates, 3)
            change_12m = change_over_months(values, dates, 12)

            # Trend direction
            if change_3m is None:
                trend = "unknown"
            elif change_3m > 0.01:
                trend = "up"
            elif change_3m < -0.01:
                trend = "down"
            else:
                trend = "flat"

            # Z-score vs 5-year mean
            z_score = 0.0
            if len(values) >= 5:
                recent = values[-60:] if len(values) >= 60 else values  # ~5 years of monthly
                mean = np.mean(recent)
                std = np.std(recent, ddof=1)
                if std > 0:
                    z_score = (latest - mean) / std

            mseries = MacroSeries(
                series_id=series_id,
                title=title,
                values=values[-24:],  # Keep last 24 periods
                dates=dates[-24:],
                latest_value=latest,
                latest_date=dates[-1],
                trend=trend,
                change_3m_pct=round(change_3m * 100, 2) if change_3m is not None else None,
                change_12m_pct=round(change_12m * 100, 2) if change_12m is not None else None,
                z_score=round(z_score, 2),
            )
            self._cache[series_id] = mseries

        self._last_fetch = datetime.now(timezone.utc)
        log.info(f"FRED data cached: {len(self._cache)} series")

        return self._cache

    # ------------------------------------------------------------------
    # Macro regime classification
    # ------------------------------------------------------------------

    def classify_regime(self, series: Optional[dict[str, MacroSeries]] = None) -> MacroRegime:
        """Classify the current macroeconomic regime from FRED data.

        Inspired by FinceptTerminal's QuantLib economic analytics.

        Returns:
            MacroRegime with classification and score
        """
        if series is None:
            series = self.fetch_all()

        regime = MacroRegime(fetched_at=datetime.now(timezone.utc).isoformat())
        required = {"DGS10", "DGS2", "UNRATE", "CPIAUCSL", "GDP", "FEDFUNDS"}
        missing = sorted(required - series.keys())
        if missing or series.get("CPIAUCSL", MacroSeries("", "")).change_12m_pct is None:
            regime.details = {"missing_series": missing, "data_quality": "incomplete"}
            return regime

        # ---- Yield Curve (recession predictor) ----
        dgs10 = series.get("DGS10")
        dgs2 = series.get("DGS2")
        if dgs10 and dgs2:
            yield_curve = dgs10.latest_value - dgs2.latest_value
            regime.yield_curve = round(yield_curve, 3)
            if yield_curve < 0:
                regime.recession_risk += 0.6
            elif yield_curve < 0.5:
                regime.recession_risk += 0.3

        # ---- Unemployment trend ----
        unrate = series.get("UNRATE")
        if unrate:
            if unrate.trend == "up":
                regime.recession_risk += 0.2
            if unrate.latest_value < 4.0:
                regime.expansion_score += 0.2

        # ---- Inflation (CPI) ----
        cpi = series.get("CPIAUCSL")
        if cpi and cpi.change_12m_pct is not None:
            inflation_annual = cpi.change_12m_pct
            regime.inflation_pressure = round(inflation_annual, 2)
            if inflation_annual > 5.0:
                regime.inflation_trend = "high"
                regime.inflation_pressure += 0.2
            elif inflation_annual > 3.0:
                regime.inflation_trend = "elevated"
                regime.inflation_pressure += 0.1
            elif inflation_annual < 1.0:
                regime.inflation_trend = "low"
                regime.expansion_score += 0.1
            else:
                regime.inflation_trend = "stable"
                regime.expansion_score += 0.15

        # ---- Fed Funds (monetary policy) ----
        fedfunds = series.get("FEDFUNDS")
        if fedfunds:
            if fedfunds.trend == "up":
                regime.recession_risk += 0.15

        # ---- GDP growth ----
        gdp = series.get("GDP")
        if gdp:
            if gdp.trend == "up":
                regime.expansion_score += 0.2
                regime.growth_trend = "expanding"
            elif gdp.trend == "down":
                regime.recession_risk += 0.25
                regime.growth_trend = "contracting"
            else:
                regime.growth_trend = "flat"

        # ---- Industrial Production ----
        indpro = series.get("INDPRO")
        if indpro and indpro.trend == "down":
            regime.recession_risk += 0.1

        # ---- Determine regime ----
        # Normalize scores
        regime.expansion_score = min(regime.expansion_score, 1.0)
        regime.recession_risk = min(regime.recession_risk, 1.0)

        if regime.recession_risk > 0.5:
            regime.regime = "RECESSION"
            regime.score = -0.6
        elif regime.inflation_pressure > 4.0 and regime.expansion_score < 0.3:
            regime.regime = "STAGFLATION"
            regime.score = -0.3
        elif regime.yield_curve < 0.3 or (fedfunds and fedfunds.trend == "up"):
            regime.regime = "TIGHTENING"
            regime.score = 0.0
        elif regime.expansion_score > 0.3:
            regime.regime = "EXPANSION"
            regime.score = 0.5
        else:
            regime.regime = "TRANSITION"
            regime.score = 0.1

        regime.confidence = round((regime.expansion_score + (1 - regime.recession_risk)) / 2, 2)
        regime.score = round(regime.score, 2)

        # Detailed breakdown for logging
        regime.details = {
            "series_as_of": {key: value.latest_date for key, value in series.items()},
            "availability_basis": "fetch_time; revised series are not historical vintages",
            "yield_curve": regime.yield_curve,
            "inflation_12m_pct": cpi.change_12m_pct if cpi else None,
            "unemployment_rate": unrate.latest_value if unrate else None,
            "fed_funds_rate": fedfunds.latest_value if fedfunds else None,
            "gdp_trend": gdp.trend if gdp else "unknown",
            "m2_trend": series.get("M2SL", MacroSeries("M2SL", "")).trend,
            "expansion_score": regime.expansion_score,
            "recession_risk": regime.recession_risk,
        }

        log.info(
            f"Macro regime: {regime.regime} (score={regime.score:.2f}, "
            f"confidence={regime.confidence:.2f}, yield_curve={regime.yield_curve:.3f})"
        )

        # Persist to MongoDB
        self._persist_regime(regime)

        return regime

    def _persist_regime(self, regime: MacroRegime):
        """Store macro regime in MongoDB for cross-session access."""
        try:
            col = get_collection("market_regime")
            doc = {
                "regime": regime.regime,
                "score": regime.score,
                "confidence": regime.confidence,
                "yield_curve": regime.yield_curve,
                "inflation_pressure": regime.inflation_pressure,
                "recession_risk": regime.recession_risk,
                "details": regime.details,
                "updatedAt": datetime.now(timezone.utc),
            }
            col.update_one(
                {"type": "macro_regime"},
                {"$set": doc},
                upsert=True,
            )
            log.debug("Macro regime persisted to MongoDB")
        except Exception as e:
            log.warning(f"Failed to persist macro regime: {e}")


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------

_connector: Optional[FredConnector] = None


def get_fred_connector() -> FredConnector:
    """Get or create the singleton FRED connector."""
    global _connector
    if _connector is None:
        _connector = FredConnector()
    return _connector


def get_macro_signal(force: bool = False) -> MacroRegime:
    """Fetch FRED data and classify the current macro regime.

    This is the main entry point. Call from signal pass or market-learning.

    Args:
        force: If True, bypass cache and re-fetch from FRED

    Returns:
        MacroRegime with regime classification and score (-1 to +1)
    """
    connector = get_fred_connector()
    series = connector.fetch_all(force=force)
    if not series:
        log.warning("No FRED data available — returning empty regime")
        return MacroRegime(regime="UNKNOWN")
    return connector.classify_regime(series)


def get_macro_risk_adjustment() -> float:
    """Get a macro risk adjustment factor for trade sizing.

    Reduces position sizes during recession/stagflation, increases during expansion.

    Returns:
        Multiplier (0.5 = half size, 1.0 = normal, 1.25 = increased)
    """
    try:
        # Check MongoDB cache first (avoids API call)
        col = get_collection("market_regime")
        doc = col.find_one({"type": "macro_regime"}, sort=[("updatedAt", -1)])

        if doc:
            regime = doc.get("regime", "UNKNOWN")
            score = doc.get("score", 0.0)

            # Map regime to position sizing adjustment
            adjustments = {
                "EXPANSION": 1.0,      # Full size
                "TIGHTENING": 0.85,     # Slightly reduced
                "TRANSITION": 1.0,      # Normal
                "STAGFLATION": 0.6,     # Significantly reduced
                "RECESSION": 0.5,       # Half size
                "UNKNOWN": 1.0,         # Default
            }
            return adjustments.get(regime, 1.0)

        # No cached data — fetch live
        regime = get_macro_signal()
        return get_macro_risk_adjustment()

    except Exception as e:
        log.warning(f"Macro risk adjustment failed (using 1.0): {e}")
        return 1.0


# Position-cap bounds (percent of equity for a single name)
DYNAMIC_CAP_FLOOR_PCT = 2.0
PRE_EVENT_WINDOW_H = 24.0
PRE_EVENT_MULT = 0.8


def dynamic_position_cap() -> tuple:
    """Macro-aware single-name cap (% of equity). All inputs free.

    base (MAX_POSITION_PCT env) x regime multiplier (FRED DGS10/DGS2 curve,
    UNRATE, CPI — cached in Mongo) x pre-event tighten (0.8x when a
    high-impact NFP/CPI/PCE/FOMC print lands within 24h, from the cached
    macro calendar). Floored at 2%. Never raises — permissive on failure.
    """
    base = float(os.getenv("MAX_POSITION_PCT", "5.0"))
    regime_mult = get_macro_risk_adjustment()  # 0.5..1.0, permissive 1.0
    event_mult, event_name = 1.0, None
    try:
        from macro.events import get_upcoming_events
        for e in get_upcoming_events(lookahead_days=2):
            if e.impact == "high" and 0 <= e.hours_until <= PRE_EVENT_WINDOW_H:
                event_mult, event_name = PRE_EVENT_MULT, e.name
                break
    except Exception as ex:
        log.debug(f"pre-event cap check failed (permissive x1.0): {ex}")
    cap = max(base * regime_mult * event_mult, DYNAMIC_CAP_FLOOR_PCT)
    detail = (f"base={base}% regime=x{regime_mult} "
              f"event=x{event_mult}{f'({event_name})' if event_name else ''} "
              f"-> cap={cap:.1f}%")
    return round(cap, 2), detail


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    regime = get_macro_signal(force=True)
    print(f"\nMacro Regime: {regime.regime}")
    print(f"Score: {regime.score}")
    print(f"Confidence: {regime.confidence}")
    print(f"Yield Curve (10Y-2Y): {regime.yield_curve}")
    print(f"Inflation Pressure: {regime.inflation_pressure}%")
    print(f"Expansion Score: {regime.expansion_score}")
    print(f"Recession Risk: {regime.recession_risk}")
    print(f"Risk Adjustment: {get_macro_risk_adjustment()}")
    print(f"\nDetails: {regime.details}")
