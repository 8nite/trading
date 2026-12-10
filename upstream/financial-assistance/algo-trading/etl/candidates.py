"""
ETL: Stock Analyst SQLite → MongoDB candidates collection

Reads top-scored stocks from Stock Analyst's SQLite DB and upserts
them into MongoDB for the signal engine to consume.

Run: python -m etl.candidates
"""

import sqlite3
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from dotenv import load_dotenv
from db.mongo import get_collection
from db.log_setup import get_logger

# override=True: app .env is authoritative over ambient env (2026-10-13 env-precedence fix).
load_dotenv(override=True)

log = get_logger(__name__)

def _safe_int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        log.warning(f"Invalid {name} value; using default {default}")
        return default


SQLITE_PATH = os.getenv("SQLITE_PATH")
TOP_N = _safe_int_env("TOP_CANDIDATES", 50)

# Deterministic audit lane: every Nth eligible candidate (by hash) is
# flagged for deep review, capped at N per batch. No ranking change.
AUDIT_LANE_N = _safe_int_env("CANDIDATE_AUDIT_LANE_N", 5)
# Comma-separated regex pre-filter on symbol/sector (Phil pre-filter pattern)
EXCLUDE_TITLE_PATTERNS = tuple(
    p.strip() for p in os.getenv("EXCLUDE_TITLE_PATTERNS", "").split(",")
    if p.strip()
)

# Dead tickers that never produce bars (no Alpaca history / illiquid)
# Also includes tickers with 0 weekly bars on Alpaca (new/unsupported)
DEAD_TICKER_BLOCKLIST = frozenset({
    "RSMDF", "MNESP", "EACO", "PFHO", "SCIA",
    "AATC", "CRAWA", "INBP", "ARTNB",
    "VIASP",  # Preferred share — no Alpaca weekly bars
    "IEHC",   # Illiquid — 0 weekly bars on Alpaca
    "NEMCL",  # No Alpaca bars — avoids 500 warnings/day in backtest/live
})


def load_top_candidates(sqlite_path: str, top_n: int) -> list[dict]:
    """Pull top N stocks by score from Stock Analyst SQLite."""
    out: list[dict] = []
    with sqlite3.connect(sqlite_path) as conn:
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
    for r in rows:
        try:
            out.append(json.loads(r[0]))
        except (json.JSONDecodeError, TypeError) as e:
            log.warning(f"Skipping corrupt candidate doc: {e}")
    return out


def load_fundamentals(sqlite_path: str, tickers: list[str]) -> dict[str, dict]:
    """Load fundamentals for given tickers."""
    if not tickers:
        return {}
    out: dict[str, dict] = {}
    with sqlite3.connect(sqlite_path) as conn:
        placeholders = ",".join("?" * len(tickers))
        rows = conn.execute(
            f"""
            SELECT json_extract(data, '$.symbol'), data FROM documents
            WHERE type = 'fundamentals'
              AND json_extract(data, '$.symbol') IN ({placeholders})
            """,
            tickers,
        ).fetchall()
    for sym, data in rows:
        try:
            out[sym] = json.loads(data)
        except (json.JSONDecodeError, TypeError) as e:
            log.warning(f"Skipping corrupt fundamentals doc for {sym}: {e}")
    return out


def normalize_fundamental_score(score: float, min_score: float = -5, max_score: float = 50) -> float:
    """Normalize Stock Analyst score to -1.0 to +1.0 range."""
    try:
        score = float(score)
    except (TypeError, ValueError):
        return 0.0
    clamped = max(min_score, min(max_score, score))
    return round((clamped - min_score) / (max_score - min_score) * 2 - 1, 4)


def run():
    t0 = time.monotonic()
    log.info(f"ETL starting — loading top {TOP_N} candidates from Stock Analyst (sqlite={SQLITE_PATH})")

    if not SQLITE_PATH or not os.path.exists(SQLITE_PATH):
        raise RuntimeError("Candidate source unavailable; refusing to reuse an old universe")

    candidates = load_top_candidates(SQLITE_PATH, TOP_N)

    if not candidates:
        raise RuntimeError("Candidate source is empty; refresh did not complete")

    log.info(f"Loaded {len(candidates)} candidates from SQLite")

    tickers = [c.get("symbol") for c in candidates if isinstance(c, dict) and c.get("symbol")]
    fundamentals = load_fundamentals(SQLITE_PATH, tickers)
    log.info(f"Loaded fundamentals for {len(fundamentals)}/{len(tickers)} tickers")

    col = get_collection("candidates")
    upserted = 0
    skipped_sudden_death = 0
    skipped_dead = 0
    skipped_excluded = 0
    audit_flagged = 0
    scores = []

    skipped_preferred = 0
    batch_id = uuid.uuid4().hex

    audit_n = max(0, _safe_int_env("CANDIDATE_AUDIT_LANE_N", AUDIT_LANE_N))
    excl_raw = os.getenv("EXCLUDE_TITLE_PATTERNS", ",".join(EXCLUDE_TITLE_PATTERNS))
    excl_res = []
    for pat in (p.strip() for p in excl_raw.split(",") if p.strip()):
        try:
            excl_res.append(re.compile(pat, re.IGNORECASE))
        except re.error:
            log.warning(f"  ignoring invalid EXCLUDE_TITLE_PATTERNS regex: {pat}")

    for c in candidates:
        if not isinstance(c, dict):
            continue
        ticker = c.get("symbol")
        if not ticker:
            continue
        if excl_res and any(rx.search(ticker) or rx.search(str(c.get("sector", "")))
                            for rx in excl_res):
            log.debug(f"  {ticker} skipped — excluded by title pattern")
            skipped_excluded += 1
            continue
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
        try:
            notes = json.loads(c.get("notes", "{}")) if isinstance(c.get("notes"), str) else {}
        except (json.JSONDecodeError, TypeError):
            notes = {}
        if not isinstance(notes, dict):
            notes = {}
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
            "candidate_batch": batch_id,
            "eligible": True,
            "source_as_of": c.get("updatedAt") or c.get("updated_at") or c.get("date"),
        }

        if doc["sudden_death"]:
            log.debug(f"  {ticker} skipped — sudden_death flag (raw_score={raw_score:.2f})")
            skipped_sudden_death += 1
            continue

        # Deterministic audit lane: hash(ticker+batch_id) % N == 0, capped at N
        doc["audit_lane"] = False
        if audit_n > 0 and audit_flagged < audit_n:
            h = int(hashlib.sha256(f"{ticker}+{batch_id}".encode()).hexdigest(), 16)
            if h % audit_n == 0:
                doc["audit_lane"] = True
                audit_flagged += 1

        col.update_one({"ticker": ticker}, {"$set": doc}, upsert=True)
        upserted += 1
        scores.append(raw_score)

    # Retain old rows for holdings research, but never rank them as current
    # entry candidates after they have left the upstream universe.
    col.update_many({"candidate_batch": {"$ne": batch_id}},
                    {"$set": {"eligible": False}})

    elapsed = time.monotonic() - t0
    score_range = f"{min(scores):.2f}–{max(scores):.2f}" if scores else "n/a"

    log.info(
        f"ETL done in {elapsed:.1f}s — "
        f"upserted={upserted}, skipped_sudden_death={skipped_sudden_death}, skipped_dead_tickers={skipped_dead}, "
        f"skipped_preferred={skipped_preferred}, skipped_excluded={skipped_excluded}, "
        f"audit_lane={audit_flagged}, score_range={score_range}"
    )


if __name__ == "__main__":
    from db.log_setup import setup_logging
    setup_logging()
    run()
