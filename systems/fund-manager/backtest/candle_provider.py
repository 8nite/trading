"""Historical candle data provider for backtesting.

Adapted from FinceptTerminal's CandleDataFetcher pattern:
- Single entry point for all bar fetches
- Supports multiple timeframes (weekly, daily)
- Returns structured candle dicts for IndicatorEngine consumption
"""

import os
import sys
import logging
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.mongo import get_db

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

logger = logging.getLogger("backtest.candle_provider")

# ---------------------------------------------------------------------------
# Candle data structure (mirrors what IndicatorEngine expects)
# ---------------------------------------------------------------------------

CandleFields = ["open", "high", "low", "close", "volume", "date"]

def bars_to_dataframe(bars) -> pd.DataFrame:
    """Convert Alpaca bar response to a pandas DataFrame with standard columns."""
    records = []
    for bar in bars:
        records.append({
            "date": pd.Timestamp(bar.timestamp).tz_localize(None),
            "open": float(bar.open),
            "high": float(bar.high),
            "low": float(bar.low),
            "close": float(bar.close),
            "volume": int(bar.volume),
        })
    df = pd.DataFrame(records)
    if not df.empty:
        df = df.sort_values("date").reset_index(drop=True)
    return df


class CandleProvider:
    """Fetches and caches historical OHLCV bars for backtest replay.

    Uses Alpaca's StockHistoricalDataClient with configurable timeframe.
    Results are cached per-ticker in memory for the duration of a backtest run.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        timeframe: str = "week",
        lookback_days: int = 365,
        cache_mongodb: bool = False,
    ):
        """Initialize the candle provider.

        Args:
            api_key: Alpaca API key (defaults to env)
            secret_key: Alpaca secret key (defaults to env)
            timeframe: Bar timeframe ("day" or "week")
            lookback_days: How many days of historical data to fetch
            cache_mongodb: If True, cache fetched bars in MongoDB for reuse
        """
        self.api_key = api_key or os.getenv("ALPACA_API_KEY")
        self.secret_key = secret_key or os.getenv("ALPACA_SECRET_KEY")
        self.base_url = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

        if timeframe == "week":
            self.timeframe = TimeFrame(1, TimeFrameUnit.Week)
        elif timeframe == "day":
            self.timeframe = TimeFrame(1, TimeFrameUnit.Day)
        else:
            raise ValueError(f"Unsupported timeframe: {timeframe}. Use 'day' or 'week'.")

        self.timeframe_str = timeframe
        self.lookback_days = lookback_days
        self.cache_mongodb = cache_mongodb

        self._client: Optional[StockHistoricalDataClient] = None
        self._cache: dict[str, pd.DataFrame] = {}  # ticker -> DataFrame

    @property
    def client(self) -> StockHistoricalDataClient:
        if self._client is None:
            self._client = StockHistoricalDataClient(self.api_key, self.secret_key)
        return self._client

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch(self, ticker: str, lookback_days: Optional[int] = None) -> pd.DataFrame:
        """Fetch historical bars for a single ticker.

        Checks memory cache first, then MongoDB (if enabled), then Alpaca API.
        """
        lookback = lookback_days or self.lookback_days

        # Check memory cache
        if ticker in self._cache:
            return self._cache[ticker].copy()

        # Check MongoDB cache
        if self.cache_mongodb:
            cached = self._load_from_mongo(ticker)
            if cached is not None and not cached.empty:
                self._cache[ticker] = cached
                return cached.copy()

        # Fetch from Alpaca
        end = datetime.now()
        start = end - timedelta(days=lookback)

        try:
            request = StockBarsRequest(
                symbol_or_symbols=ticker,
                timeframe=self.timeframe,
                start=start,
                end=end,
                adjustment="raw",  # Use raw prices for realistic fills
            )
            bars = self.client.get_stock_bars(request)
            df = bars_to_dataframe(bars.data.get(ticker, []))

            if df.empty:
                logger.warning(f"No bars returned for {ticker} ({lookback}d lookback)")
            else:
                self._cache[ticker] = df
                if self.cache_mongodb:
                    self._save_to_mongo(ticker, df)

            return df.copy()

        except Exception as e:
            logger.error(f"Failed to fetch bars for {ticker}: {e}")
            return pd.DataFrame()

    def fetch_bulk(self, tickers: list[str], lookback_days: Optional[int] = None) -> dict[str, pd.DataFrame]:
        """Fetch bars for multiple tickers in a single API call."""
        lookback = lookback_days or self.lookback_days

        # Separate cached from uncached
        uncached = []
        result = {}
        for t in tickers:
            if t in self._cache:
                result[t] = self._cache[t].copy()
            else:
                uncached.append(t)

        if not uncached:
            return result

        end = datetime.now()
        start = end - timedelta(days=lookback)

        try:
            request = StockBarsRequest(
                symbol_or_symbols=uncached,
                timeframe=self.timeframe,
                start=start,
                end=end,
                adjustment="raw",
            )
            bars = self.client.get_stock_bars(request)

            for ticker in uncached:
                ticker_bars = bars.data.get(ticker, [])
                df = bars_to_dataframe(ticker_bars)
                result[ticker] = df
                self._cache[ticker] = df
                if self.cache_mongodb:
                    self._save_to_mongo(ticker, df)

        except Exception as e:
            logger.error(f"Bulk fetch error: {e}")
            for ticker in uncached:
                if ticker not in result:
                    result[ticker] = pd.DataFrame()

        return result

    # ------------------------------------------------------------------
    # MongoDB cache (optional persistence across runs)
    # ------------------------------------------------------------------

    def _load_from_mongo(self, ticker: str) -> Optional[pd.DataFrame]:
        try:
            db = get_db()
            doc = db.backtest_candles.find_one(
                {"ticker": ticker, "timeframe": self.timeframe_str},
                sort=[("fetched_at", -1)],
            )
            if doc and doc.get("bars"):
                df = pd.DataFrame(doc["bars"])
                if not df.empty:
                    df["date"] = pd.to_datetime(df["date"])
                    return df.sort_values("date").reset_index(drop=True)
        except Exception as e:
            logger.debug(f"MongoDB cache miss for {ticker}: {e}")
        return None

    def _save_to_mongo(self, ticker: str, df: pd.DataFrame):
        try:
            db = get_db()
            bars_records = df.to_dict(orient="records")
            # Convert Timestamps to ISO strings for MongoDB
            for r in bars_records:
                if isinstance(r.get("date"), pd.Timestamp):
                    r["date"] = r["date"].isoformat()
            db.backtest_candles.update_one(
                {"ticker": ticker, "timeframe": self.timeframe_str},
                {"$set": {
                    "ticker": ticker,
                    "timeframe": self.timeframe_str,
                    "bars": bars_records,
                    "fetched_at": datetime.utcnow(),
                }},
                upsert=True,
            )
        except Exception as e:
            logger.debug(f"MongoDB cache write failed for {ticker}: {e}")

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    def get_cache_stats(self) -> dict:
        """Return cache hit/miss stats."""
        return {
            "cached_tickers": len(self._cache),
            "timeframe": self.timeframe_str,
            "lookback_days": self.lookback_days,
        }

    def clear_cache(self):
        """Clear in-memory cache (MongoDB cache untouched)."""
        self._cache.clear()
