"""Social trading signals — insider sentiment (SEC Form 4) + short interest.

Computed once per ticker at backtest start, cached in MongoDB `bt_social`.
Baked into the candidate's fundamental_score so the engine needs no changes.

Weights: insider 60%, short_interest 40% in the social_score.
Social_score contributes ~8% of the adjusted fundamental (effective ~5% of final).
"""

import logging
import os
import time
from datetime import datetime, timezone
from typing import Optional

import yfinance as yf
from dotenv import load_dotenv

from db.mongo import get_collection
from db.log_setup import get_logger

load_dotenv()
log = get_logger(__name__)


def _get_insider_score(ticker: str) -> float:
    """Fetch insider sentiment from SEC Form 4 data via catalyst module.

    Returns -1..+1: +1 = strong insider buying, -1 = heavy selling, 0 = neutral/no data.
    """
    try:
        from signals.catalysts import get_recent_insider_trades
        summary = get_recent_insider_trades(ticker, fetch_details=False)
        if not summary or summary.error:
            return 0.0
        total_val = summary.total_buy_value + summary.total_sell_value
        if total_val <= 0:
            return 0.0
        # Ratio of net buy value to total, clamped to -1..+1
        score = summary.net_value / total_val
        return max(-1.0, min(1.0, score * 3.0))  # amplify: moderate buying should register
    except Exception as e:
        log.debug(f"insider score failed for {ticker}: {e}")
        return 0.0


def _get_short_interest_score(ticker: str) -> float:
    """Short interest signal from yfinance.

    Returns -1..+1:
      +1 = high short interest (>15% float) → contrarian bullish (squeeze potential)
      -1 = very high short interest (>30%) → bearish consensus dominates
      0 = normal / no data
    """
    try:
        tk = yf.Ticker(ticker)
        info = tk.info or {}
        short_pct = info.get("shortPercentOfFloat")
        if short_pct is None:
            return 0.0
        short_pct = float(short_pct)
        if short_pct >= 0.30:
            return -1.0
        if short_pct >= 0.15:
            return 1.0
        if short_pct >= 0.05:
            return 0.5
        return 0.0
    except Exception as e:
        log.debug(f"short interest score failed for {ticker}: {e}")
        return 0.0


def get_social_score(ticker: str, cached_only: bool = True) -> float:
    """Combined social score: 60% insider + 40% short interest.

    If cached_only=True (default during backtest loop), reads from MongoDB
    `bt_social` only — no API calls. Pre-populate with precompute_all().
    """
    col = get_collection("bt_social")
    doc = col.find_one({"ticker": ticker})
    if doc is not None:
        return doc.get("score", 0.0)
    if cached_only:
        return 0.0
    insider = _get_insider_score(ticker)
    short_si = _get_short_interest_score(ticker)
    score = round(insider * 0.6 + short_si * 0.4, 4)
    col.update_one(
        {"ticker": ticker},
        {"$set": {"ticker": ticker, "score": score, "insider": insider, "short_interest": short_si,
                  "updatedAt": datetime.now(timezone.utc)}},
        upsert=True,
    )
    return score


def precompute_all(tickers: list[str]) -> int:
    """Fetch insider + short interest for all universe tickers once.

    Caches in `bt_social`. Call at harness start; run loop uses cached_only.
    Returns count of tickers scored.
    """
    col = get_collection("bt_social")
    n = 0
    for i, ticker in enumerate(tickers):
        if col.find_one({"ticker": ticker}):
            n += 1
            continue
        insider = 0.0
        try:
            insider = _get_insider_score(ticker)
            time.sleep(0.15)  # SEC rate limit
        except Exception:
            pass   # insider fetch is best-effort
        short_si = 0.0
        try:
            short_si = _get_short_interest_score(ticker)
        except Exception:
            pass   # short interest fetch is best-effort
        score = round(insider * 0.6 + short_si * 0.4, 4)
        col.update_one(
            {"ticker": ticker},
            {"$set": {"ticker": ticker, "score": score, "insider": insider,
                      "short_interest": short_si, "updatedAt": datetime.now(timezone.utc)}},
            upsert=True,
        )
        n += 1
        if (i + 1) % 10 == 0:
            log.info(f"social: precomputed {i + 1}/{len(tickers)} tickers")
    log.info(f"social: precomputed {n} tickers (insider + short interest)")
    return n
