"""1-year validation run — sanity-check strategy across a full year before 5y.

Window: 2023-07-09 → 2024-07-09 (covers the 2023 H2 rally + early-2024 AI run).
Clears backtest collections, runs the harness fresh, writes a rollup.
Resumable: if interrupted, re-run with --resume to continue from the checkpoint.
"""
import json
import logging
import sys

from db.log_setup import setup_logging
from db.mongo import get_collection
from backtest import harness


def main():
    setup_logging()
    log = logging.getLogger("backtest.run1y")
    resume = "--resume" in sys.argv

    if not resume:
        for c in ("orders", "signals", "llm_calls", "candidates", "run_logs",
                  "risk_snapshots", "bt_checkpoint", "bt_daylog", "bt_equity_curve",
                  "bt_daily_bars", "market_regime", "news_articles"):
            get_collection(c).delete_many({})
        log.info("cleared backtest collections for fresh 1-year run")

    harness.run(
        start_date="2023-07-09",
        end_date="2024-07-09",
        initial_equity=100_000.0,
        universe_size=120,
        top_n_candidates=20,
        resume=resume,
    )

    # Rollup
    import numpy as np
    dl = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    if not dl:
        return
    eq = [d["equity"] for d in dl]
    n = len(dl)
    rets = np.diff(eq) / eq[:-1] if len(eq) > 1 else []
    sharpe = float(np.mean(rets) / np.std(rets, ddof=1) * np.sqrt(252)) if len(rets) > 1 and np.std(rets, ddof=1) > 0 else 0
    peak = np.maximum.accumulate(eq); dd = (peak - eq) / np.where(peak > 0, peak, 1)
    buys = sum(d.get("buys", 0) for d in dl)
    rollup = {
        "days": n, "final_equity": eq[-1], "return_pct": round((eq[-1] / eq[0] - 1) * 100, 2),
        "sharpe": round(sharpe, 2), "max_dd_pct": round(float(np.max(dd)) * 100, 2),
        "total_buys": buys, "total_orders": get_collection("orders").count_documents({}),
        "total_llm_calls": get_collection("llm_calls").count_documents({}),
        "final_positions": dl[-1].get("open_positions", 0),
    }
    log.info("1Y ROLLUP:\n" + json.dumps(rollup, indent=2))
    with open("run1y_rollup.json", "w") as f:
        json.dump(rollup, f, indent=2)


if __name__ == "__main__":
    main()
