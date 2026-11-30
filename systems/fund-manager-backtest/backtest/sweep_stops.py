"""Stop-multiplier sweep — find the stop/target that beats SPY over 5 years.

The 5-year backtest showed avg stop gap = 43% (4x weekly ATR) → positions ride down
43% before exiting → drawdown matches SPY (no protection). This sweeps tighter stops
to cut losers faster while preserving the strategy's good trade selection (2.6:1 R/R).

Holds config D caps (8% pos / 18% heat). Debate bypassed (constant across configs).
"""
import json
import logging
import os
import numpy as np

from db.mongo import get_collection
from backtest import harness, inject as inj

WINDOW_START = "2023-07-09"
WINDOW_END = "2024-07-09"    # 1-year for fast sweep; validate winner on 5y

CONFIGS = [
    {"name": "stop4_tgt6", "stop": "4.0", "target": "6.0"},   # current (config D)
    {"name": "stop3_tgt6", "stop": "3.0", "target": "6.0"},
    {"name": "stop2.5_tgt6", "stop": "2.5", "target": "6.0"},
    {"name": "stop2_tgt6", "stop": "2.0", "target": "6.0"},
    {"name": "stop2_tgt4", "stop": "2.0", "target": "4.0"},   # tighter both, faster recycle
    {"name": "stop1.5_tgt4.5", "stop": "1.5", "target": "4.5"},
]


def _reset():
    inj.reset()
    import execution.orders as _o
    # re-read env into module globals (they were bound at first import)
    _o.ATR_STOP_MULTIPLIER = float(os.getenv("ATR_STOP_MULTIPLIER", "4.0"))
    _o.ATR_TARGET_MULTIPLIER = float(os.getenv("ATR_TARGET_MULTIPLIER", "6.0"))
    for c in ("orders", "signals", "candidates", "run_logs", "risk_snapshots",
              "bt_checkpoint", "bt_daylog", "bt_equity_curve", "market_regime"):
        get_collection(c).delete_many({})


def _metrics():
    dl = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    if not dl:
        return None
    eq = [d["equity"] for d in dl]
    deploy = [(d["equity"] - d.get("cash", d["equity"])) / d["equity"] * 100 for d in dl if d.get("equity", 0) > 0]
    rets = np.diff(eq) / eq[:-1]
    sharpe = float(np.mean(rets) / np.std(rets, ddof=1) * np.sqrt(252)) if len(rets) > 1 and np.std(rets, ddof=1) > 0 else 0
    peak = np.maximum.accumulate(eq); dd = (peak - eq) / np.where(peak > 0, peak, 1)
    return {
        "return_pct": round((eq[-1] / eq[0] - 1) * 100, 2),
        "cagr_pct": round(((eq[-1] / eq[0]) ** (1 / (len(dl) / 252)) - 1) * 100, 2),
        "sharpe": round(sharpe, 2),
        "max_dd_pct": round(float(np.max(dd)) * 100, 2),
        "avg_deploy_pct": round(float(np.mean(deploy)), 1) if deploy else 0,
        "orders": get_collection("orders").count_documents({}),
    }


def main():
    logging.basicConfig(level=logging.ERROR)   # suppress WARNING spam for speed (500 lines/day)
    os.environ["BACKTEST_SKIP_DEBATE"] = "1"
    os.environ["MAX_POSITION_PCT"] = "8.0"
    os.environ["MAX_PORTFOLIO_HEAT"] = "0.18"
    results = []
    for cfg in CONFIGS:
        os.environ["ATR_STOP_MULTIPLIER"] = cfg["stop"]
        os.environ["ATR_TARGET_MULTIPLIER"] = cfg["target"]
        print(f"=== {cfg['name']} (stop={cfg['stop']} target={cfg['target']}) ===", flush=True)
        _reset()
        try:
            harness.run(WINDOW_START, WINDOW_END, universe_size=100, top_n_candidates=20, resume=False)
            m = _metrics(); m["config"] = cfg["name"]; results.append(m)
            print(f"  -> ret={m['return_pct']:+.1f}% cagr={m['cagr_pct']:.1f}% sharpe={m['sharpe']} maxdd={m['max_dd_pct']}% deploy={m['avg_deploy_pct']}% orders={m['orders']}", flush=True)
        except Exception as e:
            print(f"  FAILED: {e}", flush=True)
            results.append({"config": cfg["name"], "error": str(e)[:100]})

    print("\n" + "=" * 78)
    print("STOP-MULTIPLIER SWEEP (5y, config D caps, debate bypassed)")
    print(f"{'config':<16} {'return':>8} {'cagr':>6} {'sharpe':>7} {'maxdd':>7} {'deploy':>7} {'orders':>6}")
    print(f"{'SPY benchmark':<16} {'+72.6%':>8} {'11.6':>6} {'':>7} {'25.4':>7} {'100':>7}")
    for r in results:
        if "error" in r:
            print(f"{r['config']:<16} ERROR")
        else:
            print(f"{r['config']:<16} {r['return_pct']:>+7.1f}% {r['cagr_pct']:>5.1f}% {r['sharpe']:>7.2f} {r['max_dd_pct']:>6.1f}% {r['avg_deploy_pct']:>6.1f}% {r['orders']:>6}")
    json.dump(results, open("sweep_stops_results.json", "w"), indent=2)


if __name__ == "__main__":
    main()
