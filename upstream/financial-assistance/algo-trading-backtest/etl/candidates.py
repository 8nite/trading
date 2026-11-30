"""
ETL: Stock Analyst SQLite → MongoDB candidates collection

Reads top-scored stocks from Stock Analyst's SQLite DB and upserts
them into MongoDB for the signal engine to consume.

Run: python -m etl.candidates
"""

import sqlite3
import json
import os
import time
from datetime import datetime, timezone
from dotenv import load_dotenv
from db.mongo import get_collection
from db.log_setup import get_logger

load_dotenv()

log = get_logger(__name__)

SQLITE_PATH = os.getenv("SQLITE_PATH")
TOP_N = int(os.getenv("TOP_CANDIDATES", "50"))

# Dead tickers that never produce bars (no Alpaca history / illiquid)
# Also includes tickers with 0 weekly bars on Alpaca (new/unsupported)
DEAD_TICKER_BLOCKLIST = frozenset({
    "RSMDF", "MNESP", "EACO", "PFHO", "SCIA",
    "AATC", "CRAWA", "INBP", "ARTNB",
    "VIASP",  # Preferred share — no Alpaca weekly bars
    "IEHC",   # Illiquid — 0 weekly bars on Alpaca
    "NEMCL",  # No Alpaca bars (backtest sweep bottleneck — 500 warnings/day)
})


def load_top_candidates(sqlite_path: str, top_n: int) -> list[dict]:
    """Pull top N stocks by score from Stock Analyst SQLite."""
    conn = sqlite3.connect(sqlite_path)
    rows = conn.execute(
        """
        SELECT data FROM documents
        WHERE type = 'analysis'
          AND json_extract(data, '$.score') IS NOT NULL
        ORDER BY json_extract(data, '$.score') DESC
        LIMIT ?
        """,
        (top_n,),
    ).fetchall()
    conn.close()
    return [json.loads(r[0]) for r in rows]


def load_fundamentals(sqlite_path: str, tickers: list[str]) -> dict[str, dict]:
    """Load fundamentals for given tickers."""
    conn = sqlite3.connect(sqlite_path)
    placeholders = ",".join("?" * len(tickers))
    rows = conn.execute(
        f"""
        SELECT json_extract(data, '$.symbol'), data FROM documents
        WHERE type = 'fundamentals'
          AND json_extract(data, '$.symbol') IN ({placeholders})
        """,
        tickers,
    ).fetchall()
    conn.close()
    return {r[0]: json.loads(r[1]) for r in rows}


def normalize_fundamental_score(score: float, min_score: float = -5, max_score: float = 50) -> float:
    """Normalize Stock Analyst score to -1.0 to +1.0 range."""
    clamped = max(min_score, min(max_score, score))
    return round((clamped - min_score) / (max_score - min_score) * 2 - 1, 4)


def run():
    t0 = time.monotonic()
    log.info(f"ETL starting — loading top {TOP_N} candidates from Stock Analyst (sqlite={SQLITE_PATH})")

    if not SQLITE_PATH or not os.path.exists(SQLITE_PATH):
        log.error(f"SQLite path not found: {SQLITE_PATH!r}. Set SQLITE_PATH in .env")
        return

    candidates = load_top_candidates(SQLITE_PATH, TOP_N)

    if not candidates:
        log.warning("No candidates found in SQLite. Has Stock Analyst run yet?")
        return

    log.info(f"Loaded {len(candidates)} candidates from SQLite")

    tickers = [c["symbol"] for c in candidates]
    fundamentals = load_fundamentals(SQLITE_PATH, tickers)
    log.info(f"Loaded fundamentals for {len(fundamentals)}/{len(tickers)} tickers")

    col = get_collection("candidates")
    upserted = 0
    skipped_sudden_death = 0
    skipped_dead = 0
    scores = []

    skipped_preferred = 0

    for c in candidates:
        ticker = c["symbol"]
        if ticker in DEAD_TICKER_BLOCKLIST:
            log.debug(f"  {ticker} skipped — dead ticker blocklist")
            skipped_dead += 1
            continue
        # Skip preferred shares (hyphenated tickers like HIG-PG, REXR-PC)
        # Alpaca doesn't support these and they cause bar fetch errors
        if "-" in ticker:
            log.debug(f"  {ticker} skipped — preferred share (hyphenated ticker)")
            skipped_preferred += 1
            continue
        raw_score = c.get("score", 0)
        notes = json.loads(c.get("notes", "{}")) if isinstance(c.get("notes"), str) else {}
        fund_data = fundamentals.get(ticker, {})

        returns = notes.get("returns", {})

        fundamental_score_normalized = normalize_fundamental_score(raw_score)

        doc = {
            "ticker": ticker,
            "sector": c.get("sector", "Unknown"),
            "raw_score": raw_score,
            "fundamental_score": fundamental_score_normalized,
            "sudden_death": notes.get("suddenDeath", False),
            "returns": {
                "month1": returns.get("month1", 0),
                "month3": returns.get("threeMonth", 0),
                "month6": returns.get("sixMonth", 0),
                "year1": returns.get("year", 0),
            },
            "fundamentals": {
                "pe": fund_data.get("pe"),
                "peg": fund_data.get("peg"),
                "beta": fund_data.get("beta"),
                "marketCap": fund_data.get("marketCap"),
                "profitMargin": fund_data.get("profitMargin"),
                "operatingMargin": fund_data.get("operatingMargin"),
                "returnOnEquity": fund_data.get("returnOnEquity"),
                "quarterlyEarningsGrowthYOY": fund_data.get("quarterlyEarningsGrowthYOY"),
                "evToEBITDA": fund_data.get("evToEBITDA"),
                "priceToBookRatio": fund_data.get("priceToBookRatio"),
            },
            "updatedAt": datetime.now(timezone.utc),
        }

        if doc["sudden_death"]:
            log.debug(f"  {ticker} skipped — sudden_death flag (raw_score={raw_score:.2f})")
            skipped_sudden_death += 1
            continue

        col.update_one({"ticker": ticker}, {"$set": doc}, upsert=True)
        upserted += 1
        scores.append(raw_score)

    elapsed = time.monotonic() - t0
    score_range = f"{min(scores):.2f}–{max(scores):.2f}" if scores else "n/a"

    log.info(
        f"ETL done in {elapsed:.1f}s — "
        f"upserted={upserted}, skipped_sudden_death={skipped_sudden_death}, skipped_dead_tickers={skipped_dead}, "
        f"skipped_preferred={skipped_preferred}, score_range={score_range}"
    )


if __name__ == "__main__":
    from db.log_setup import setup_logging
    setup_logging()
    run()
