#!/usr/bin/env python3
"""Model + feature review report for forward testing.

Prints a periodic-review digest:
  - per-horizon usability / AUC / calibration (from the trained models)
  - permutation feature importance on the embargoed val set (top drivers)
  - the live DTE->model alignment (which model actually drives DTE 4-11 options)

Run after a retrain to see what changed, or monthly as a forward-test checkpoint.
Does NOT modify anything — read-only diagnostic.

Usage: .venv/bin/python scripts/feature_review.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import joblib
import pandas as pd
from sklearn.inspection import permutation_importance
from sklearn.metrics import roc_auc_score

from hsi.config import load_settings
from hsi.features import FEATURE_COLS, HORIZONS, build_features_multi
from hsi.model import _apply_platt, _time_split


def main() -> int:
    cfg = load_settings()["strategy"]
    data_cfg = load_settings()["data"]
    root = Path(__file__).resolve().parents[1]
    df = pd.read_parquet(root / data_cfg["hsi_history_path"])
    print("=" * 64)
    print("HSI Model + Feature Review")
    print("=" * 64)
    print(f"  history: {len(df)} rows ({df['date'].iloc[0]} -> {df['date'].iloc[-1]})")
    print(f"  target DTE window (live options): [{cfg['target_dte_min']},{cfg['target_dte_max']}]")
    print()

    print(f"{'Horizon':>8s}  {'usable':>7s}  {'val_n':>5s}  {'AUC':>6s}  {'acc':>5s}  {'trained':>10s}")
    print("-" * 56)
    usable_horizons = []
    for h in HORIZONS:
        mp = root / "data" / "models" / f"hsi_model_{h}d.joblib"
        if not mp.exists():
            print(f"  {h:>4d}d    {'-':>7s}  {'-':>5s}  {'-':>6s}  {'-':>5s}  {'(missing)':>10s}")
            continue
        b = joblib.load(mp)
        m = b.get("metrics", {})
        u = "yes" if m.get("usable") else "no"
        print(f"  {h:>4d}d    {u:>7s}  {str(m.get('val_n','-')):>5s}  "
              f"{(m.get('val_auc') or 0):.3f}  {str(round(m.get('val_acc',-1),3)) if m.get('val_acc') is not None else '-':>5s}  "
              f"{(b.get('trained_at','')[:10]):>10s}")
        if m.get("usable"):
            usable_horizons.append((h, b))

    print()
    print("DTE->model alignment (which model drives live DTE 4-11 options):")
    lo, hi = cfg["target_dte_min"], cfg["target_dte_max"]
    usable_h = [h for h, _ in usable_horizons]
    if usable_h:
        for dte in range(lo, hi + 1):
            if dte <= min(usable_h):
                drv = f"{min(usable_h)}d"
            elif dte >= max(usable_h):
                drv = f"{max(usable_h)}d (decay)"
            else:
                drv = "interp"
            marker = "  <-- drives live options" if dte == (lo + hi) // 2 else ""
            print(f"    DTE {dte:2d}: {drv}{marker}")
        best = max(usable_h)
        if best > hi:
            print(f"  NOTE: strongest model is {best}d (AUC highest) but options are "
                  f"<= {hi} DTE -> the best horizon is UNUSED live. Consider longer-DTE "
                  f"options OR improving short-horizon models.")
        elif best < lo:
            print(f"  NOTE: only short-horizon models usable; live DTE may extrapolate.")

    print()
    print("=" * 64)
    print("Permutation feature importance on embargoed val set (top 8 / horizon)")
    print("=" * 64)
    for h, bundle in usable_horizons:
        model = bundle["model"]
        cal = bundle.get("calibrator")
        feats = build_features_multi(df, horizons=[h])
        tcol = f"target_{h}d"
        feats = feats.dropna(subset=[tcol] + FEATURE_COLS).reset_index(drop=True)
        _, val = _time_split(feats, val_frac=0.2, embargo=h)
        if len(val) < 30 or val[tcol].nunique() < 2:
            print(f"\n  {h}d: val too small for importance, skipping")
            continue
        Xv, yv = val[FEATURE_COLS], val[tcol]

        def score(est, X, y):
            p = _apply_platt(est.predict_proba(X)[:, 1], cal)
            return roc_auc_score(y, p)

        try:
            r = permutation_importance(model, Xv, yv, scoring=score,
                                       n_repeats=10, random_state=42, n_jobs=-1)
        except Exception as e:
            print(f"\n  {h}d: importance failed ({e})")
            continue
        order = r.importances_mean.argsort()[::-1][:8]
        print(f"\n  Horizon {h}d (val_n={len(val)}, AUC={score(model, Xv, yv):.3f}):")
        for i in order:
            print(f"    {FEATURE_COLS[i]:<16s} {r.importances_mean[i]:+.4f} "
                  f"± {r.importances_std[i]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
