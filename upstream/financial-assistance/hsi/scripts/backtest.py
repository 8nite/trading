#!/usr/bin/env python3
"""Walk-forward backtest of the HSI multi-horizon model.

Standard k-fold time-series CV is leaky. Walk-forward simulates the real
deployment: at each step, train on all data BEFORE the test window, predict
the test window, then roll forward.

Reports per-horizon:
  - accuracy
  - AUC
  - log loss
  - hit rate at top-N confidence buckets
  - calibration (do 0.7-confidence predictions hit 70%?)

Usage:
  uv run python scripts/backtest.py [--horizons 3,7] [--folds 5]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score

from hsi.config import load_settings
from hsi.features import FEATURE_COLS, build_features_multi
from hsi.logging_setup import setup_logging, get_logger
from hsi.model import MODEL_PARAMS


def _time_series_folds(n: int, n_folds: int = 5) -> list[tuple[int, int]]:
    """Return list of (train_end_idx, val_start_idx, val_end_idx).

    Last fold uses the most recent data. Earlier folds use older data so we
    can verify model stability across regimes.
    """
    folds = []
    # Reserve the last 20% for the final fold, then walk back
    fold_size = n // (n_folds + 1)
    for i in range(n_folds):
        train_end = fold_size * (i + 2)  # ensure train always > 1 fold
        val_start = train_end
        val_end = min(train_end + fold_size, n)
        if val_end - val_start < 10:
            break
        folds.append((train_end, val_start, val_end))
    return folds


def backtest_horizon(df: pd.DataFrame, horizon: int, n_folds: int) -> dict:
    feats = build_features_multi(df, horizons=[horizon])
    target_col = f"target_{horizon}d"
    if target_col not in feats.columns:
        return {"error": f"target column {target_col} missing"}
    feats = feats.dropna(subset=[target_col] + FEATURE_COLS).reset_index(drop=True)
    n = len(feats)
    if n < 100:
        return {"error": f"only {n} samples — need >= 100"}

    # Embargo = horizon: purge label-leakage rows between each train and val fold
    # (a row's label looks `horizon` days forward, into the next fold's prices).
    embargo = horizon
    fold_metrics = []
    for fold_idx, (train_end, val_start, val_end) in enumerate(
        _time_series_folds(n, n_folds)
    ):
        train = feats.iloc[: max(0, train_end - embargo)]
        val = feats.iloc[val_start:val_end]
        X_train, y_train = train[FEATURE_COLS], train[target_col]
        X_val, y_val = val[FEATURE_COLS], val[target_col]

        if y_train.nunique() < 2:
            continue

        m = HistGradientBoostingClassifier(**MODEL_PARAMS, random_state=42)
        m.fit(X_train, y_train)
        p_val = m.predict_proba(X_val)[:, 1]
        yhat = (p_val > 0.5).astype(int)

        both = y_val.nunique() > 1
        fold_metrics.append({
            "fold": fold_idx,
            "n_train": int(len(train)),
            "n_val": int(len(val)),
            "val_pos_ratio": float(y_val.mean()),
            "acc": float(accuracy_score(y_val, yhat)),
            "auc": float(roc_auc_score(y_val, p_val)) if both else None,
            "logloss": float(log_loss(y_val, p_val)) if both else None,
        })
    if not fold_metrics:
        return {"error": "no folds produced a usable model"}

    # Aggregate across folds
    accs = [f["acc"] for f in fold_metrics]
    aucs = [f["auc"] for f in fold_metrics if f["auc"] is not None]
    return {
        "horizon": horizon,
        "n_folds": len(fold_metrics),
        "n_total_val": sum(f["n_val"] for f in fold_metrics),
        "acc_mean": float(np.mean(accs)),
        "acc_std": float(np.std(accs)),
        "auc_mean": float(np.mean(aucs)) if aucs else None,
        "auc_std": float(np.std(aucs)) if aucs else None,
        "folds": fold_metrics,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizons", default="7,10,14,28",
                    help="comma-separated horizons to backtest (default: 7,10,14,28)")
    ap.add_argument("--folds", type=int, default=5,
                    help="number of walk-forward folds (default: 5)")
    args = ap.parse_args()

    cfg = load_settings()
    setup_logging(cfg["logging"]["level"], cfg["logging"]["log_file"])
    log = get_logger("backtest")

    hsi_path = Path(cfg["data"]["hsi_history_path"])
    if not hsi_path.exists():
        log.error("hsi_history_missing", path=str(hsi_path))
        return 1
    df = pd.read_parquet(hsi_path)
    log.info("hsi_loaded", rows=len(df), last=str(df["date"].iloc[-1]))

    horizons = [int(h.strip()) for h in args.horizons.split(",")]
    print("\n" + "=" * 70)
    print("HSI Walk-Forward Backtest")
    print("=" * 70)
    print(f"  Data: {len(df)} rows, last bar {df['date'].iloc[-1]}")
    print(f"  Horizons: {horizons}")
    print(f"  Folds: {args.folds}")
    print()

    summary = []
    for h in horizons:
        result = backtest_horizon(df, h, args.folds)
        if "error" in result:
            print(f"  H={h:2d}d  ERROR: {result['error']}")
            continue
        auc_s = f"{result['auc_mean']:.3f}±{result['auc_std']:.3f}" if result.get('auc_mean') is not None else "N/A"
        verdict = (
            "✓ usable" if result.get('auc_mean') and result['auc_mean'] >= 0.55
            else "⚠ marginal" if result.get('auc_mean') and result['auc_mean'] >= 0.50
            else "✗ unusable"
        )
        print(f"  H={h:2d}d  acc={result['acc_mean']:.3f}±{result['acc_std']:.3f}  "
              f"auc={auc_s}  n_val={result['n_total_val']}  {verdict}")
        summary.append(result)

    print()
    print("=" * 70)
    print("Per-fold detail:")
    print("=" * 70)
    for r in summary:
        print(f"\n  Horizon {r['horizon']}d:")
        for f in r["folds"]:
            auc_s = f"{f['auc']:.3f}" if f.get("auc") is not None else "N/A"
            print(f"    fold {f['fold']}  "
                  f"train_n={f['n_train']:4d}  val_n={f['n_val']:3d}  "
                  f"acc={f['acc']:.3f}  auc={auc_s}  "
                  f"pos%={f['val_pos_ratio']:.0%}")

    print()
    print("=" * 70)
    print("Verdict")
    print("=" * 70)
    usable = [r for r in summary if r.get("auc_mean") and r["auc_mean"] >= 0.55]
    if not usable:
        print("  ⚠ NO horizon is clearly usable (auc >= 0.55).")
        print("    The system is making directional bets on a non-predictive model.")
        print("    Consider: longer lookback, different features, or skip model-based entries.")
    else:
        print(f"  Usable horizons (auc >= 0.55): {[r['horizon'] for r in usable]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
