"""Parameter sweep — find the cap settings that fix the cash-drag underperformance.

Runs multiple (MAX_POSITION_PCT, MAX_PORTFOLIO_HEAT) configs over the same window
with the LLM debate BYPASSED (debate is constant across configs). Reports
deployment %, return, Sharpe, MaxDD for each so we can pick the best risk/return.

Usage: .venv/bin/python -m backtest.sweep
"""
import json
import logging
import os
import numpy as np

from db.mongo import get_collection
from backtest import harness

WINDOW_START = "2023-07-09"
WINDOW_END = "2024-01-10"   # ~6 months, representative

CONFIGS = [
    {"name": "A_baseline",   "MAX_POSITION_PCT": "5.0",  "MAX_PORTFOLIO_HEAT": "0.10"},
    {"name": "B_raise_heat", "MAX_POSITION_PCT": "5.0",  "MAX_PORTFOLIO_HEAT": "0.18"},
    {"name": "C_raise_pos",  "MAX_POSITION_PCT": "8.0",  "MAX_PORTFOLIO_HEAT": "0.10"},
    {"name": "D_raise_both", "MAX_POSITION_PCT": "8.0",  "MAX_PORTFOLIO_HEAT": "0.18"},
    {"name": "E_aggressive", "MAX_POSITION_PCT": "10.0", "MAX_PORTFOLIO_HEAT": "0.25"},
]


def _reset():
    from backtest import inject as inj
    inj.reset()   # fresh broker + patches per config
    for c in ("orders", "signals", "candidates", "run_logs", "risk_snapshots",
              "bt_checkpoint", "bt_daylog", "bt_equity_curve", "market_regime"):
        get_collection(c).delete_many({})


def _metrics():
    dl = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    if not dl:
        return None
    eq = [d["equity"] for d in dl]
    n = len(dl)
    deploy = [(d["equity"] - d.get("cash", d["equity"])) / d["equity"] * 100 for d in dl if d.get("equity", 0) > 0]
    rets = np.diff(eq) / eq[:-1] if len(eq) > 1 else []
    sharpe = float(np.mean(rets) / np.std(rets, ddof=1) * np.sqrt(252)) if len(rets) > 1 and np.std(rets, ddof=1) > 0 else 0
    peak = np.maximum.accumulate(eq); dd = (peak - eq) / np.where(peak > 0, peak, 1)
    return {
        "days": n,
        "return_pct": round((eq[-1] / eq[0] - 1) * 100, 2),
        "avg_deploy_pct": round(float(np.mean(deploy)), 1) if deploy else 0,
        "max_deploy_pct": round(float(max(deploy)), 1) if deploy else 0,
        "sharpe": round(sharpe, 2),
        "max_dd_pct": round(float(np.max(dd)) * 100, 2),
        "final_positions": dl[-1].get("open_positions", 0),
        "orders": get_collection("orders").count_documents({}),
    }


def main():
    logging.basicConfig(level=logging.WARNING)
    log = logging.getLogger("backtest.sweep")
    os.environ["BACKTEST_SKIP_DEBATE"] = "1"   # bypass debate for fast cap isolation
    results = []

    for cfg in CONFIGS:
        log.info(f"=== {cfg['name']}: pos={cfg['MAX_POSITION_PCT']}% heat={cfg['MAX_PORTFOLIO_HEAT']} ===")
        os.environ["MAX_POSITION_PCT"] = cfg["MAX_POSITION_PCT"]
        os.environ["MAX_PORTFOLIO_HEAT"] = cfg["MAX_PORTFOLIO_HEAT"]
        _reset()
        try:
            harness.run(WINDOW_START, WINDOW_END, universe_size=100, top_n_candidates=20, resume=False)
            m = _metrics()
            m["config"] = cfg["name"]
            m["pos_pct"] = cfg["MAX_POSITION_PCT"]
            m["heat"] = cfg["MAX_PORTFOLIO_HEAT"]
            results.append(m)
            log.info(f"  → {m}")
        except Exception as e:
            log.error(f"  {cfg['name']} FAILED: {e}")
            results.append({"config": cfg["name"], "error": str(e)[:100]})

    print("\n" + "=" * 70)
    print("PARAMETER SWEEP RESULTS (debate bypassed — isolating cap effects)")
    print("=" * 70)
    print(f"{'config':<14} {'return%':>8} {'deploy%':>8} {'sharpe':>7} {'maxdd%':>7} {'orders':>6}")
    for r in results:
        if "error" in r:
            print(f"{r['config']:<14} ERROR: {r['error']}")
        else:
            print(f"{r['config']:<14} {r['return_pct']:>8.2f} {r['avg_deploy_pct']:>8.1f} {r['sharpe']:>7.2f} {r['max_dd_pct']:>7.2f} {r['orders']:>6}")
    with open("sweep_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("\nsaved sweep_results.json")


if __name__ == "__main__":
    main()
