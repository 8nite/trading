#!/usr/bin/env python3
"""
FundManager — Sleeve Engine

Daily sleeve engine that:
1. Builds the candidate universe from the stockAnalyst database (top-N
   high-scoring tickers from `etl/candidates.py`).
2. Scores every candidate against each of the 4 sleeves (Momentum,
   Catalyst, Value, MacroTilt).
3. Keeps the best-scoring sleeve per ticker.
4. Writes the ranked candidate list to MongoDB `sleeve_candidates`
   collection (used downstream for sleeve-tagged position attribution).
5. Also tags any CURRENT open positions with their best-fit sleeve
   (writes to `position_sleeve_tags` collection).

Outputs:
  sleeve_candidates           — daily list, one doc per day
  position_sleeve_tags        — current mapping, updated each run

Usage:
  python3 scripts/run_sleeves.py                  # full run
  python3 scripts/run_sleeves.py --backfill-only   # only tag current positions
  python3 scripts/run_sleeves.py --telegram       # also send summary to Telegram
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Project layout
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALGO_TRADING = PROJECT_ROOT / "algo-trading"
sys.path.insert(0, str(ALGO_TRADING))

from db.log_setup import setup_logging, get_logger, new_trace, log_event
from db.mongo import get_collection

from sleeves import (
    default_sleeves, SleeveCandidate, MomentumSleeve, CatalystSleeve,
    ValueSleeve, MacroTiltSleeve, attribute_pnl_by_sleeve,
)

# Force-initialize the project's logger config
try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv(ALGO_TRADING / ".env")
except Exception:
    pass

setup_logging()
log = get_logger("run_sleeves")

CANDIDATES_COLLECTION = "sleeve_candidates"
POSITION_TAGS_COLLECTION = "position_sleeve_tags"


def _load_candidate_universe(limit: int = 50) -> list[str]:
    """Load the candidate universe from MongoDB (ETL candidates) + stockAnalyst.

    The ETL pipeline writes top-N tickers to the `candidates` collection.
    We use that as our universe; if it's empty (ETL hasn't run), we
    fall back to a static large-cap list.
    """
    try:
        col = get_collection("candidates")
        docs = list(col.find().sort("score", -1).limit(limit))
        if docs:
            tickers = [d["ticker"] for d in docs if d.get("ticker")]
            if tickers:
                log_event(log, 20, "universe_from_candidates", n=len(tickers))
                return tickers
    except Exception as exc:
        log.warning(f"candidates fetch failed: {exc}")
    # Static fallback
    log.warning("Using static large-cap universe (candidates collection empty)")
    static = [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA",
        "JPM", "BAC", "GS", "WFC", "C", "MS",
        "UNH", "JNJ", "LLY", "PFE", "ABT", "MRK",
        "PG", "KO", "WMT", "COST", "MDLZ", "PEP",
        "XOM", "CVX", "COP", "SLB", "OXY",
        "HD", "MCD", "NKE", "SBUX", "TGT", "LOW",
        "HON", "UNP", "CAT", "DE", "MMM", "GE",
        "V", "MA", "JPM", "BRK-B",
    ]
    return list(set(static))


def run_sleeves_for_tickers(tickers: list[str], trace_label: str = "sleeves_daily") -> list[SleeveCandidate]:
    """Score every (sleeve, ticker) pair. Return the best-scoring candidate per ticker."""
    trace_id = new_trace(trace_label)
    sleeves = default_sleeves()
    log_event(log, 20, "sleeves_run_start", n_tickers=len(tickers), n_sleeves=len(sleeves))

    all_candidates: list[SleeveCandidate] = []
    n_scored = 0
    n_failed = 0
    t0 = time.time()

    for ticker in tickers:
        for sleeve in sleeves:
            try:
                c = sleeve.score_ticker(ticker)
                if c is not None and c.score > 0:
                    all_candidates.append(c)
                    n_scored += 1
            except Exception as exc:
                n_failed += 1
                log.debug(f"score_ticker({ticker}, {sleeve.name}) failed: {exc}")

    # Keep best per ticker (across sleeves)
    by_ticker: dict[str, SleeveCandidate] = {}
    for c in all_candidates:
        if c.ticker not in by_ticker or c.score > by_ticker[c.ticker].score:
            by_ticker[c.ticker] = c
    deduped = list(by_ticker.values())
    deduped.sort(key=lambda c: c.score, reverse=True)

    elapsed = time.time() - t0
    log_event(
        log, 20, "sleeves_run_end",
        n_tickers=len(tickers), n_scored=n_scored, n_failed=n_failed,
        n_unique=len(deduped), elapsed_sec=round(elapsed, 2),
    )
    return deduped


def write_candidate_snapshot(candidates: list[SleeveCandidate]) -> str:
    """Write today's candidate list to MongoDB; return the doc id."""
    now = datetime.now(timezone.utc)
    doc = {
        "ts": now.isoformat(),
        "ts_dt": now,
        "candidates": [c.__dict__ for c in candidates],
    }
    result = get_collection(CANDIDATES_COLLECTION).insert_one(doc)
    log_event(log, 20, "candidates_persisted", n=len(candidates), doc_id=str(result.inserted_id))
    return str(result.inserted_id)


def write_position_tags(candidates: list[SleeveCandidate]) -> int:
    """Tag each current open position with its best-fit sleeve.

    Writes one doc per ticker to `position_sleeve_tags`. Idempotent
    (replace_one on ticker).
    """
    try:
        from execution.risk import get_trading_client
        client = get_trading_client()
        positions = client.get_all_positions()
    except Exception as exc:
        log.warning(f"write_position_tags: position fetch failed: {exc}")
        return 0

    cand_by_ticker = {c.ticker: c for c in candidates}
    now = datetime.now(timezone.utc)
    col = get_collection(POSITION_TAGS_COLLECTION)
    n_tagged = 0
    for p in positions:
        try:
            ticker = p.symbol
            c = cand_by_ticker.get(ticker)
            if c is None:
                # No sleeve scored positive for this ticker — tag as Untagged
                sleeve = "Untagged"
                score = 0.0
                reason = "no_sleeve_match"
            else:
                sleeve = c.sleeve
                score = c.score
                reason = f"sleeve={c.sleeve} score={c.score:+.2f} (best of {len([x for x in candidates if x.ticker == ticker])} matches)"
            col.replace_one(
                {"ticker": ticker},
                {
                    "ticker": ticker,
                    "sleeve": sleeve,
                    "score": score,
                    "reason": reason,
                    "ts": now.isoformat(),
                    "ts_dt": now,
                },
                upsert=True,
            )
            n_tagged += 1
        except Exception as exc:
            log.warning(f"write_position_tags: failed for {p.symbol}: {exc}")
    log_event(log, 20, "position_tags_written", n=n_tagged)
    return n_tagged


def send_telegram_summary(candidates: list[SleeveCandidate], n_tagged: int,
                          aggregated: list | None = None,
                          order_results: list | None = None) -> None:
    """Send a compact summary to Telegram."""
    if not candidates and not aggregated:
        return
    notify = Path.home() / ".claude/skills/telegram-notify/scripts/send_telegram.py"
    if not notify.exists():
        return
    lines = [
        f"🎯 <b>FundManager — Sleeve Run Complete</b>",
        f"<i>{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</i>",
        "",
    ]
    if aggregated:
        lines.append(f"<b>Aggregated orders ({len(aggregated)}):</b>")
        for o in aggregated[:5]:
            lines.append(
                f"  • {o.sleeve:10} <b>{o.ticker:6}</b> score={o.score:+.2f} "
                f"target=${o.target_dollar:,.0f} ({o.target_weight:.2%})"
            )
        if len(aggregated) > 5:
            lines.append(f"  <i>...+{len(aggregated) - 5} more</i>")
    if order_results is not None:
        submitted = sum(1 for r in order_results if r.get("status") == "submitted")
        blocked = sum(1 for r in order_results if r.get("status") == "blocked")
        skipped = sum(1 for r in order_results if r.get("status") == "skipped")
        lines.append("")
        lines.append(
            f"<b>Order execution:</b> {submitted} submitted, "
            f"{blocked} blocked, {skipped} skipped"
        )
    if not aggregated and candidates:
        lines.append(f"<b>Top 10 candidates by sleeve:</b>")
        for c in candidates[:10]:
            lines.append(
                f"  {c.sleeve:10} <b>{c.ticker:6}</b> score={c.score:+.2f} ({c.sector or '?'})"
            )
    lines.append("")
    lines.append(f"<b>Position tags written:</b> {n_tagged}")
    try:
        import subprocess
        subprocess.run(
            ["python3", str(notify), "\n".join(lines)],
            capture_output=True, text=True, timeout=15,
        )
        log.info("Telegram summary sent")
    except Exception as exc:
        log.warning(f"send_telegram_summary failed: {exc}")


def aggregate_sleeve_orders(candidates: list[SleeveCandidate]) -> list:
    """Run the PortfolioAggregator on a list of sleeve candidates.

    Wraps the aggregator with the default capital allocation. Returns
    AggregatedOrder list. Always runs in-memory; no side effects.

    Pre-filters:
    - Already-held tickers (don't add to existing positions via sleeve)
    - 30-day cooldown (no rebuy of recently-sold tickers)
    """
    from sleeves import PortfolioAggregator, AggregatorConfig, SLEEVE_DEFAULT_ALLOC
    try:
        from execution.risk import get_account, get_trading_client
        from execution.orders import _trading_client  # noqa: F401
        from datetime import timedelta
        equity = get_account()["equity"]
        held = {p.symbol for p in get_trading_client().get_all_positions()}
        # 30-day cooldown
        thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
        sold_oids = list(get_collection("orders").distinct("ticker", {
            "side": "sell",
            "createdAt": {"$gte": thirty_days_ago.replace(tzinfo=None)},
        }))
        cooldown = set(sold_oids)
    except Exception as exc:
        log.warning(f"aggregate_sleeve_orders: account/position fetch failed: {exc}")
        return []

    before = len(candidates)
    candidates = [c for c in candidates if c.ticker not in held]
    candidates = [c for c in candidates if c.ticker not in cooldown]
    excluded = before - len(candidates)
    if excluded:
        log.info(f"aggregate_sleeve_orders: excluded {excluded} (held or 30d cooldown)")

    config = AggregatorConfig(
        equity=equity,
        capital_per_sleeve={
            sleeve: equity * weight
            for sleeve, weight in SLEEVE_DEFAULT_ALLOC.items()
        },
    )
    agg = PortfolioAggregator(config)
    return agg.aggregate(candidates)


def place_sleeve_orders(
    aggregated: list,
    run_id: str,
    place: bool = False,
) -> list[dict]:
    """Convert AggregatedOrder list into orders. Dry-run by default.

    Returns a list of result dicts (one per attempted order), suitable
    for the Telegram summary. If `place=False`, runs in dry-run mode
    (builds the signal but does not call place_order).
    """
    from sleeves import build_sleeve_signal, persist_sleeve_signal, clear_technical_cache
    clear_technical_cache()  # fresh data per run
    results: list[dict] = []
    n_submitted = 0
    n_blocked = 0
    n_skipped = 0
    for o in aggregated:
        signal = build_sleeve_signal(o, run_id=run_id)
        if not signal:
            results.append({
                "ticker": o.ticker, "sleeve": o.sleeve,
                "status": "skipped", "reason": "no_technical_data",
            })
            n_skipped += 1
            continue
        if not place:
            # Dry run: just record the would-be order
            results.append({
                "ticker": o.ticker, "sleeve": o.sleeve,
                "status": "dry_run",
                "decision": signal["decision"],
                "target_dollar": signal["target_dollar"],
                "latest_close": signal["latest_close"],
                "atr": signal["atr"],
            })
            continue
        # Actually place the order — first persist the signal (place_order
        # requires signal["_id"] to update status).
        try:
            from execution.orders import place_order
            signal = persist_sleeve_signal(signal)
            res = place_order(signal)
            status = res.get("status", "unknown")
            results.append({
                "ticker": o.ticker, "sleeve": o.sleeve,
                "status": status,
                "order_id": res.get("order_id"),
                "reason": res.get("reasons") or res.get("reason"),
            })
            if status == "submitted":
                n_submitted += 1
            elif status == "blocked":
                n_blocked += 1
            else:
                n_skipped += 1
        except Exception as exc:
            log.error(f"place_sleeve_orders: {o.ticker} failed: {exc}", exc_info=True)
            results.append({
                "ticker": o.ticker, "sleeve": o.sleeve,
                "status": "error", "reason": str(exc),
            })
            n_skipped += 1
    log_event(
        log, 20, "sleeve_orders",
        n_aggregated=len(aggregated), n_submitted=n_submitted,
        n_blocked=n_blocked, n_skipped=n_skipped, dry_run=not place,
    )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="FundManager sleeve engine")
    parser.add_argument(
        "--universe-limit", type=int, default=50,
        help="Max tickers to score from the candidates collection (default 50)",
    )
    parser.add_argument(
        "--backfill-only", action="store_true",
        help="Only tag current positions; do not score a new universe",
    )
    parser.add_argument(
        "--telegram", action="store_true",
        help="Send summary to Telegram",
    )
    parser.add_argument(
        "--no-persist", action="store_true",
        help="Skip writing to MongoDB (dry run)",
    )
    parser.add_argument(
        "--place-orders", action="store_true",
        help="Actually place orders via Alpaca (default: dry-run, preview only)",
    )
    parser.add_argument(
        "--orders-only", action="store_true",
        help="Skip candidates/tags, just compute and show the order list",
    )
    args = parser.parse_args()

    if args.backfill_only:
        # Use the most recent sleeve_candidates doc
        try:
            recent = list(
                get_collection(CANDIDATES_COLLECTION)
                .find().sort("ts_dt", -1).limit(1)
            )
            if not recent:
                log.error("No prior sleeve_candidates doc; cannot backfill")
                return 1
            candidates = [SleeveCandidate(**c) for c in recent[0].get("candidates", [])]
            log.info(f"Loaded {len(candidates)} candidates from prior run")
        except Exception as exc:
            log.error(f"Backfill failed: {exc}")
            return 1
    else:
        tickers = _load_candidate_universe(limit=args.universe_limit)
        if not tickers:
            log.error("No tickers in universe; aborting")
            return 1
        candidates = run_sleeves_for_tickers(tickers)

    if not candidates:
        log.warning("No candidates produced any positive score")
        # Still run aggregator (it will return [] but we show the user)
        aggregated: list = []
    else:
        aggregated = aggregate_sleeve_orders(candidates)

    if args.orders_only:
        # Just show what the engine would do
        print(f"\n=== Order Preview (DRY-RUN; pass --place-orders to execute) ===")
        if not aggregated:
            print("No aggregated orders to place.")
        for o in aggregated:
            print(f"  • {o.sleeve:10} {o.ticker:6} score={o.score:+.2f} "
                  f"target=${o.target_dollar:,.0f} ({o.target_weight:.2%})  — {o.reason}")
        return 0

    if not args.no_persist and candidates:
        write_candidate_snapshot(candidates)
        n_tagged = write_position_tags(candidates)
    else:
        n_tagged = 0
        if not candidates:
            log.info("No candidates; skipping persistence")
        else:
            log.info("DRY-RUN: skipping persistence")

    # Re-attribute P&L with the new tags
    attr = attribute_pnl_by_sleeve()
    log.info(f"Attribution buckets: { {k: v['n_positions'] for k, v in attr.items()} }")

    # Place (or dry-run) orders
    run_id = datetime.now(timezone.utc).strftime("sleeve-%Y%m%d-%H%M%S")
    order_results = place_sleeve_orders(
        aggregated, run_id=run_id, place=args.place_orders,
    )
    if args.place_orders:
        n_submitted = sum(1 for r in order_results if r.get("status") == "submitted")
        n_blocked = sum(1 for r in order_results if r.get("status") == "blocked")
        n_dry = sum(1 for r in order_results if r.get("status") == "dry_run")
        log_event(log, 20, "sleeve_orders_placed",
                  n_submitted=n_submitted, n_blocked=n_blocked, n_dry=n_dry)

    if args.telegram:
        send_telegram_summary(
            candidates, n_tagged,
            aggregated=aggregated or None,
            order_results=order_results,
        )

    # Print summary
    print(f"\n=== Sleeve Run Summary ===")
    print(f"Candidates scored: {len(candidates)}")
    if candidates:
        by_sleeve: dict[str, int] = {}
        for c in candidates:
            by_sleeve[c.sleeve] = by_sleeve.get(c.sleeve, 0) + 1
        for sleeve, n in by_sleeve.items():
            print(f"  {sleeve:10}: {n} candidates")
    print(f"Aggregated orders: {len(aggregated)}")
    if aggregated:
        for o in aggregated[:10]:
            print(f"  • {o.sleeve:10} {o.ticker:6} score={o.score:+.2f} "
                  f"target=${o.target_dollar:,.0f} ({o.target_weight:.2%})")
    if order_results:
        n_sub = sum(1 for r in order_results if r.get("status") == "submitted")
        n_blk = sum(1 for r in order_results if r.get("status") == "blocked")
        n_dry = sum(1 for r in order_results if r.get("status") == "dry_run")
        n_skp = sum(1 for r in order_results if r.get("status") == "skipped")
        n_err = sum(1 for r in order_results if r.get("status") == "error")
        mode = "LIVE" if args.place_orders else "DRY-RUN"
        print(f"\nOrder execution [{mode}]: {n_sub} submitted, {n_blk} blocked, "
              f"{n_dry} dry-run, {n_skp} skipped, {n_err} errors")
    print(f"Position tags written: {n_tagged}")
    print(f"Attribution: {len(attr)} buckets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
