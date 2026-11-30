"""yfinance daily data fetch + offline cache + graceful failure handling.

Design (architecture B3, VAL-MT4-012 / VAL-MT4-015 / VAL-MT4-020):

* Fetch once, persist a local cache (CSV per symbol). Re-runs serve from cache
  and never touch the network when ``--offline`` is set (or yfinance is
  unreachable).
* Graceful failure handling (VAL-MT4-020):
    - HTTP 429 / rate-limit -> exponential backoff retry, then actionable error.
    - Renamed / unknown symbol -> actionable error naming the symbol.
    - On ANY fetch failure: exit non-zero, leave the cache UNTOUCHED (no
      partial-cache overwrite). A fetch is all-or-nothing per symbol: the
      cache artifact is only written after a complete, validated download.
* Failure injection for tests: ``LH_SIMULATE_429=1`` and
  ``LH_SIMULATE_RENAMED=1`` env vars force the failure paths without relying
  on real yfinance misbehavior.
"""

from __future__ import annotations
import os
import sys
import time
import hashlib
import logging
from pathlib import Path
from typing import Optional

import pandas as pd

log = logging.getLogger("long_history.data")

CACHE_DIR = Path(__file__).resolve().parent / "cache"

# How many years of daily history to request.
DEFAULT_YEARS = 20

# Backoff schedule (seconds) for 429/rate-limit retries.
BACKOFF_SCHEDULE = (2, 5, 15, 40)


class FetchError(Exception):
    """Actionable fetch failure (names the symbol + reason)."""


def _cache_path(symbol: str) -> Path:
    return CACHE_DIR / f"{symbol}.csv"


def _checksum(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def cache_checksums() -> dict[str, str]:
    """Snapshot {symbol: sha256} of every cached artifact (for VAL-MT4-020)."""
    out: dict[str, str] = {}
    for p in sorted(CACHE_DIR.glob("*.csv")):
        out[p.stem] = _checksum(p)
    return out


def load_cached(symbol: str) -> Optional[pd.DataFrame]:
    p = _cache_path(symbol)
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["Date"])
    df = df.sort_values("Date").reset_index(drop=True)
    return df


def _validate_bars(df: pd.DataFrame, symbol: str) -> None:
    if df is None or df.empty:
        raise FetchError(f"{symbol}: fetched dataframe is empty")
    required = {"Open", "High", "Low", "Close", "Date"}
    missing = required - set(df.columns)
    if missing:
        raise FetchError(f"{symbol}: missing columns {sorted(missing)}")
    if df[["Open", "High", "Low", "Close"]].isna().any().any():
        raise FetchError(f"{symbol}: NaN OHLC rows present in fetched data")
    if not df["Date"].is_monotonic_increasing:
        raise FetchError(f"{symbol}: dates not monotonic increasing")


def _do_fetch(ticker: str, start: str, end: str, simulate: str) -> "pd.DataFrame":
    """Single yfinance download attempt with failure-injection hooks.

    ``simulate`` is "" | "429" | "renamed". When set, the corresponding fault
    is raised BEFORE touching the network (deterministic test path).
    """
    import yfinance as yf

    if simulate == "429":
        # Mimic yfinance's rate-limit response: empty frame + a 429 marker.
        log.warning("LH_SIMULATE_429=1 -> simulating HTTP 429 rate limit for %s", ticker)
        raise FetchError(
            f"{ticker}: HTTP 429 Too Many Requests (rate limited by data provider)"
        )
    if simulate == "renamed":
        log.warning("LH_SIMULATE_RENAMED=1 -> simulating renamed/unknown symbol %s", ticker)
        raise FetchError(
            f"{ticker}: no data returned — symbol may be delisted, renamed, or unknown "
            f"(check the yfinance ticker mapping for this instrument)"
        )

    df = yf.download(ticker, start=start, end=end, auto_adjust=False,
                     progress=False, threads=False)
    return df


def fetch_symbol(symbol: str, ticker: str, fallback: Optional[str],
                 years: int = DEFAULT_YEARS, simulate: str = "") -> pd.DataFrame:
    """Fetch daily history for one symbol with 429 backoff + fallback.

    Returns a validated DataFrame. Raises FetchError (actionable) on failure.
    Never writes a partial cache.
    """
    from datetime import datetime, timedelta
    end = datetime.utcnow().strftime("%Y-%m-%d")
    start = (datetime.utcnow() - timedelta(days=365 * years + 5)).strftime("%Y-%m-%d")

    candidates = [ticker] + ([fallback] if fallback else [])
    last_err: Optional[Exception] = None
    for cand in candidates:
        # Reset per-candidate: a prior candidate's failure must NOT mask a
        # successful fetch on the next candidate (the original bug — ^GSPC
        # failure left last_err set, so the ES=F success branch was skipped
        # by the `if last_err is not None: continue` guard below).
        last_err = None
        attempt = 0
        while True:
            try:
                raw = _do_fetch(cand, start, end, simulate)
                break
            except FetchError as e:
                msg = str(e)
                if "429" in msg and attempt < len(BACKOFF_SCHEDULE):
                    wait = BACKOFF_SCHEDULE[attempt]
                    log.warning("[%s/%s] 429 rate limit -> backoff %.1fs (attempt %d/%d)",
                                symbol, cand, wait, attempt + 1, len(BACKOFF_SCHEDULE))
                    time.sleep(wait)
                    attempt += 1
                    continue
                last_err = e
                log.error("[%s/%s] fetch failed: %s", symbol, cand, msg)
                break  # try next candidate ticker (if any)
            except Exception as e:  # network / unexpected
                last_err = e
                log.error("[%s/%s] unexpected fetch error: %s", symbol, cand, e)
                break

        if last_err is not None:
            continue

        # Normalize yfinance's MultiIndex columns (ticker, OHLC) -> flat OHLC.
        df = raw
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.reset_index()
        if "Date" not in df.columns and "Datetime" in df.columns:
            df = df.rename(columns={"Datetime": "Date"})
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        df = df.sort_values("Date").reset_index(drop=True)
        try:
            _validate_bars(df, symbol)
        except FetchError as e:
            last_err = e
            log.error("[%s/%s] validation failed: %s", symbol, cand, e)
            continue

        log.info("[%s/%s] fetched %d daily bars %s .. %s",
                 symbol, cand, len(df),
                 df["Date"].iloc[0].date(), df["Date"].iloc[-1].date())
        return df

    # All candidates exhausted.
    raise FetchError(
        f"{symbol}: all fetch attempts failed"
        + (f". Last reason: {last_err}" if last_err else "")
    )


def get_or_fetch(symbol: str, ticker: str, fallback: Optional[str],
                 years: int = DEFAULT_YEARS, offline: bool = False,
                 simulate: str = "") -> pd.DataFrame:
    """Return cached data if present; otherwise fetch + cache atomically.

    ``offline=True`` -> cache-only; raise FetchError if absent (never network).
    ``simulate`` -> failure injection (only honored when a fetch is attempted).
    """
    cached = load_cached(symbol)
    if cached is not None:
        log.info("[%s] cache HIT (%d bars, %s .. %s)",
                 symbol, len(cached),
                 cached["Date"].iloc[0].date(), cached["Date"].iloc[-1].date())
        return cached

    if offline:
        raise FetchError(
            f"{symbol}: offline mode set but no cached artifact at {_cache_path(symbol)}"
        )

    df = fetch_symbol(symbol, ticker, fallback, years=years, simulate=simulate)

    # Atomic write: write to temp then rename — no partial-cache overwrite.
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _cache_path(symbol).with_suffix(".csv.tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, _cache_path(symbol))
    log.info("[%s] cache written -> %s (%d bars, sha256=%s)",
             symbol, _cache_path(symbol), len(df), _checksum(_cache_path(symbol))[:12])
    # Re-read from cache so online and offline runs share the exact same
    # data path (CSV round-trip) -> bit-identical, deterministic summaries.
    return load_cached(symbol)


def fetch_all(strategies: dict, years: int = DEFAULT_YEARS,
               offline: bool = False, simulate_map: Optional[dict] = None) -> dict:
    """Fetch/cache all symbols. Raises FetchError on first hard failure.

    On failure the cache is left untouched (no partial overwrite). Returns
    {symbol: DataFrame}.
    """
    simulate_map = simulate_map or {}
    out: dict[str, pd.DataFrame] = {}
    for sym, cfg in strategies.items():
        df = get_or_fetch(sym, cfg.yfinance_ticker, cfg.yfinance_fallback,
                          years=years, offline=offline,
                          simulate=simulate_map.get(sym, ""))
        out[sym] = df
    return out
