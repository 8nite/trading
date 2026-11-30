#!/usr/bin/env python3
"""HSI model experimentation harness.

Standalone — reads the parquet, builds configurable feature sets, runs
walk-forward CV with embargo, and judges AUC per horizon. No hsi-package imports
(fast, no gateway deps). Supports hyperparameter overrides and baselines.

Usage:
  .venv/bin/python scripts/experiment.py [options]

Options:
  --groups base,mom,meanrev,volreg,season   feature groups to include
  --horizons 3,7,14,28
  --folds 5
  --model hgb|logreg                         model class
  --grid                                     hyperparameter grid search mode
"""
from __future__ import annotations

import argparse
import sys
import warnings
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "raw" / "hsi_history.parquet"
HORIZONS = [3, 7, 14, 28]

# ── Feature builders ──────────────────────────────────────────────────

def _rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _macd(close, fast=12, slow=26, sig=9):
    ef = close.ewm(span=fast, adjust=False).mean()
    es = close.ewm(span=slow, adjust=False).mean()
    macd = ef - es
    signal = macd.ewm(span=sig, adjust=False).mean()
    return macd, signal, macd - signal


def build_all_features(df):
    """Build ALL candidate features. Returns df with feature columns + targets."""
    df = df.copy().sort_values("date").reset_index(drop=True)
    c, h, l = df["close"], df["high"], df["low"]
    r1 = c.pct_change()

    feats = pd.DataFrame(index=df.index)

    # ── BASE (current production) ──
    for w in (1, 3, 5, 10, 20):
        feats[f"ret_{w}d"] = c.pct_change(w)
    for w in (5, 20, 60):
        feats[f"vol_{w}d"] = r1.rolling(w).std()
    feats["rsi_14"] = _rsi(c, 14)
    macd, sig, hist = _macd(c)
    feats["macd"] = macd
    feats["macd_signal"] = sig
    feats["macd_hist"] = hist
    m20 = c.rolling(20).mean()
    s20 = c.rolling(20).std()
    feats["bb_pct"] = (c - m20) / (2 * s20)
    for w in (5, 10, 20, 60):
        feats[f"ma{w}_dist"] = (c - c.rolling(w).mean()) / c
    feats["vol_ratio_5_20"] = (
        df["turnover"] / df["turnover"].rolling(20).mean()
    ).replace([np.inf, -np.inf, 0], np.nan).fillna(1.0)
    feats["hi_20"] = h.rolling(20).max().shift(1)
    feats["lo_20"] = l.rolling(20).min().shift(1)
    feats["dist_hi_20"] = (c - feats["hi_20"]) / feats["hi_20"]
    feats["dist_lo_20"] = (c - feats["lo_20"]) / feats["lo_20"]
    d = pd.to_datetime(df["date"])
    feats["dow"] = d.dt.dayofweek
    feats["month"] = d.dt.month

    # ── MOM (extended momentum) ──
    feats["ret_2d"] = c.pct_change(2)
    feats["ret_60d"] = c.pct_change(60)
    feats["ret_120d"] = c.pct_change(120)
    # momentum agreement: fraction of windows [1,3,5,10,20] that are positive
    ret_wins = [c.pct_change(w) for w in (1, 3, 5, 10, 20)]
    feats["mom_agree"] = sum((r > 0).astype(float) for r in ret_wins) / 5.0
    # trend slope: linear regression slope of last 20 closes (annualized)
    feats["trend_slope_20"] = c.rolling(20).apply(
        lambda x: np.polyfit(range(len(x)), x, 1)[0] / x.mean() if len(x) == 20 else np.nan,
        raw=True)
    feats["trend_slope_60"] = c.rolling(60).apply(
        lambda x: np.polyfit(range(len(x)), x, 1)[0] / x.mean() if len(x) == 60 else np.nan,
        raw=True)

    # ── MEANREV (mean-reversion signals) ──
    feats["rsi_7"] = _rsi(c, 7)
    feats["rsi_28"] = _rsi(c, 28)
    # price z-score vs 60d mean (how stretched)
    m60 = c.rolling(60).mean()
    s60 = c.rolling(60).std()
    feats["zscore_60"] = (c - m60) / s60
    feats["zscore_20"] = (c - m20) / s20
    # Bollinger band width (vol regime proxy)
    feats["bb_width"] = (4 * s20) / m20
    # distance from 120d MA (long-term trend context)
    feats["ma120_dist"] = (c - c.rolling(120).mean()) / c

    # ── VOLREG (volatility regime) ──
    feats["vol_120d"] = r1.rolling(120).std()
    # vol percentile: current 20d vol rank vs trailing 1y (0-1)
    feats["vol_pctile"] = feats["vol_20d"].rolling(252).rank(pct=True)
    # ATR (average true range) normalized
    tr = pd.concat([(h - l), (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    feats["atr_14"] = tr.rolling(14).mean() / c
    # vol-of-vol: std of daily vol changes
    feats["vol_of_vol"] = feats["vol_20d"].pct_change().rolling(20).std()

    # ── SEASON (calendar effects) ──
    dom = d.dt.day
    # turn-of-month: last 4 trading days + first 3 of next month
    feats["tom"] = ((dom <= 3) | (dom >= 25)).astype(float)
    feats["quarter_end"] = (d.dt.month.isin([3, 6, 9, 12]) & (dom >= 25)).astype(float)
    feats["dom"] = dom  # day of month (raw)

    # ── Targets ──
    for hz in HORIZONS:
        fwd = c.shift(-hz) / c - 1
        feats[f"target_{hz}d"] = (fwd > 0).astype(int)

    feats["date"] = df["date"]
    return feats


GROUPS = {
    "base": [f for f in [
        "ret_1d", "ret_3d", "ret_5d", "ret_10d", "ret_20d",
        "vol_5d", "vol_20d", "vol_60d",
        "rsi_14", "macd", "macd_signal", "macd_hist", "bb_pct",
        "ma5_dist", "ma10_dist", "ma20_dist", "ma60_dist",
        "vol_ratio_5_20", "hi_20", "lo_20", "dist_hi_20", "dist_lo_20",
        "dow", "month",
    ]],
    "mom": ["ret_2d", "ret_60d", "ret_120d", "mom_agree", "trend_slope_20", "trend_slope_60"],
    "meanrev": ["rsi_7", "rsi_28", "zscore_60", "zscore_20", "bb_width", "ma120_dist"],
    "volreg": ["vol_120d", "vol_pctile", "atr_14", "vol_of_vol"],
    "season": ["tom", "quarter_end", "dom"],
}


def get_feature_cols(groups: list[str]) -> list[str]:
    cols = []
    for g in groups:
        cols.extend(GROUPS[g])
    return cols


# ── Walk-forward CV with embargo ──────────────────────────────────────

def walk_forward(X, y, horizon, model_class, params, n_folds=5):
    n = len(X)
    fold_size = n // (n_folds + 1)
    embargo = horizon
    aucs = []
    accs = []
    for i in range(n_folds):
        train_end = fold_size * (i + 2)
        val_start = train_end
        val_end = min(train_end + fold_size, n)
        if val_end - val_start < 10:
            break
        tr_end = max(0, train_end - embargo)
        Xtr, ytr = X.iloc[:tr_end], y.iloc[:tr_end]
        Xva, yva = X.iloc[val_start:val_end], y.iloc[val_start:val_end]
        if ytr.nunique() < 2 or yva.nunique() < 2:
            continue
        if model_class == "hgb":
            m = HistGradientBoostingClassifier(**params, random_state=42)
        else:
            m = LogisticRegression(**params, max_iter=2000)
        m.fit(Xtr, ytr)
        p = m.predict_proba(Xva)[:, 1]
        aucs.append(roc_auc_score(yva, p))
        accs.append(float(np.mean((p > 0.5).astype(int) == yva.values)))
    return {"auc_mean": np.mean(aucs) if aucs else None,
            "auc_std": np.std(aucs) if aucs else None,
            "acc_mean": np.mean(accs) if accs else None,
            "n_folds": len(aucs),
            "n_val": fold_size * len(aucs)}


def baseline_auc(y, horizon):
    """Base-rate: what AUC do you get predicting all-same (always up)?"""
    pos_rate = y.mean()
    return pos_rate  # if always predict 0.5+epsilon, AUC = 0.5 for constant predictor


# ── Hyperparameter grid ───────────────────────────────────────────────

HGB_GRID = {
    "h": [3, 7, 14, 28],
    "max_iter": [200, 300, 500],
    "learning_rate": [0.03, 0.05, 0.08],
    "max_depth": [3, 4, 5, None],
    "l2_regularization": [0.1, 0.5, 1.0],
    "min_samples_leaf": [10, 20, 40],
}


def run_single(args):
    df_raw = pd.read_parquet(DATA)
    feats = build_all_features(df_raw)
    groups = args.groups.split(",")
    feat_cols = get_feature_cols(groups)
    horizons = [int(h) for h in args.horizons.split(",")]

    print(f"\n{'='*72}")
    print(f"HSI Experiment | groups={groups} | model={args.model} | folds={args.folds}")
    print(f"{'='*72}")
    print(f"  Data: {len(df_raw)} rows ({feats['date'].iloc[0]} -> {feats['date'].iloc[-1]})")
    print(f"  Features ({len(feat_cols)}): {feat_cols}\n")

    if args.model == "hgb":
        params = dict(max_iter=300, learning_rate=0.05, max_depth=4, l2_regularization=0.1)
    else:
        params = dict(C=1.0)

    print(f"  {'Horizon':>8s}  {'AUC':>14s}  {'acc':>6s}  {'folds':>5s}  {'verdict':>10s}")
    print(f"  {'-'*56}")
    for hz in horizons:
        tcol = f"target_{hz}d"
        sub = feats.dropna(subset=[tcol] + feat_cols).reset_index(drop=True)
        X, y = sub[feat_cols], sub[tcol]
        r = walk_forward(X, y, hz, args.model, params, args.folds)
        if r["auc_mean"] is None:
            print(f"  {hz:>6d}d  {'FAIL':>14s}")
            continue
        auc_s = f"{r['auc_mean']:.3f}±{r['auc_std']:.3f}"
        v = ("usable" if r["auc_mean"] >= 0.55
             else "marginal" if r["auc_mean"] >= 0.50 else "unusable")
        print(f"  {hz:>6d}d  {auc_s:>14s}  {r['acc_mean']:.3f}  {r['n_folds']:>5d}  {v:>10s}")

    # base rate
    print(f"\n  Base rates (P(up)) per horizon:")
    for hz in horizons:
        tcol = f"target_{hz}d"
        sub = feats.dropna(subset=[tcol] + feat_cols)
        print(f"    {hz:2d}d: {sub[tcol].mean():.1%}  (n={len(sub)})")


def run_grid(args):
    """Grid search: for each horizon, find best HGB params by walk-forward AUC."""
    df_raw = pd.read_parquet(DATA)
    feats = build_all_features(df_raw)
    groups = args.groups.split(",")
    feat_cols = get_feature_cols(groups)
    horizons = [3, 7, 14, 28]

    print(f"\n{'='*72}")
    print(f"Grid Search | groups={groups} | folds={args.folds}")
    print(f"{'='*72}\n")

    # Focused grid (kept reasonable for runtime): lr × depth × l2 × leaf × iter
    coarse = list(product(
        [0.03, 0.05, 0.1],        # learning_rate
        [3, 4, 6],                # max_depth
        [0.0, 0.5, 2.0],          # l2_regularization
        [20, 50],                 # min_samples_leaf
        [300, 500],               # max_iter
    ))
    print(f"  Grid size: {len(coarse)} combos × {len(horizons)} horizons\n")

    for hz in horizons:
        tcol = f"target_{hz}d"
        sub = feats.dropna(subset=[tcol] + feat_cols).reset_index(drop=True)
        X, y = sub[feat_cols], sub[tcol]
        best = {"auc": 0, "params": None}
        results = []
        for lr, md, l2, msl, mi in coarse:
            params = dict(max_iter=mi, learning_rate=lr, max_depth=md,
                          l2_regularization=l2, min_samples_leaf=msl)
            r = walk_forward(X, y, hz, "hgb", params, args.folds)
            if r["auc_mean"] is not None:
                results.append((r["auc_mean"], params))
                if r["auc_mean"] > best["auc"]:
                    best = {"auc": r["auc_mean"], "params": params,
                            "auc_std": r["auc_std"], "acc": r["acc_mean"]}
        results.sort(key=lambda t: -t[0])
        print(f"  Horizon {hz:2d}d  (n={len(sub)}):")
        print(f"    BEST: auc={best['auc']:.3f}±{best.get('auc_std',0):.3f}  "
              f"acc={best.get('acc',0):.3f}")
        print(f"      params: {best['params']}")
        print(f"    Top-5:")
        for auc, p in results[:5]:
            print(f"      {auc:.3f}  {p}")
        print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", default="base")
    ap.add_argument("--horizons", default="3,7,14,28")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--model", default="hgb", choices=["hgb", "logreg"])
    ap.add_argument("--grid", action="store_true", help="hyperparameter grid search")
    args = ap.parse_args()

    if args.grid:
        run_grid(args)
    else:
        run_single(args)


if __name__ == "__main__":
    main()
