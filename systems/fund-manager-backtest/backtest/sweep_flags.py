"""Phase-3 flag A/B sweep — one flag at a time vs baseline.

For each config: wipe state collections (bars cache preserved), run the
harness over the window, compute return/Sharpe/maxDD vs SPY, append the
result to sweep_flag_results.json. Deterministic (BACKTEST_SKIP_DEBATE=1,
news=0, bars from cache).

Usage:
  python -m backtest.sweep_flags START END [--configs all|single:FLAG]
"""
import importlib
import json
import logging
import os
import sys
from datetime import datetime, timezone

from db.log_setup import setup_logging
from db.mongo import get_collection

setup_logging()
log = logging.getLogger("backtest.sweep_flags")

STATE_COLS = ("orders", "signals", "candidates", "run_logs", "risk_snapshots",
              "bt_checkpoint", "bt_daylog", "bt_equity_curve", "position_hwm",
              "trade_reflections", "market_regime", "news_articles", "llm_calls",
              "decision_traces")

ALL_FLAGS = ("TECH_MOMENTUM_V2", "REGIME_TREND_GATE", "EXIT_CHANDELIER",
             "EXIT_TIGHTEN", "EARNINGS_BLACKOUT", "RANK_CONCENTRATION")

RESULTS_FILE = os.path.join(os.path.dirname(__file__), "..", "sweep_flag_results.json")


def _metrics(daylogs, curve):
    eqs = [p["equity"] for p in curve]
    dates = [p["date"] for p in curve]
    if not eqs:
        return {}
    total_ret = eqs[-1] / eqs[0] - 1
    # daily returns → annualized Sharpe (rf=0, ~252d)
    rets = [(eqs[i] / eqs[i - 1] - 1) for i in range(1, len(eqs)) if eqs[i - 1] > 0]
    sharpe = 0.0
    if len(rets) > 5:
        m = sum(rets) / len(rets)
        v = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
        sd = v ** 0.5
        sharpe = round(m / sd * (252 ** 0.5), 3) if sd > 0 else 0.0
    peak = eqs[0]
    max_dd = 0.0
    for e in eqs:
        peak = max(peak, e)
        max_dd = min(max_dd, e / peak - 1)
    n_days = (len(eqs) - 1) or 1
    years = n_days / 252
    cagr = ((eqs[-1] / eqs[0]) ** (1 / years) - 1) if years > 0 and eqs[0] > 0 else 0.0
    return {
        "total_return_pct": round(total_ret * 100, 2),
        "cagr_pct": round(cagr * 100, 2),
        "sharpe": sharpe,
        "max_drawdown_pct": round(max_dd * 100, 2),
        "days": len(eqs),
        "first_date": str(dates[0])[:10],
        "last_date": str(dates[-1])[:10],
    }


def _spy_metrics(store, start, end):
    spy = store._bars.get("SPY", {})
    in_window = sorted(k for k in spy if start[:10] <= k <= end[:10])
    if len(in_window) < 2:
        return {}
    eqs = [spy[k]["close"] for k in in_window]
    rets = [(eqs[i] / eqs[i - 1] - 1) for i in range(1, len(eqs))]
    m = sum(rets) / len(rets)
    v = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    sd = v ** 0.5
    return {
        "total_return_pct": round((eqs[-1] / eqs[0] - 1) * 100, 2),
        "sharpe": round(m / sd * (252 ** 0.5), 3) if sd > 0 else 0.0,
    }


def run_config(name, env_flags, start, end, universe_size=120, top_n=30):
    # Wipe state
    for c in STATE_COLS:
        try:
            get_collection(c).delete_many({})
        except Exception:
            pass
    # Set env BEFORE importing/reloading modules (flags are read at import)
    for f in ALL_FLAGS:
        os.environ.pop(f, None)
    for k, v in env_flags.items():
        os.environ[k] = str(v)

    # Fresh modules + broker per config:
    #  - inj.reset() drops the SimulatedBroker singleton (otherwise each
    #    config COMPOUNDS on the previous config's book — day-1 pos=11 bug)
    #  - importlib.reload re-reads module-level flags (TECH_MOMENTUM_V2 etc.)
    # ORDERING IS LOAD-BEARING: patch signals.news.get_news_score BEFORE
    # reloading signals.engine — engine binds `from signals.news import
    # get_news_score` at import time. Original flow relied on harness.run's
    # lazy engine import (after install()); here engine is already imported
    # by the reload, so the patch must come first or every news call hits
    # live yfinance (slow + errors).
    from backtest import inject as inj
    inj.reset()
    import signals.news as _n
    _n.get_news_score = lambda ticker, **kw: {
        "score": 0.0, "article_count": 0, "source": "backtest_no_historical_news",
    }
    import signals.technical as _t
    importlib.reload(_t)
    import signals.engine as _e
    importlib.reload(_e)
    import execution.orders as _o
    importlib.reload(_o)
    import execution.risk as _r
    importlib.reload(_r)
    import backtest.harness as harness
    importlib.reload(harness)

    log.info(f"=== CONFIG {name}: {env_flags} ===")
    summary = harness.run(start_date=start, end_date=end, initial_equity=100_000.0,
                          universe_size=universe_size, top_n_candidates=top_n,
                          resume=False)
    curve = list(get_collection("bt_equity_curve").find({}).sort("date", 1))
    daylogs = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    orders = list(get_collection("orders").find({}))
    m = _metrics(daylogs, curve)
    m["closed_trades"] = summary.get("closed_trades", 0)
    m["open_positions"] = summary.get("open_positions", 0)
    m["win_rate"] = summary.get("win_rate", 0)
    m["total_orders"] = len(orders)
    sells = [o for o in orders if o.get("side") == "sell"]
    m["sell_orders"] = len(sells)
    exit_mix = {}
    for o in sells:
        d = o.get("decision") or o.get("run_id") or "?"
        exit_mix[d] = exit_mix.get(d, 0) + 1
    m["exit_mix"] = exit_mix
    inj.unfreeze()
    return {"config": name, "flags": env_flags, **m}


def main():
    args = sys.argv[1:]
    start, end = args[0], args[1]
    only = "all"
    if "--configs" in args:
        only = args[args.index("--configs") + 1]
    elif "--only" in args:
        only = args[args.index("--only") + 1]

    from backtest.barstore import DailyBarStore
    store = DailyBarStore()
    from datetime import timedelta
    store.load(["SPY"], datetime.fromisoformat(start) - timedelta(days=10),
               datetime.fromisoformat(end) + timedelta(days=10), batch=1)
    spy = _spy_metrics(store, start, end)
    log.info(f"SPY window metrics: {spy}")

    if only.startswith("combo:"):
        pairs = [p.split("=") for p in only[6:].split(",") if "=" in p]
        configs = [("combo", {k: v for k, v in pairs})]
    elif only in ALL_FLAGS or only == "baseline":
        configs = [(only, {only: 1} if only != "baseline" else {})]
    else:
        configs = [("baseline", {})] + [(f, {f: 1}) for f in ALL_FLAGS]

    results = []
    try:
        with open(RESULTS_FILE) as fh:
            results = json.load(fh)
    except Exception:
        pass

    run_id = f"{start}→{end}"
    for name, flags in configs:
        r = run_config(name, flags, start, end)
        r["window"] = run_id
        r["spy"] = spy
        results.append(r)
        log.info(f"RESULT {name}: {json.dumps(r)}")
        with open(RESULTS_FILE, "w") as fh:
            json.dump(results, fh, indent=1, default=str)

    log.info("SWEEP COMPLETE — results in sweep_flag_results.json")


if __name__ == "__main__":
    main()
