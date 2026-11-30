"""30-day smoke test runner — validates mechanics + measures LLM cost/time per day.

Run: nohup .venv/bin/python -m backtest.smoke > smoke.log 2>&1 &
Poll: tail -f smoke.log  OR  check bt_daylog in mongo
"""
import json
import logging
import sys

from db.log_setup import setup_logging
from db.mongo import get_collection
from backtest import harness


def main():
    setup_logging()
    log = logging.getLogger("backtest.smoke")

    # Clean slate for an honest measurement
    # (bt_daily_bars NOT cleared — immutable market data, reused as cache)
    for c in ("orders", "signals", "llm_calls", "candidates", "run_logs",
              "risk_snapshots", "bt_checkpoint", "bt_daylog", "bt_equity_curve",
              "market_regime", "news_articles", "position_hwm", "trade_reflections"):
        get_collection(c).delete_many({})
    log.info("cleared backtest collections for clean smoke run")

    summary = harness.run(
        start_date="2023-04-10",
        end_date="2023-05-19",     # ~28 trading days, spring-2023 rally
        initial_equity=100_000.0,
        universe_size=100,
        top_n_candidates=20,
        resume=False,
    )

    # Cost/time roll-up
    daylogs = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    total_llm = sum(d.get("llm_cost_usd", 0) for d in daylogs)
    total_time = sum(d.get("elapsed_sec", 0) for d in daylogs)
    days_with_buys = sum(1 for d in daylogs if d.get("buys", 0) > 0)
    n = len(daylogs)
    llm_calls = get_collection("llm_calls").count_documents({})
    orders = get_collection("orders").count_documents({})

    rollup = {
        "days_run": n,
        "days_with_buys": days_with_buys,
        "total_orders": orders,
        "total_llm_calls": llm_calls,
        "total_llm_cost_usd": round(total_llm, 4),
        "total_wall_seconds": round(total_time, 1),
        "avg_sec_per_day": round(total_time / n, 1) if n else 0,
        "llm_calls_per_buys_day": round(llm_calls / max(days_with_buys, 1), 1),
        "summary": summary,
    }
    # Extrapolation to 5 years (~1260 trading days)
    if n:
        rollup["extrapolated_5y_hours"] = round(total_time / n * 1260 / 3600, 1)
        rollup["extrapolated_5y_llm_cost_usd"] = round(total_llm / n * 1260, 2)

    log.info("SMOKE ROLLUP:\n" + json.dumps(rollup, indent=2, default=str))
    with open("smoke_rollup.json", "w") as f:
        json.dump(rollup, f, indent=2, default=str)


if __name__ == "__main__":
    main()
