"""Daily bar store — pre-fetches the full backtest window for the universe.

The broker needs DAILY bars (open/high/low/close) to simulate fills, bracket
exits, and mark-to-close. The engine uses WEEKLY bars for signals — different
cadence, fetched separately by signals.technical (frozen-clock-correct).

This store bulk-fetches daily bars for a ticker list over [start, end] ONCE
(real fetch, not frozen), then serves O(1) lookups by (ticker, date). Cached
to the local backtest Mongo so re-runs are instant.

Size: ~150 tickers x ~1260 days x OHLCV ~= a few MB — comfortably in memory.
"""

import logging
from datetime import datetime, date, timedelta, timezone
from typing import Optional

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from dotenv import load_dotenv
import os

from db.mongo import get_collection

load_dotenv()
logger = logging.getLogger("backtest.barstore")

_client: StockHistoricalDataClient | None = None


def _hist_client() -> StockHistoricalDataClient:
    global _client
    if _client is None:
        _client = StockHistoricalDataClient(
            api_key=os.getenv("ALPACA_API_KEY"),
            secret_key=os.getenv("ALPACA_SECRET_KEY"),
        )
    return _client


class DailyBarStore:
    """In-memory daily-bar lookup backed by optional Mongo cache."""

    def __init__(self):
        # {ticker: {YYYY-MM-DD: {"open","high","low","close","volume"}}}
        self._bars: dict[str, dict[str, dict]] = {}
        self._loaded_tickers: set[str] = set()
        # Weekly bar derivation cache (pandas resample is slow — compute once)
        self._weekly_cache: dict[str, list[dict]] = {}

    def seed(self, ticker: str, rows, *, replace: bool = True) -> int:
        """Seed deterministic daily bars into this run's private store.

        ``rows`` may contain ``date`` plus OHLCV mappings or be a mapping of
        ``YYYY-MM-DD`` to OHLCV mappings.  This is intentionally in-memory:
        callers can seed SPY and ``^GSPC`` for a scratch replay without
        mutating the shared Mongo bar cache.
        """
        if isinstance(rows, dict):
            iterable = [
                {"date": key, **(value if isinstance(value, dict) else {})}
                for key, value in rows.items()
            ]
        else:
            iterable = list(rows or [])
        target = {} if replace else dict(self._bars.get(ticker, {}))
        for row in iterable:
            if not isinstance(row, dict) or row.get("date") is None:
                raise ValueError(f"{ticker} seed row requires a date")
            key = self._key(row["date"])
            target[key] = {
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0) or 0),
            }
        if not target:
            raise ValueError(f"{ticker} seed contains no rows")
        self._bars[ticker] = target
        self._loaded_tickers.add(ticker)
        self._weekly_cache.pop(ticker, None)
        return len(target)

    # ------------------------------------------------------------------
    # Bulk load
    # ------------------------------------------------------------------

    def load(self, tickers: list[str], start: datetime, end: datetime, batch: int = 50) -> int:
        """Fetch daily bars for `tickers` over [start, end]. Returns count loaded.

        Uses Mongo cache (bt_daily_bars) when available; falls back to Alpaca.
        """
        # Cap end to avoid Alpaca's "recent SIP data" restriction (free/paper tier
        # cannot query the last ~15 min). Never request future or near-real-time bars.
        from datetime import timedelta
        sip_cutoff = datetime.now(timezone.utc) - timedelta(minutes=20)
        if end.tzinfo is None:
            sip_cutoff = sip_cutoff.replace(tzinfo=None)
        if end > sip_cutoff:
            end = sip_cutoff

        col = get_collection("bt_daily_bars")
        new_tickers = [t for t in tickers if t not in self._loaded_tickers]
        if not new_tickers:
            return len(self._loaded_tickers)

        # 1. Try Mongo cache first (per ticker)
        still_missing = []
        for t in new_tickers:
            cached = col.find_one({"ticker": t})
            if cached and cached.get("window", {}).get("start"):
                cs = cached["window"]["start"]
                ce = cached["window"].get("end", cs)
                # Normalize tz for comparison (Mongo may store naive)
                if hasattr(cs, "tzinfo"): cs = cs.replace(tzinfo=None) if cs.tzinfo else cs
                if hasattr(ce, "tzinfo"): ce = ce.replace(tzinfo=None) if ce.tzinfo else ce
                s = start.replace(tzinfo=None) if start.tzinfo else start
                e = end.replace(tzinfo=None) if end.tzinfo else end
                if cs <= s and ce >= e:
                    self._bars[t] = cached["bars"]
                    self._loaded_tickers.add(t)
                else:
                    still_missing.append(t)
            else:
                still_missing.append(t)

        if still_missing:
            logger.info(f"fetching daily bars from Alpaca for {len(still_missing)} tickers ({start.date()}→{end.date()})")

        # 2. Fetch from Alpaca in batches
        client = _hist_client()
        fetched = 0
        for i in range(0, len(still_missing), batch):
            chunk = still_missing[i:i + batch]
            try:
                req = StockBarsRequest(
                    symbol_or_symbols=chunk,
                    timeframe=TimeFrame(1, TimeFrameUnit.Day),
                    start=start,
                    end=end,
                    adjustment="all",  # split-adjusted — avoids discontinuities in weekly resample
                )
                bars = client.get_stock_bars(req)
                df = bars.df
                if df.empty:
                    logger.warning(f"no daily bars returned for batch {chunk[:3]}...")
                    continue

                for t in chunk:
                    try:
                        if isinstance(df.index, pd.MultiIndex):
                            sub = df.xs(t, level="symbol")
                        else:
                            sub = df[df.index.get_level_values("symbol") == t] if "symbol" in df.index.names else df
                        sub = sub.sort_index()
                        tdict = {}
                        for ts, row in sub.iterrows():
                            ds = self._key(ts)
                            tdict[ds] = {
                                "open": float(row["open"]),
                                "high": float(row["high"]),
                                "low": float(row["low"]),
                                "close": float(row["close"]),
                                "volume": float(row.get("volume", 0)),
                            }
                        if tdict:
                            self._bars[t] = tdict
                            self._loaded_tickers.add(t)
                            col.update_one(
                                {"ticker": t},
                                {"$set": {"ticker": t, "bars": tdict, "window": {"start": start, "end": end}, "updatedAt": datetime.now(timezone.utc)}},
                                upsert=True,
                            )
                            fetched += 1
                    except Exception as e:
                        logger.debug(f"no data for {t}: {e}")
            except Exception as e:
                logger.warning(f"batch fetch failed ({chunk[:3]}...): {e}")

        # 3. yfinance fallback for tickers Alpaca couldn't serve (paper-tier SIP
        # block / delisted). Daily bars, same schema + Mongo cache as the Alpaca
        # path. Without this, the sweep churns on tickers that have no bars.
        unloaded = [t for t in still_missing if t not in self._loaded_tickers]
        if unloaded:
            yf_n = self._fetch_yfinance(unloaded, start, end)
            if yf_n:
                logger.info(f"barstore: yfinance fallback loaded {yf_n}/{len(unloaded)} tickers")

        logger.info(f"barstore: loaded {fetched} new tickers ({len(self._loaded_tickers)} total in store)")
        return len(self._loaded_tickers)

    def _fetch_yfinance(self, tickers: list[str], start: datetime, end: datetime) -> int:
        """yfinance daily-bar fallback. Returns count loaded; caches to Mongo."""
        import yfinance as yf
        col = get_collection("bt_daily_bars")
        s = (start.replace(tzinfo=None) if getattr(start, "tzinfo", None) else start).strftime("%Y-%m-%d")
        e = (end.replace(tzinfo=None) if getattr(end, "tzinfo", None) else end).strftime("%Y-%m-%d")
        loaded = 0
        for t in tickers:
            if t in self._loaded_tickers:
                continue
            try:
                raw = yf.download(t, start=s, end=e, interval="1d",
                                  auto_adjust=True, progress=False, threads=False)
                if raw is None or raw.empty:
                    continue
                if isinstance(raw.columns, pd.MultiIndex):
                    raw.columns = raw.columns.get_level_values(0)
                raw.columns = [str(c).lower() for c in raw.columns]
                keep = [c for c in ("open", "high", "low", "close", "volume") if c in raw.columns]
                if not keep:
                    continue
                sub = raw[keep].sort_index().dropna(subset=["close"])
                tdict = {}
                for ts, row in sub.iterrows():
                    tdict[self._key(ts)] = {
                        "open": float(row["open"]), "high": float(row["high"]),
                        "low": float(row["low"]), "close": float(row["close"]),
                        "volume": float(row.get("volume", 0) or 0),
                    }
                if not tdict:
                    continue
                self._bars[t] = tdict
                self._loaded_tickers.add(t)
                col.update_one(
                    {"ticker": t},
                    {"$set": {"ticker": t, "bars": tdict,
                              "window": {"start": start, "end": end},
                              "updatedAt": datetime.now(timezone.utc),
                              "source": "yfinance"}},
                    upsert=True,
                )
                loaded += 1
            except Exception as ex:
                logger.debug(f"yfinance fallback failed for {t}: {ex}")
        return loaded

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    @staticmethod
    def _key(ts) -> str:
        """Normalize an Alpaca timestamp (tz-aware) to a YYYY-MM-DD string."""
        if hasattr(ts, "strftime"):
            return ts.strftime("%Y-%m-%d")
        return str(ts)

    def get_bar(self, ticker: str, dt: datetime) -> Optional[dict]:
        """Return the daily bar for ticker on dt's date, or None."""
        tdict = self._bars.get(ticker)
        if not tdict:
            return None
        key = dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt)
        bar = tdict.get(key)
        if bar:
            return bar
        # Fallback: nearest prior trading day (handles holidays/half-days)
        prev_keys = [k for k in tdict if k <= key]
        if prev_keys:
            return tdict[max(prev_keys)]
        return None

    def has(self, ticker: str) -> bool:
        return ticker in self._bars

    def close_on(self, ticker: str, dt: datetime) -> Optional[float]:
        bar = self.get_bar(ticker, dt)
        return bar["close"] if bar else None

    # ------------------------------------------------------------------
    # Weekly bars derived from daily (cached, no Alpaca)
    # ------------------------------------------------------------------

    def weekly_bars(self, ticker: str) -> Optional[list[dict]]:
        """Derive weekly OHLCV bars from the cached daily bars (cached, instant)."""
        if ticker in self._weekly_cache:
            return self._weekly_cache[ticker]
        tdict = self._bars.get(ticker)
        if not tdict:
            return None
        resort = sorted(tdict.items(), key=lambda x: x[0])
        if not resort:
            return None
        import pandas as pd
        df = pd.DataFrame(
            [{"date": pd.Timestamp(d), **bar} for d, bar in resort]
        ).sort_values("date")
        df.set_index("date", inplace=True)
        w = df.resample("W-FRI").agg({
            "open": "first", "high": "max", "low": "min",
            "close": "last", "volume": "sum",
        }).dropna()
        if w.empty:
            return None
        out = [
            {"date": idx, "open": float(row["open"]), "high": float(row["high"]),
             "low": float(row["low"]), "close": float(row["close"]), "volume": float(row["volume"])}
            for idx, row in w.iterrows()
        ]
        self._weekly_cache[ticker] = out
        return out

    def has_weekly(self, ticker: str) -> bool:
        return ticker in self._bars and len(self._bars.get(ticker, {})) > 5
