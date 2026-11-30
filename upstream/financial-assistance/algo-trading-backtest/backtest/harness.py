"""Backtest harness — replays the live fund-manager pipeline business-day by day.

For each NYSE trading day in [start, end]:
  1. Advance the broker + freeze the clock to that day's close (set_sim_date)
     → yesterday's pending orders fill at today's open; bracket exits run; mark to close
  2. Refresh the candidate universe (populate_candidates) with frozen `updatedAt`
  3. Run the REAL signal pipeline (run_signal_pass): auto-exit → candidates →
     technical (point-in-time bars) → news → aggregate → LLM debate → risk →
     place_order (queued, fills next day)
  4. Checkpoint broker state + per-day cost/time to the local backtest Mongo

Resumable: a checkpoint is written after every day. On restart, the harness
restores broker state + equity curve and resumes from the next day.
"""

import logging
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

from backtest import inject as inj
from backtest import clock
from backtest.broker import SimulatedBroker
from backtest.barstore import DailyBarStore
from backtest import universe as U
from backtest.calendar import explicit_session_rows
from db.mongo import get_collection

load_dotenv = None
from dotenv import load_dotenv
load_dotenv()

logger = logging.getLogger("backtest.harness")

CHECKPOINT_COLL = "bt_checkpoint"
DAYLOG_COLL = "bt_daylog"
EQUITY_COLL = "bt_equity_curve"


def _assert_scratch_database() -> None:
    """Fail closed before any harness collection access."""
    name = os.getenv("MONGO_DB", "")
    if not name.startswith("mission_") or name in {
        "algo_trading", "algo_trading_backtest",
    }:
        raise RuntimeError(
            "backtest requires a fresh MONGO_DB beginning with mission_; "
            "refusing default/live/sentinel database"
        )


def _trading_days(start: datetime, end: datetime, store: DailyBarStore | None = None) -> list[datetime]:
    """NYSE trading days from SPY's daily bars over [start, end]."""
    store = store or DailyBarStore()
    # Fetch SPY over a slightly wider window to be safe
    if not store.has("SPY"):
        store.load(["SPY"], start - timedelta(days=10), end + timedelta(days=10), batch=1)
    spy = store._bars.get("SPY", {})
    days = sorted(datetime.fromisoformat(d).replace(tzinfo=timezone.utc) for d in spy)
    return [d for d in days if start.date() <= d.date() <= end.date()]


def _llm_cost_since(ts: datetime) -> float:
    """Sum LLM call costs recorded since `ts` (UTC)."""
    try:
        col = get_collection("llm_calls")
        total = 0.0
        for doc in col.find({"timestamp": {"$gte": ts}}):
            total += float(doc.get("cost_usd", 0) or 0)
        return round(total, 4)
    except Exception:
        return 0.0


def run(
    start_date: str,
    end_date: str,
    initial_equity: float = 100_000.0,
    universe_size: int = 120,
    min_mcap: float = 10e9,
    top_n_candidates: int = 20,
    resume: bool = True,
) -> dict:
    """Run the backtest from start_date to end_date (YYYY-MM-DD)."""
    _assert_scratch_database()
    start = datetime.fromisoformat(start_date).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(end_date).replace(tzinfo=timezone.utc)

    # 1. Build universe + trading calendar
    tickers = U.build_universe(min_mcap=min_mcap, top_n=universe_size)
    # Add SPY for the calendar (already included if liquid) and any held tickers
    # Both core target prices and the SPX regime series are seeded into this
    # scratch bar store.  The core reader applies the 13:00 ET completed
    # session cutoff before consuming ^GSPC closes.
    bar_tickers = sorted(set(tickers) | {"SPY", "^GSPC"})

    store = DailyBarStore()
    # Pre-fetch bars over the full window + lookback for warmup
    fetch_start = start - timedelta(days=400)   # weekly warmup needs ~1y of history
    logger.info(f"pre-fetching daily bars for {len(bar_tickers)} tickers ({fetch_start.date()}→{end.date()})")
    store.load(bar_tickers, fetch_start, end, batch=50)

    trading_days = _trading_days(start, end, store)
    logger.info(f"trading days: {len(trading_days)} ({trading_days[0].date()}→{trading_days[-1].date()})")
    session_rows = explicit_session_rows(day.date() for day in trading_days)

    # 2. Install broker + injection (get_bar wired to the bar store)
    broker = inj.install(
        initial_equity=initial_equity,
        get_bar=store.get_bar,
        barstore=store,
        calendar=session_rows,
    )

    # 2b. Pre-compute social scores (insider + short interest) for the universe.
    # Done once at start — cached in bt_social, read during candidate population.
    try:
        from signals.social import precompute_all
        precompute_all(tickers)
    except Exception as e:
        logger.warning(f"social precompute failed (non-fatal): {e}")

    # 3. Resume from checkpoint if present
    start_idx = 0
    cp_col = get_collection(CHECKPOINT_COLL)
    if resume:
        cp = cp_col.find_one(sort=[("day_index", -1)])
        if cp and cp.get("broker_state"):
            broker.load_state(cp["broker_state"])
            start_idx = cp["day_index"] + 1
            logger.info(f"resumed from checkpoint at day_index={cp['day_index']} ({cp.get('date')})")
        else:
            logger.info("no checkpoint found — fresh run")
    else:
        cp_col.delete_many({})
        get_collection(DAYLOG_COLL).delete_many({})
        get_collection(EQUITY_COLL).delete_many({})

    # 4. Import the live pipeline (after install so patches apply)
    from signals.engine import run_signal_pass

    # 5. Main loop
    for i in range(start_idx, len(trading_days)):
        day = trading_days[i]
        t0 = time.monotonic()

        # Advance broker + freeze clock
        inj.set_sim_date(day)
        wall_before = time.time()

        # Refresh universe for the frozen date
        try:
            U.populate_candidates(day, min_mcap=min_mcap, top_n=universe_size)
        except Exception as e:
            logger.error(f"day {day.date()}: universe populate failed: {e}")

        # Run the real pipeline
        signals = []
        err = None
        try:
            signals = run_signal_pass(top_n=top_n_candidates)
        except Exception as e:
            err = repr(e)
            logger.error(f"day {day.date()}: run_signal_pass failed: {err}", exc_info=True)

        elapsed = time.monotonic() - t0
        llm_cost = _llm_cost_since(datetime.fromtimestamp(wall_before, tz=timezone.utc))

        acct = broker.get_account()
        buys = [s for s in signals if s.get("side") == "buy"]
        sells = [s for s in signals if s.get("side") == "sell"]

        # Per-day log
        daylog = {
            "day_index": i,
            "date": day,
            "equity": round(acct.equity, 2),
            "cash": round(acct.cash, 2),
            "open_positions": len(broker.holdings),
            "signals": len(signals),
            "buys_queued": len(broker.pending),
            "buys": len(buys),
            "sells": len(sells),
            "elapsed_sec": round(elapsed, 2),
            "llm_cost_usd": llm_cost,
            "error": err,
        }
        get_collection(DAYLOG_COLL).update_one(
            {"day_index": i}, {"$set": daylog}, upsert=True
        )
        get_collection(EQUITY_COLL).insert_one({
            "date": day, "equity": round(acct.equity, 2),
            "cash": round(acct.cash, 2), "open_positions": len(broker.holdings),
        })

        # Checkpoint broker state (for resumability)
        cp_col.update_one(
            {"day_index": i},
            {"$set": {"day_index": i, "date": day, "broker_state": broker.state(), "updatedAt": datetime.now(timezone.utc)}},
            upsert=True,
        )

        logger.info(
            f"[{i+1}/{len(trading_days)}] {day.date()} eq=${acct.equity:,.0f} "
            f"pos={len(broker.holdings)} signals={len(signals)} buys_q={len(broker.pending)} "
            f"{elapsed:.1f}s ${llm_cost:.3f}"
            + (f" ERR={err[:60]}" if err else "")
        )

    inj.unfreeze()

    # 6. Final: force-close + summary
    summary = broker.summary()
    summary["days_run"] = len(trading_days) - start_idx
    summary["start_date"] = start_date
    summary["end_date"] = end_date
    logger.info(f"BACKTEST COMPLETE — {summary}")
    return summary


if __name__ == "__main__":
    import sys
    from db.log_setup import setup_logging
    setup_logging()
    args = sys.argv[1:]
    if len(args) >= 2:
        run(args[0], args[1], resume="--fresh" not in args)
    else:
        print("usage: python -m backtest.harness START_DATE END_DATE [--fresh]")
