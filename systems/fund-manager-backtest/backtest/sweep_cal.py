"""Single-config FM calibration sweep runner — mission m3-fm-sweeps (M3).

One process = ONE config = ONE scratch Mongo DB. The parent driver
(`artifacts/backtests/calibration/fm/run-campaign.py`) spawns this module once
per sweep point with the full configuration carried in ENVIRONMENT VARIABLES,
so every recorded command line literally shows `MONGO_DB=<scratch>` and
`BACKTEST_SKIP_DEBATE=1` (VAL-CALF-001 evidence) plus the swept values.

Safety rails (hard):
  * Refuses to start unless MONGO_DB is set and != the protected default DB
    name ("algo_trading_backtest").
  * Refuses to start unless BACKTEST_SKIP_DEBATE=1 (sweeps are fast-mode only;
    debate-on headline runs belong to m2-fm-baseline / M4 verification).
  * Wipes ONLY the scratch DB's state collections; bt_daily_bars /
    bt_social / fundamental_research are seeded read-only from the M2 baseline
    scratch DB (mission_fm_baseline). Debate/LLM work is disabled; any
    remaining startup context-cache fetches follow the existing replay path.

Swept axes (env -> effect):
  FM_SWEEP_BUY_THRESHOLD / FM_SWEEP_STRONG_THRESHOLD
      Decision bars are HARDCODED in signals.engine.get_decision() (0.35/0.70;
      risk-on variants -0.10). When these env vars are set, this module wraps
      get_decision/buy_threshold post-install with parameterized equivalents
      that keep the original risk-on offset (-0.10) and the fixed sell bars.
      Absent env -> functions untouched (control runs are bit-faithful).
  WEIGHT_FUNDAMENTAL / WEIGHT_TECHNICAL
      Read at signals.engine import; inject.install() renormalizes over
      tech+fund (news=0 replay), so only the fund:tech RATIO matters.
      fund=0.6/tech=0.4 -> 0.75/0.50 post-renorm, etc.
  MAX_BUYS_PER_DAY          read per-call in the candidate loop (env-native).
  TRAIL_STOP_PCT            legacy %-trail branch (orders.py import-time).
  EXIT_CHANDELIER=1 + CHAN_ATR_MULT (+ CHAN_MIN_GAIN)
                            chandelier branch (orders.py import-time).
  REGIME_TREND_GATE         absolute-momentum gate (engine import-time).
  RANK_CONCENTRATION=1 + RANK_MIN_MARGIN
                            edge-over-bar noise filter (engine import-time).
                            RANK_MIN_MARGIN is inert unless the concentration
                            filter is enabled — margin runs set both; this
                            combination is a documented deviation from the
                            live default (filter OFF).

Usage (child):
  MONGO_DB=mission_m3fm_x BACKTEST_SKIP_DEBATE=1 [FM_SWEEP_* / flag env...] \
      .venv/bin/python -m backtest.sweep_cal --run-one <run_id> \
      --out-json <path>.json [--window 2025-07-01 2026-06-30]

Pure helpers (threshold decision, metrics math, env-plan building) live at
module top with no Mongo/network side effects so tests can import safely.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Callable, Optional

DEFAULT_DB = "algo_trading_backtest"
WINDOW_START_DEFAULT = "2025-07-01"
WINDOW_END_DEFAULT = "2026-06-30"

# State collections wiped per run on the SCRATCH db (mirrors backtest/sweep_flags.py
# STATE_COLS + the M2 bootstrap list). bt_daily_bars / bt_social /
# fundamental_research are deliberately NOT state — they are seeded caches.
STATE_COLS = (
    "orders", "signals", "llm_calls", "candidates", "run_logs", "risk_snapshots",
    "bt_checkpoint", "bt_daylog", "bt_equity_curve", "position_hwm",
    "trade_reflections", "market_regime", "news_articles", "decision_traces",
)

SEED_COLS = ("bt_daily_bars", "bt_social", "fundamental_research")

# Every env key this campaign may sweep. The parent strips all of these from
# the inherited environment before applying a run's specific values, so no
# value can leak between runs through the parent process.
SWEEP_ENV_KEYS = (
    "FM_SWEEP_BUY_THRESHOLD", "FM_SWEEP_STRONG_THRESHOLD",
    "WEIGHT_FUNDAMENTAL", "WEIGHT_TECHNICAL", "WEIGHT_NEWS",
    "MAX_BUYS_PER_DAY",
    "TRAIL_STOP_PCT", "TRAIL_STOP_ACTIVATE",
    "EXIT_CHANDELIER", "CHAN_ATR_MULT", "CHAN_MIN_GAIN",
    "REGIME_TREND_GATE", "RANK_CONCENTRATION", "RANK_MIN_MARGIN",
    "TECH_MOMENTUM_V2",
)


# ─────────────────────────── pure helpers ───────────────────────────

def default_decision(final_score: float, risk_on: bool = False) -> str:
    """Bit-faithful copy of signals.engine.get_decision (2026-08 live code).

    Kept here so the patched variant can be tested without importing the
    engine (which pulls Mongo/alpaca deps at import time).
    """
    strong_buy_bar = 0.60 if risk_on else 0.70
    buy_bar = 0.25 if risk_on else 0.35
    if final_score >= strong_buy_bar:
        return "STRONG_BUY"
    if final_score >= buy_bar:
        return "BUY"
    if final_score <= -0.70:
        return "STRONG_SELL"
    if final_score <= -0.35:
        return "SELL"
    return "HOLD"


def make_threshold_decision(
    buy: float, strong: float,
) -> Callable[[float, bool], str]:
    """Parameterized decision function preserving the original structure.

    Keeps the live code's risk-on offset (-0.10 on both buy-side bars) and the
    FIXED sell bars (-0.35/-0.70) — only the buy-side bars are calibrated.
    """
    assert strong >= buy, f"strong bar {strong} must be >= buy bar {buy}"

    def _decide(final_score: float, risk_on: bool = False) -> str:
        offset = -0.10 if risk_on else 0.0
        strong_buy_bar = strong + offset
        buy_bar = buy + offset
        if final_score >= strong_buy_bar:
            return "STRONG_BUY"
        if final_score >= buy_bar:
            return "BUY"
        if final_score <= -0.70:
            return "STRONG_SELL"
        if final_score <= -0.35:
            return "SELL"
        return "HOLD"

    return _decide


def make_order_type(strong: float) -> Callable[[float, bool], str]:
    """Build market/limit routing from the parameterized strong-buy bar.

    ``signals.engine.get_order_type`` uses the strong bar for both positive
    and negative scores (via ``abs``), and lowers it by 0.10 in risk-on
    regimes.  Keep that behavior while binding the sweep's STRONG value so a
    STRONG_BUY decision is always routed as a market order.
    """
    assert strong >= 0, f"strong bar {strong} must be non-negative"

    def _order_type(final_score: float, risk_on: bool = False) -> str:
        bar = strong - 0.10 if risk_on else strong
        return "market" if abs(final_score) >= bar else "limit"

    return _order_type


def sharpe_ratio(eqs: list[float]) -> Optional[float]:
    """Annualized Sharpe (rf=0, 252d) — identical formula to the M2 exporter."""
    rets = [(eqs[i] / eqs[i - 1] - 1) for i in range(1, len(eqs)) if eqs[i - 1] > 0]
    if len(rets) < 5:
        return None
    m = sum(rets) / len(rets)
    v = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    sd = v ** 0.5
    return round(m / sd * (252 ** 0.5), 3) if sd > 0 else None


def drawdown_series(eqs: list[float]) -> list[float]:
    peak, out = eqs[0], []
    for e in eqs:
        peak = max(peak, e)
        out.append(round(e / peak - 1, 6) if peak > 0 else 0.0)
    return out


def profit_factor(pnls: list[float]) -> Optional[float]:
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gp, gl = sum(wins), abs(sum(losses))
    return round(gp / gl, 3) if gl > 0 else None


def build_child_env(base_env: dict, run_env: dict) -> dict:
    """Compose a child process environment for one sweep run.

    Strips every SWEEP_ENV_KEYS member from the inherited environment first
    (no cross-run leakage), applies the run's values, then forces the two
    safety flags. Raises if a run ever targets the default DB or omits the
    debate-skip flag — this is the VAL-CALF-001/002 guardrail.
    """
    env = {k: v for k, v in base_env.items() if k not in SWEEP_ENV_KEYS}
    env.update({k: str(v) for k, v in run_env.items()})
    mdb = env.get("MONGO_DB")
    if not mdb or mdb == DEFAULT_DB:
        raise ValueError(f"refusing to build child env: MONGO_DB={mdb!r}")
    env["BACKTEST_SKIP_DEBATE"] = "1"
    return env


# ─────────────────────── child: single run ───────────────────────

def _wipe_and_seed(scratch_db: str, seed_db: str) -> None:
    import db.mongo as mongo_mod
    from db.mongo import get_collection

    assert scratch_db != DEFAULT_DB, "scratch assertion failed"
    for c in STATE_COLS:
        col = get_collection(c)
        n = col.count_documents({})
        if n:
            print(f"SCRATCH_WIPE {c}: {n} docs", flush=True)
        col.delete_many({})
    print(f"state collections wiped on {scratch_db}", flush=True)

    # Seed caches from the M2 baseline scratch DB (read-only on the source).
    # NOTE: read mongo_mod._client at USE time — importing the name earlier
    # binds None (the client singleton is lazy; see memory gotcha).
    src = mongo_mod._client[seed_db]  # client is live here (get_collection above)
    for c in SEED_COLS:
        target = get_collection(c)
        target.delete_many({})
        docs = list(src[c].find({}))
        if docs:
            target.insert_many(docs)
        print(f"SEEDED {c}: {len(docs)} docs from {seed_db}", flush=True)


def _wrap_thresholds(engine_mod) -> dict:
    """Wrap decision bars and order routing for FM_SWEEP_* env vars."""
    buy_raw = os.getenv("FM_SWEEP_BUY_THRESHOLD")
    strong_raw = os.getenv("FM_SWEEP_STRONG_THRESHOLD")
    buy = float(buy_raw) if buy_raw is not None else None
    strong = float(strong_raw) if strong_raw is not None else None
    if buy is None and strong is None:
        return {}
    buy = 0.35 if buy is None else buy
    strong = 0.70 if strong is None else strong
    decider = make_threshold_decision(buy, strong)
    engine_mod.get_decision = decider
    engine_mod.buy_threshold = (
        lambda risk_on=False: (buy - 0.10) if risk_on else buy
    )
    engine_mod.get_order_type = make_order_type(strong)
    print(
        f"FM_SWEEP threshold override ACTIVE: BUY={buy} STRONG={strong} "
        f"(sell bars fixed -0.35/-0.70; order routing + risk-on offset -0.10 preserved)",
        flush=True,
    )
    return {"buy_threshold": buy, "strong_threshold": strong}


def _collect_metrics(window_start: str, window_end: str) -> dict:
    """Recompute headline + trade metrics from the scratch DB (M2 formulas)."""
    from datetime import datetime, timezone
    from db.mongo import get_collection

    curve = list(get_collection("bt_equity_curve").find({}).sort("date", 1))
    if not curve:
        raise RuntimeError("no equity curve produced")

    def iso(dt):
        if isinstance(dt, datetime):
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
        return str(dt)[:10]

    dates = [iso(c["date"]) for c in curve]
    eqs = [float(c["equity"]) for c in curve]
    cash = [float(c.get("cash", 0)) for c in curve]

    dd = drawdown_series(eqs)
    maxdd = min(dd)
    trough_i = dd.index(maxdd)
    peak_i = eqs.index(max(eqs[:trough_i + 1]))
    total_ret = round((eqs[-1] / eqs[0] - 1) * 100, 2)
    years = (datetime.fromisoformat(dates[-1]) - datetime.fromisoformat(dates[0])).days / 365.25
    cagr = round(((eqs[-1] / eqs[0]) ** (1 / years) - 1) * 100, 2) if years > 0 and eqs[0] > 0 else None

    # Closed-trade reconstruction (FIFO lots) — same method as the M2 exporter.
    def sym(o):
        return o.get("ticker") or o.get("symbol")

    buys = list(get_collection("orders").find({"side": "buy"}))
    sells = list(get_collection("orders").find({"side": "sell"}))
    buy_pool: dict[str, list] = {}
    for o in sorted(buys, key=lambda x: x.get("createdAt") or datetime.min.replace(tzinfo=timezone.utc)):
        if o.get("status") == "filled" and o.get("filled_avg_price"):
            q = float(o.get("filled_shares") or o.get("shares") or 0)
            buy_pool.setdefault(sym(o), []).append([o, q])
    closed = []
    for s in sorted(sells, key=lambda x: x.get("createdAt") or datetime.min.replace(tzinfo=timezone.utc)):
        if s.get("status") != "filled":
            continue
        pool = buy_pool.get(sym(s)) or []
        if not pool:
            continue
        b, rem_b = pool[0]
        qty_s = float(s.get("filled_shares") or s.get("shares") or 0)
        qty = min(qty_s, rem_b)
        pnl = (float(s["filled_avg_price"]) - float(b["filled_avg_price"])) * qty
        rem_b -= qty
        if rem_b > 1e-9:
            pool[0][1] = rem_b
        else:
            pool.pop(0)
        closed.append({
            "ticker": sym(s),
            "pnl": round(pnl, 2),
            "entry_date": iso(b.get("createdAt")),
            "exit_date": iso(s.get("createdAt") or s.get("updatedAt")),
            "exit_reason": s.get("decision", "?"),
        })
    pnls = [c["pnl"] for c in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    exit_mix: dict[str, int] = {}
    for c in closed:
        exit_mix[c["exit_reason"]] = exit_mix.get(c["exit_reason"], 0) + 1

    daylogs = list(get_collection("bt_daylog").find({}).sort("day_index", 1))
    deploy_pct = [
        round(100 * (e - c) / e, 2) if e > 0 else 0 for e, c in zip(eqs, cash)
    ]
    monthly: dict[str, float] = {}
    for i in range(1, len(eqs)):
        mk = dates[i][:7]
        monthly[mk] = round(monthly.get(mk, 0) + (eqs[i] - eqs[i - 1]), 2)

    return {
        "window": {"start": window_start, "end": window_end},
        "trading_days": len(eqs),
        "first_date": dates[0],
        "last_date": dates[-1],
        "initial_equity": eqs[0],
        "final_equity": round(eqs[-1], 2),
        "total_return_pct": total_ret,
        "cagr_pct": cagr,
        "sharpe": sharpe_ratio(eqs),
        "max_drawdown_pct": round(maxdd * 100, 2),
        "max_dd_window": {"peak_date": dates[peak_i], "trough_date": dates[trough_i]},
        "avg_deployed_pct": round(sum(deploy_pct) / len(deploy_pct), 1),
        "profit_factor": profit_factor(pnls),
        "win_rate_pct": round(100 * len(wins) / len(closed), 2) if closed else None,
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "net_realized_usd": round(sum(pnls), 2),
        "expectancy_per_trade_usd": round(sum(pnls) / len(closed), 2) if closed else None,
        "exit_mix": exit_mix,
        "open_positions_at_end": sum(1 for pool in buy_pool.values() for _, r in pool if r > 1e-9),
        "buy_orders": len(buys),
        "sell_orders": len(sells),
        "days_with_error": sum(1 for d in daylogs if d.get("error")),
        "monthly_net_pnl_usd": monthly,
        "closed_trades_full": closed,
        "equity_series": {"dates": dates, "equity": [round(e, 2) for e in eqs]},
    }


def run_one(run_id: str, out_json: str,
            window_start: str = WINDOW_START_DEFAULT,
            window_end: str = WINDOW_END_DEFAULT) -> dict:
    """Execute exactly one sweep config in THIS (fresh) process."""
    from datetime import datetime, timezone

    scratch_db = os.getenv("MONGO_DB")
    if not scratch_db or scratch_db == DEFAULT_DB:
        raise SystemExit(
            f"REFUSING TO RUN: MONGO_DB={scratch_db!r} — sweeps require an "
            f"isolated scratch DB (never {DEFAULT_DB})"
        )
    if os.getenv("BACKTEST_SKIP_DEBATE", "").lower() not in ("1", "true", "yes"):
        raise SystemExit("REFUSING TO RUN: BACKTEST_SKIP_DEBATE=1 required (sweeps are fast-mode)")

    from db.log_setup import setup_logging
    setup_logging()
    print(f"RUN_ONE {run_id} scratch={scratch_db} "
          f"window={window_start}..{window_end}", flush=True)

    seed_db = os.getenv("FM_SWEEP_SEED_DB", "mission_fm_baseline")
    if seed_db == DEFAULT_DB:
        raise SystemExit("refusing to read seed caches from the default DB")
    _wipe_and_seed(scratch_db, seed_db)

    # Build bar store + install injection EXACTLY like harness.run does, then
    # import the pipeline modules so every binding picks up the patched refs
    # (news stub, sim client factory) and the env-set import-time flags.
    from datetime import datetime as _dt, timedelta, timezone as _tz
    from backtest.barstore import DailyBarStore
    from backtest import inject as inj
    from backtest import universe as U

    start = _dt.fromisoformat(window_start).replace(tzinfo=_tz.utc)
    end = _dt.fromisoformat(window_end).replace(tzinfo=_tz.utc)

    tickers = U.build_universe(min_mcap=10e9, top_n=120)
    bar_tickers = sorted(set(tickers) | {"SPY"})
    store = DailyBarStore()
    store.load(bar_tickers, start - timedelta(days=400), end, batch=50)

    inj.install(initial_equity=100_000.0, get_bar=store.get_bar, barstore=store)

    import signals.engine as eng
    thresholds = _wrap_thresholds(eng)

    import backtest.harness as harness
    summary = harness.run(start_date=window_start, end_date=window_end,
                          initial_equity=100_000.0, universe_size=120,
                          top_n_candidates=30, resume=False)

    metrics = _collect_metrics(window_start, window_end)
    metrics["harness_summary"] = {
        k: summary.get(k) for k in (
            "final_equity", "total_return_pct", "realized_pnl", "closed_trades",
            "open_positions", "win_rate", "days_run",
        )
    }
    result = {
        "run_id": run_id,
        "scratch_db": scratch_db,
        "threshold_override": thresholds,
        "env_effective": {
            k: os.getenv(k)
            for k in SWEEP_ENV_KEYS
            if os.getenv(k) is not None
        },
        **metrics,
    }
    with open(out_json, "w") as fh:
        json.dump(result, fh, indent=1)
    print(
        f"RUN_ONE_DONE {run_id}: ret={result['total_return_pct']}% "
        f"pf={result['profit_factor']} n={result['closed_trades']} "
        f"sharpe={result['sharpe']} maxdd={result['max_drawdown_pct']}%",
        flush=True,
    )
    return result


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-one", required=True, help="run id (metadata only)")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--window-start", default=WINDOW_START_DEFAULT)
    ap.add_argument("--window-end", default=WINDOW_END_DEFAULT)
    args = ap.parse_args(argv)
    run_one(args.run_one, args.out_json, args.window_start, args.window_end)
    return 0


if __name__ == "__main__":
    sys.exit(main())
