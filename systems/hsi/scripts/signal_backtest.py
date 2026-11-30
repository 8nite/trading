#!/usr/bin/env python3
"""Directional signal PnL backtest — non-overlapping + portfolio methods.

Two evaluation modes:
  1. NON-OVERLAPPING: enter one position, hold for horizon days, close, repeat.
     Clean win-rate / avg-return measurement without compounding artifacts.
  2. PORTFOLIO: daily mark-to-market with concurrent positions (1/horizon of
     capital each). Reports portfolio Sharpe, max DD, equity curve.

Both modes use expanding-window retraining (annual) with embargo.

Usage:
  .venv/bin/python scripts/signal_backtest.py [--horizon 7 10 28]
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "raw" / "hsi_history.parquet"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.features import FEATURE_COLS, build_features_multi
from hsi.model import MODEL_PARAMS



def generate_predictions(df_raw, horizon, retrain_every=252):
    """Expanding-window predictions with annual retrain. Returns DataFrame with
    date, prob_up, signal, fwd_return for every day in the test period."""
    tcol = f"target_{horizon}d"
    fwd_col = f"fwd_ret_{horizon}d"
    df = df_raw.copy()
    df[fwd_col] = df["close"].shift(-horizon) / df["close"] - 1
    feats = build_features_multi(df, horizons=[horizon])
    feats[fwd_col] = df[fwd_col].values[:len(feats)]
    feats = feats.dropna(subset=[fwd_col]).reset_index(drop=True)
    n = len(feats)

    start = int(n * 0.4)
    model = None
    rows = []
    for i in range(start, n):
        if model is None or (i - start) % retrain_every == 0:
            embargoed_end = max(0, i - horizon)
            y = feats.iloc[:embargoed_end][tcol]
            if len(y) < 100 or y.nunique() < 2:
                continue
            model = HistGradientBoostingClassifier(**MODEL_PARAMS, random_state=42)
            model.fit(feats.iloc[:embargoed_end][FEATURE_COLS], y)

        p = model.predict_proba(feats.iloc[i:i + 1][FEATURE_COLS])[0, 1]
        rows.append({
            "idx": i,
            "prob_up": p,
            "fwd_ret": feats.iloc[i][fwd_col],
            "actual_up": int(feats.iloc[i][tcol]),
        })
    return pd.DataFrame(rows)


def eval_non_overlapping(preds, horizon, threshold):
    """Non-overlapping: one trade at a time, hold for horizon, repeat."""
    signal = np.where(preds["prob_up"] > threshold, 1, -1)
    trade_ret = signal * preds["fwd_ret"].values

    # Take every `horizon`-th trade to avoid overlap
    trades = preds.iloc[::horizon].copy()
    sig = np.where(trades["prob_up"] > threshold, 1, -1)
    trades["signal"] = np.where(sig == 1, "CALL", "PUT")
    trades["trade_ret"] = sig * trades["fwd_ret"]
    trades["win"] = trades["trade_ret"] > 0
    return trades


def eval_portfolio(preds, horizon, threshold):
    """Portfolio: equal-weight overlay of `horizon`-day signals.

    Each day i, `horizon` overlapping positions are open (one from each of the
    last `horizon` days). Each position is sized at 1/horizon of capital.
    The daily portfolio return is the average of all open positions' daily P&L.

    Position opened on day i is closed at day i+horizon, so its total return
    is signal[i] * fwd_ret[i] (the forward return over `horizon` days).
    This total is spread evenly across its `horizon` active days.
    """
    df = preds.copy()
    signal = np.where(df["prob_up"] > threshold, 1, -1)

    # Total return per entry: signal * forward return
    trade_ret = signal * df["fwd_ret"].values

    # Spread each trade's total return evenly across its `horizon` active days.
    # Day j has contributions from all positions opened on days (j-horizon)..j
    # that are still open. Each contributes trade_ret[i] / horizon.
    n = len(df)
    daily_pnl = np.zeros(n)
    for i in range(max(0, n - horizon)):
        daily_contrib = trade_ret[i] / horizon
        for d in range(horizon):
            j = i + d
            if j < n:
                daily_pnl[j] += daily_contrib

    portfolio_daily = pd.Series(daily_pnl, index=df.index)
    return portfolio_daily


def report_trades(trades, horizon, threshold):
    n = len(trades)
    if n == 0:
        return None
    wr = trades["win"].mean()
    avg = trades["trade_ret"].mean()
    med = trades["trade_ret"].median()
    std = trades["trade_ret"].std()
    gains = trades.loc[trades["trade_ret"] > 0, "trade_ret"].sum()
    losses = abs(trades.loc[trades["trade_ret"] < 0, "trade_ret"].sum())
    pf = gains / losses if losses > 0 else float("inf")

    calls = trades[trades["signal"] == "CALL"]
    puts = trades[trades["signal"] == "PUT"]

    ann_factor = 252 / horizon
    sharpe = avg / std * np.sqrt(ann_factor) if std > 0 else 0

    print(f"  H={horizon:2d}d  thresh={threshold:.2f}  trades={n:>4d}  "
          f"win_rate={wr:.1%}  avg_ret={avg:+.3%}/trade  "
          f"sharpe={sharpe:.2f}  PF={pf:.2f}")
    if len(calls):
        print(f"       CALL: n={len(calls):>4d}  wr={calls['win'].mean():.1%}  "
              f"avg={calls['trade_ret'].mean():+.3%}")
    if len(puts):
        print(f"       PUT:  n={len(puts):>4d}  wr={puts['win'].mean():.1%}  "
              f"avg={puts['trade_ret'].mean():+.3%}")
    return {"horizon": horizon, "threshold": threshold, "n": n, "wr": wr,
            "avg": avg, "sharpe": sharpe, "pf": pf,
            "call_wr": calls["win"].mean() if len(calls) else 0,
            "put_wr": puts["win"].mean() if len(puts) else 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, nargs="+", default=[7, 10, 14, 28])
    ap.add_argument("--thresholds", type=float, nargs="+", default=[0.45, 0.50, 0.55])
    args = ap.parse_args()

    df_raw = pd.read_parquet(DATA)
    print("=" * 72)
    print("HSI Directional Signal Backtest (non-overlapping)")
    print("=" * 72)
    print(f"  Data: {len(df_raw)} rows ({df_raw['date'].iloc[0]} -> {df_raw['date'].iloc[-1]})")
    print(f"  Features: {len(FEATURE_COLS)}  |  Annual retrain  |  Expanding window")
    print(f"  Non-overlapping: enter, hold H days, close, repeat.")
    print()

    # B&H benchmark (non-overlapping, same period)
    bench_start = int(len(df_raw) * 0.4)
    bench = df_raw["close"].iloc[-1] / df_raw["close"].iloc[bench_start] - 1
    yrs = (len(df_raw) - bench_start) / 252
    print(f"  Buy & Hold: {bench:+.1%} over {yrs:.1f}y ({(1+bench)**(1/yrs)-1:+.1%}/yr)")
    print()

    all_results = []
    for hz in args.horizon:
        preds = generate_predictions(df_raw, hz)
        print(f"  Horizon {hz}d: {len(preds)} prediction days")
        for thresh in args.thresholds:
            trades = eval_non_overlapping(preds, hz, thresh)
            r = report_trades(trades, hz, thresh)
            if r:
                all_results.append(r)
        print()

    print("=" * 72)
    print("Summary (sorted by Sharpe)")
    print("=" * 72)
    print(f"  {'H':>4s}  {'thr':>5s}  {'n':>5s}  {'win%':>5s}  "
          f"{'avg/trade':>10s}  {'sharpe':>7s}  {'PF':>5s}  "
          f"{'CALL wr':>7s}  {'PUT wr':>7s}")
    print(f"  {'-'*68}")
    for r in sorted(all_results, key=lambda x: -x["sharpe"]):
        print(f"  {r['horizon']:>3d}d  {r['threshold']:>5.2f}  {r['n']:>5d}  "
              f"{r['wr']:>4.0%}  {r['avg']:>+9.3%}  {r['sharpe']:>7.2f}  "
              f"{r['pf']:>5.2f}  {r['call_wr']:>6.0%}  {r['put_wr']:>6.0%}")


if __name__ == "__main__":
    main()
