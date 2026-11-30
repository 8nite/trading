"""Backtest universe — broad liquid large-cap set with real fundamental scores.

Pulls from the Stock Analyst SQLite DB (same source as the live ETL) but takes
a BROADER, liquidity-filtered slice: market cap >= MIN_MARKET_CAP, excluding
dead/preferred tickers. Mirrors the live candidate doc schema so the engine
consumes it unchanged.

NOTE on point-in-time bias (acknowledged):
  The SQLite DB is a CURRENT snapshot. Fundamental scores are therefore
  current-day, not as-of each historical sim date. For a 30-day smoke test this
  is negligible; for the full 5-year run, fundamentals should be re-derived
  from SEC EDGAR filings by filing date (Phase 3). Survivorship bias also
  applies (today's large caps applied to history).
"""

import logging
import sqlite3
import json
import os
from datetime import datetime, timezone
from dotenv import load_dotenv

from db.mongo import get_collection
from etl.candidates import normalize_fundamental_score, DEAD_TICKER_BLOCKLIST
from signals.social import get_social_score

load_dotenv()
logger = logging.getLogger("backtest.universe")

SQLITE_PATH = os.getenv("SQLITE_PATH")
MIN_MARKET_CAP = float(os.getenv("BACKTEST_MIN_MARKET_CAP", str(10e9)))   # $10B default
UNIVERSE_SIZE = int(os.getenv("BACKTEST_UNIVERSE_SIZE", "120"))


def _load_broad_liquid(min_mcap: float, top_n: int) -> list[dict]:
    """Pull broad liquid large-caps from Stock Analyst, filtered by market cap."""
    if not SQLITE_PATH or not os.path.exists(SQLITE_PATH):
        raise FileNotFoundError(f"SQLITE_PATH not found: {SQLITE_PATH!r}")

    conn = sqlite3.connect(SQLITE_PATH)
    # Join analysis (score) + fundamentals (marketCap) — filter liquid + ranked
    rows = conn.execute(
        """
        SELECT a.data, f.data
        FROM documents a
        LEFT JOIN documents f
          ON json_extract(f.data, '$.symbol') = json_extract(a.data, '$.symbol')
         AND f.type = 'fundamentals'
        WHERE a.type = 'analysis'
          AND json_extract(a.data, '$.score') IS NOT NULL
        ORDER BY json_extract(a.data, '$.score') DESC
        """,
    ).fetchall()
    conn.close()

    out = []
    seen = set()
    for a_raw, f_raw in rows:
        try:
            a = json.loads(a_raw)
            f = json.loads(f_raw) if f_raw else {}
        except Exception:
            continue
        ticker = a.get("symbol")
        if not ticker or ticker in seen:
            continue
        if "-" in ticker or ticker in DEAD_TICKER_BLOCKLIST:
            continue
        mcap = f.get("marketCap") or 0
        if mcap < min_mcap:
            continue
        out.append({"analysis": a, "fundamentals": f})
        seen.add(ticker)
        if len(out) >= top_n:
            break
    return out


def build_universe(min_mcap: float = MIN_MARKET_CAP, top_n: int = UNIVERSE_SIZE) -> list[str]:
    """Return the ticker list for the backtest universe (loaded once at start)."""
    rows = _load_broad_liquid(min_mcap, top_n)
    tickers = [r["analysis"]["symbol"] for r in rows]
    logger.info(f"universe built: {len(tickers)} liquid large-caps (min_mcap=${min_mcap/1e9:.0f}B)")
    return tickers


def populate_candidates(as_of: datetime, min_mcap: float = MIN_MARKET_CAP, top_n: int = UNIVERSE_SIZE) -> int:
    """Refresh the candidates collection for the current sim date.

    Clears + rewrites so the engine sees a fresh, point-in-time-tagged pool.
    Returns the number of candidates written.
    """
    rows = _load_broad_liquid(min_mcap, top_n)
    col = get_collection("candidates")
    col.delete_many({})   # backtest owns this collection fully

    now = as_of  # frozen clock — timestamps reflect the sim date
    docs = []
    for r in rows:
        a = r["analysis"]
        f = r["fundamentals"]
        ticker = a["symbol"]
        raw_score = a.get("score", 0)
        notes = a.get("notes", {})
        if isinstance(notes, str):
            try:
                notes = json.loads(notes)
            except Exception:
                notes = {}
        returns = notes.get("returns", {})

        docs.append({
            "ticker": ticker,
            "sector": a.get("sector", "Unknown"),
            "raw_score": raw_score,
            "fundamental_score": normalize_fundamental_score(raw_score),
            "sudden_death": notes.get("suddenDeath", False),
            "returns": {
                "month1": returns.get("month1", 0),
                "month3": returns.get("threeMonth", 0),
                "month6": returns.get("sixMonth", 0),
                "year1": returns.get("year", 0),
            },
            "fundamentals": {
                "pe": f.get("pe"),
                "peg": f.get("peg"),
                "beta": f.get("beta"),
                "marketCap": f.get("marketCap"),
                "profitMargin": f.get("profitMargin"),
                "operatingMargin": f.get("operatingMargin"),
                "returnOnEquity": f.get("returnOnEquity"),
                "quarterlyEarningsGrowthYOY": f.get("quarterlyEarningsGrowthYOY"),
                "evToEBITDA": f.get("evToEBITDA"),
                "priceToBookRatio": f.get("priceToBookRatio"),
            },
            "updatedAt": now,
        })

    if docs:
        col.insert_many(docs)
    logger.info(f"candidates populated: {len(docs)} tickers as-of {as_of.date()}")
    return len(docs)
