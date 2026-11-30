"""
Reflection Learning Loop

Closes the feedback gap in the trade decision pipeline by:
1. Computing realized return + alpha vs SPY for closed trades
2. Generating a one-paragraph reflection on what worked / didn't
3. Storing reflections in MongoDB for retrieval by the debate module
4. Injecting recent same-ticker + cross-ticker reflections into the next
   debate prompt for that ticker (the "closed-loop learning" pattern from
   TradingAgents, ported for our system)

Data flow:
  Trade closes (exit fill from Alpaca)
    -> generate_reflection(ticker) writes to MongoDB `trade_reflections` coll
    -> debate._get_reflection_context(ticker) reads last N reflections
    -> injected into LLM debate prompt as "=== REFLECTIONS (closed-loop) ==="

Schema (trade_reflections):
  {
    _id, ticker, trade_date, close_date,
    entry_price, exit_price, shares,
    realized_pnl, realized_pnl_pct,
    holding_days, exit_reason,
    benchmark_pnl_pct,    # SPY return over same window
    alpha_pct,            # realized_pnl_pct - benchmark_pnl_pct
    reflection_text,      # 1-2 sentence takeaway
    lesson_tags,          # list of tags: ["insider-selling", "earnings", ...]
    created_at,
  }
"""
import os
import logging
from datetime import datetime, timezone
from typing import Optional

from dotenv import load_dotenv

from db.log_setup import get_logger

# override=True: app .env is authoritative over ambient env (2026-10-13 env-precedence fix).
load_dotenv(override=True)
log = get_logger(__name__)

# Mongo imports are lazy so pure functions (build_reflection_text,
# format_reflections_for_prompt) are testable without pymongo installed.
_ASCENDING = None
_DESCENDING = None
_get_collection = None


def _mongo():
    global _ASCENDING, _DESCENDING, _get_collection
    if _get_collection is None:
        from pymongo import ASCENDING, DESCENDING
        from db.mongo import get_collection
        _ASCENDING = ASCENDING
        _DESCENDING = DESCENDING
        _get_collection = get_collection
    return _ASCENDING, _DESCENDING, _get_collection

REFLECTIONS_COLL = "trade_reflections"

# Cache TTL: reflections are stable once written; 6h is fine.
REFLECTION_CACHE_TTL_HOURS = 6

# How many recent reflections to inject per ticker in the debate prompt
DEFAULT_REFLECTION_WINDOW = 3


def _coll():
    _, _, get_collection = _mongo()
    return get_collection(REFLECTIONS_COLL)


def ensure_indexes() -> None:
    """Create indexes on first use. Idempotent."""
    ASC, DESC, _ = _mongo()
    c = _coll()
    c.create_index([("ticker", ASC), ("created_at", DESC)])
    c.create_index([("created_at", DESC)])


def get_reflections_for_ticker(
    ticker: str,
    limit: int = DEFAULT_REFLECTION_WINDOW,
) -> list[dict]:
    """Return the most recent N reflections for a ticker, newest first.

    Empty list if none exist. Used by the debate module to inject prior
    trade context into the LLM prompt.
    """
    c = _coll()
    cursor = c.find({"ticker": ticker}).sort("created_at", -1).limit(limit)
    return list(cursor)


def get_cross_ticker_lessons(
    exclude_ticker: str,
    limit: int = 3,
    min_alpha_pct: float = 1.0,
) -> list[dict]:
    """Return recent reflections from OTHER tickers where alpha was
    significant — used to surface cross-cutting lessons (e.g. "we keep
    getting burned by earnings-imminent entries across multiple names").
    """
    c = _coll()
    cursor = c.find(
        {"ticker": {"$ne": exclude_ticker}, "alpha_pct": {"$gte": min_alpha_pct}}
    ).sort("created_at", -1).limit(limit)
    return list(cursor)


def record_reflection(
    ticker: str,
    trade_date: str,
    close_date: str,
    entry_price: float,
    exit_price: float,
    shares: float,
    realized_pnl: float,
    realized_pnl_pct: float,
    holding_days: int,
    exit_reason: str,
    benchmark_pnl_pct: float,
    reflection_text: str,
    lesson_tags: Optional[list[str]] = None,
) -> str:
    """Write a reflection document. Returns the inserted _id as a string.

    Idempotent on (ticker, close_date) — re-recording the same close is a no-op
    (updates reflection_text and lesson_tags if changed, keeps the original _id).
    """
    ensure_indexes()
    c = _coll()

    alpha_pct = round(realized_pnl_pct - benchmark_pnl_pct, 4)

    doc = {
        "ticker": ticker,
        "trade_date": trade_date,
        "close_date": close_date,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "shares": shares,
        "realized_pnl": round(realized_pnl, 2),
        "realized_pnl_pct": round(realized_pnl_pct, 4),
        "holding_days": holding_days,
        "exit_reason": exit_reason,
        "benchmark_pnl_pct": round(benchmark_pnl_pct, 4),
        "alpha_pct": alpha_pct,
        "reflection_text": reflection_text,
        "lesson_tags": lesson_tags or [],
        "created_at": datetime.now(timezone.utc),
    }

    result = c.update_one(
        {"ticker": ticker, "close_date": close_date},
        {"$set": doc},
        upsert=True,
    )

    if result.upserted_id:
        log.info(
            "reflection.recorded",
            extra={
                "ticker": ticker,
                "close_date": close_date,
                "alpha_pct": alpha_pct,
                "holding_days": holding_days,
            },
        )
        return str(result.upserted_id)
    return "updated"


def format_reflections_for_prompt(
    ticker: str,
    same_ticker: list[dict],
    cross_ticker: list[dict],
) -> str:
    """Format reflections for injection into the LLM debate prompt.

    Token-efficient: one line per reflection, prefixed with alpha sign so the
    LLM can pattern-match "winners tend to do X" vs "losers tend to do Y".
    """
    if not same_ticker and not cross_ticker:
        return "REFLECTIONS: none yet (first time debating this ticker)"

    lines = []
    for r in same_ticker:
        sign = "+" if r.get("alpha_pct", 0) >= 0 else ""
        alpha = r.get("alpha_pct", 0)
        date = r.get("close_date", "?")
        text = r.get("reflection_text", "")
        lines.append(f"[{date} α{sign}{alpha:.1f}%] {text}")

    for r in cross_ticker:
        sign = "+" if r.get("alpha_pct", 0) >= 0 else ""
        alpha = r.get("alpha_pct", 0)
        date = r.get("close_date", "?")
        other = r.get("ticker", "?")
        text = r.get("reflection_text", "")
        lines.append(f"[{other} {date} α{sign}{alpha:.1f}%] {text}")

    return "REFLECTIONS (closed-loop learning from prior trades):\n  " + "\n  ".join(lines)


def build_reflection_text(
    ticker: str,
    realized_pnl_pct: float,
    alpha_pct: float,
    exit_reason: str,
    context: Optional[dict] = None,
) -> str:
    """Generate a concise reflection text (1 sentence, ≤200 chars).

    Pure function — no LLM call. Designed to be cheap and deterministic.
    Context dict may include: {sector, regime_at_entry, signal_score,
    debate_consensus, had_insider_selling, earnings_in_days, ...} — any
    field is appended to the reflection as a "[k=v]" tag.
    """
    direction = "win" if realized_pnl_pct > 0 else "loss" if realized_pnl_pct < 0 else "flat"
    parts = [
        f"{ticker} {direction} {realized_pnl_pct:+.1f}% (α{alpha_pct:+.1f}%)",
        f"via {exit_reason}",
    ]

    if context:
        tags = []
        for k in ("regime_at_entry", "debate_consensus", "signal_score",
                  "sector", "had_insider_selling", "earnings_in_days",
                  "sleeve"):
            v = context.get(k)
            if v is not None:
                if isinstance(v, bool):
                    tags.append(k + ("=yes" if v else "=no"))
                else:
                    tags.append(f"{k}={v}")
        if tags:
            parts.append("[" + " ".join(tags) + "]")

    text = " ".join(parts)
    return text[:200]


# ---------------------------------------------------------------------------
# CLI: python -m reflection record AAPL 2026-06-15 2026-06-20 100 105 0.04
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="Reflection learning loop CLI")
    sub = parser.add_subparsers(dest="cmd")

    rec = sub.add_parser("record", help="Record a reflection")
    rec.add_argument("ticker")
    rec.add_argument("trade_date")
    rec.add_argument("close_date")
    rec.add_argument("entry_price", type=float)
    rec.add_argument("exit_price", type=float)
    rec.add_argument("shares", type=float)
    rec.add_argument("realized_pnl_pct", type=float)
    rec.add_argument("holding_days", type=int)
    rec.add_argument("exit_reason")
    rec.add_argument("benchmark_pnl_pct", type=float)
    rec.add_argument("--reflection", default=None)
    rec.add_argument("--tags", nargs="*", default=[])

    q = sub.add_parser("query", help="Query reflections for a ticker")
    q.add_argument("ticker")
    q.add_argument("--limit", type=int, default=3)

    args = parser.parse_args()
    if args.cmd == "record":
        r_pct = args.realized_pnl_pct
        a_pct = round(r_pct - args.benchmark_pnl_pct, 4)
        text = args.reflection or build_reflection_text(
            args.ticker, r_pct, a_pct, args.exit_reason
        )
        _id = record_reflection(
            ticker=args.ticker,
            trade_date=args.trade_date,
            close_date=args.close_date,
            entry_price=args.entry_price,
            exit_price=args.exit_price,
            shares=args.shares,
            realized_pnl=r_pct * args.entry_price * args.shares / 100,
            realized_pnl_pct=r_pct,
            holding_days=args.holding_days,
            exit_reason=args.exit_reason,
            benchmark_pnl_pct=args.benchmark_pnl_pct,
            reflection_text=text,
            lesson_tags=args.tags,
        )
        print(_json.dumps({"_id": _id, "reflection_text": text}, indent=2))
    elif args.cmd == "query":
        rows = get_reflections_for_ticker(args.ticker, limit=args.limit)
        print(_json.dumps(rows, indent=2, default=str))
    else:
        parser.print_help()
