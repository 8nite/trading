#!/usr/bin/env python3
"""Rigorous calibrated backtest: expanding window + out-of-sample calibration.

Key difference from signal_backtest.py: Platt/Isotonic calibration is fit on
the first 50% of OUT-OF-SAMPLE predictions and evaluated on the remaining 50%.
This tests the model's actual edge with proper probability calibration.

Usage:
  .venv/bin/python scripts/calibrated_backtest.py [--horizon 7 10 14 28]
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "raw" / "hsi_history.parquet"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hsi.features import FEATURE_COLS, build_features_multi

PARAMS = dict(max_iter=300, learning_rate=0.05, max_depth=3,
              l2_regularization=0.5, min_samples_leaf=30, random_state=42)

EPS = 1e-4


def _logit(p):
    return np.log(np.clip(p, EPS, 1 - EPS) / (1 - np.clip(p, EPS, 1 - EPS)))


def fit_platt_scaler(raw_probs, y_true):
    lr = LogisticRegression(C=1e6, solver="lbfgs")
    lr.fit(_logit(raw_probs).reshape(-1, 1), y_true)
    return lr


def apply_platt(raw_probs, lr):
    return lr.predict_proba(_logit(raw_probs).reshape(-1, 1))[:, 1]


def fit_iso(raw_probs, y_true):
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    iso.fit(raw_probs, y_true)
    return iso


def generate_predictions(df_raw, horizon):
    """Expanding window: generates RAW probabilities for every day in test period."""
    fwd_col = f"fwd_ret_{horizon}d"
    tcol = f"target_{horizon}d"
    df = df_raw.copy()
    df[fwd_col] = df["close"].shift(-horizon) / df["close"] - 1
    feats = build_features_multi(df, horizons=[horizon])
    feats[fwd_col] = df.iloc[:len(feats)][fwd_col].values
    feats = feats.dropna(subset=[fwd_col]).reset_index(drop=True)
    n = len(feats)

    start = int(n * 0.4)
    model = None
    rows = []
    for i in range(start, n):
        if model is None or (i - start) % 252 == 0:
            embargoed_end = max(0, i - horizon)
            y = feats.iloc[:embargoed_end][tcol]
            if len(y) < 100 or y.nunique() < 2:
                continue
            model = HistGradientBoostingClassifier(**PARAMS)
            model.fit(feats.iloc[:embargoed_end][FEATURE_COLS], y)

        p = model.predict_proba(feats.iloc[i:i + 1][FEATURE_COLS])[0, 1]
        rows.append({
            "prob_raw": p,
            "fwd_ret": feats.iloc[i][fwd_col],
            "actual_up": int(feats.iloc[i][tcol]),
        })
    return pd.DataFrame(rows)


def evaluate(preds, horizon, threshold, col="prob_cal"):
    """Non-overlapping PnL evaluation. Skips signal=0 (HOLD zone)."""
    trades = preds.iloc[::horizon].copy()
    if "signal" not in trades.columns:
        # Binary: always CALL or PUT
        sig = np.where(trades[col] > threshold, 1, -1)
    else:
        sig = trades["signal"].values
    trades["trade_ret"] = sig * trades["fwd_ret"]
    trades["win"] = trades["trade_ret"] > 0

    active = trades[trades["signal"] != 0] if "signal" in trades.columns else trades
    n = len(active)
    if n == 0:
        return None
    wr = active["win"].mean()
    avg = active["trade_ret"].mean()
    std = active["trade_ret"].std()
    ann = 252 / horizon
    sharpe = avg / std * np.sqrt(ann) if std > 0 else 0
    calls = active[active.get("signal", sig) == 1]
    puts = active[active.get("signal", sig) == -1]
    return {
        "horizon": horizon, "n": n, "wr": wr, "avg": avg, "sharpe": sharpe,
        "call_n": len(calls),
        "call_wr": calls["win"].mean() if len(calls) else 0,
        "call_avg": calls["trade_ret"].mean() if len(calls) else 0,
        "put_n": len(puts),
        "put_wr": puts["win"].mean() if len(puts) else 0,
        "put_avg": puts["trade_ret"].mean() if len(puts) else 0,
    }


def print_results(results, title=""):
    if title:
        print(f"\n{'─'*90}")
        print(f"  {title}")
        print(f"{'─'*90}")
    print(f"  {'H':>3s}  {'Calib':>8s}  {'Thresh/Zone':>16s}  {'n':>5s}  "
          f"{'wr':>5s}  {'avg/trade':>10s}  {'sharpe':>7s}  "
          f"{'AUC':>6s}  {'CALL wr':>7s}  {'PUT wr':>7s}")
    print(f"  {'─'*80}")
    for r in sorted(results, key=lambda x: -x["sharpe"]):
        print(f"  {r['horizon']:>3d}d  {r.get('calib',''):>8s}  "
              f"{r.get('thresh',''):>16s}  {r['n']:>5d}  "
              f"{r['wr']:>4.0%}  {r['avg']:>+9.3%}  {r['sharpe']:>7.2f}  "
              f"{r.get('auc',0):>6.3f}  {r['call_wr']:>6.0%}  {r['put_wr']:>6.0%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, nargs="+", default=[7, 10, 14, 28])
    args = ap.parse_args()

    df_raw = pd.read_parquet(DATA)
    print("=" * 90)
    print("  HSI Calibrated Backtest — Out-of-Sample Platt/Isotonic Calibration")
    print("=" * 90)
    print(f"  Data: {len(df_raw)} rows  |  Features: {len(FEATURE_COLS)}")
    print(f"  Expanding window (40/60 split), annual retrain, embargo")
    print(f"  Calibration: fit on first 50% of OOS predictions, eval on last 50%")

    all_results = []

    for hz in args.horizon:
        print(f"\n{'─'*90}")
        print(f"  HORIZON {hz}d")
        print(f"{'─'*90}")

        preds = generate_predictions(df_raw, hz)
        n_preds = len(preds)
        print(f"  Generated {n_preds} out-of-sample predictions")

        # Split: first 50% for calibration fitting, last 50% for evaluation
        split = n_preds // 2
        calib_preds = preds.iloc[:split]
        eval_preds = preds.iloc[split:].copy()

        raw_auc = roc_auc_score(preds["actual_up"], preds["prob_raw"])

        # --- Raw (no calibration) ---
        for thresh in [0.45, 0.48, 0.50, 0.52, 0.55]:
            r = evaluate(preds, hz, thresh, "prob_raw")
            if r:
                r["calib"] = "raw"
                r["thresh"] = f"P>{thresh}"
                r["auc"] = raw_auc
                all_results.append(r)

        # --- Platt calibration ---
        try:
            lr = fit_platt_scaler(
                calib_preds["prob_raw"].values,
                calib_preds["actual_up"].values,
            )
            eval_preds["prob_platt"] = apply_platt(
                eval_preds["prob_raw"].values, lr
            )
            platt_auc = roc_auc_score(eval_preds["actual_up"], eval_preds["prob_platt"])

            for thresh in [0.45, 0.48, 0.50, 0.52, 0.55]:
                r = evaluate(eval_preds, hz, thresh, "prob_platt")
                if r:
                    r["calib"] = "platt"
                    r["thresh"] = f"P>{thresh}"
                    r["auc"] = platt_auc
                    all_results.append(r)

            # HOLD zone with Platt
            eval_preds["signal"] = np.where(
                eval_preds["prob_platt"] > 0.58, 1,
                np.where(eval_preds["prob_platt"] < 0.42, -1, 0))
            r = evaluate(eval_preds, hz, 0.50, "prob_platt")
            if r:
                r["calib"] = "platt"
                r["thresh"] = "HOLD[.42,.58]"
                r["auc"] = platt_auc
                all_results.append(r)
        except Exception as e:
            print(f"  Platt calibration failed: {e}")

        # --- Isotonic calibration ---
        try:
            iso = fit_iso(
                calib_preds["prob_raw"].values,
                calib_preds["actual_up"].values,
            )
            eval_preds["prob_iso"] = iso.transform(eval_preds["prob_raw"].values)
            iso_auc = roc_auc_score(eval_preds["actual_up"], eval_preds["prob_iso"])

            for thresh in [0.45, 0.48, 0.50, 0.52, 0.55]:
                r = evaluate(eval_preds, hz, thresh, "prob_iso")
                if r:
                    r["calib"] = "iso"
                    r["thresh"] = f"P>{thresh}"
                    r["auc"] = iso_auc
                    all_results.append(r)

            # HOLD zone with Isotonic
            eval_preds["signal"] = np.where(
                eval_preds["prob_iso"] > 0.58, 1,
                np.where(eval_preds["prob_iso"] < 0.42, -1, 0))
            r = evaluate(eval_preds, hz, 0.50, "prob_iso")
            if r:
                r["calib"] = "iso"
                r["thresh"] = "HOLD[.42,.58]"
                r["auc"] = iso_auc
                all_results.append(r)
        except Exception as e:
            print(f"  Isotonic calibration failed: {e}")

        # --- Raw HOLD zone ---
        eval_preds_raw = preds.iloc[split:].copy()
        eval_preds_raw["signal"] = np.where(
            eval_preds_raw["prob_raw"] > 0.58, 1,
            np.where(eval_preds_raw["prob_raw"] < 0.42, -1, 0))
        r = evaluate(eval_preds_raw, hz, 0.50, "prob_raw")
        if r:
            r["calib"] = "raw"
            r["thresh"] = "HOLD[.42,.58]"
            r["auc"] = roc_auc_score(eval_preds_raw["actual_up"], eval_preds_raw["prob_raw"])
            all_results.append(r)

    # ── Summary ──
    print()
    print("=" * 90)
    print("  RESULTS — Sorted by Sharpe")
    print("=" * 90)
    all_results.sort(key=lambda x: -x["sharpe"])
    print_results(all_results[:30])

    # Best per horizon
    print(f"\n{'─'*90}")
    print(f"  BEST PER HORIZON")
    print(f"{'─'*90}")
    for hz in sorted(set(r["horizon"] for r in all_results)):
        best = max((r for r in all_results if r["horizon"] == hz),
                   key=lambda x: x["sharpe"])
        print(f"  {hz}d: {best['calib']:>8s} {best['thresh']:>16s}  "
              f"Sharpe={best['sharpe']:.2f}  AUC={best['auc']:.3f}  "
              f"wr={best['wr']:.0%}  avg={best['avg']:+.3%}/trade  n={best['n']}")

    # Overall best
    best = all_results[0]
    print(f"\n  ★  Overall Best: {best['horizon']}d {best['calib']} {best['thresh']}")
    print(f"     Sharpe={best['sharpe']:.2f}  AUC={best['auc']:.3f}  "
          f"avg={best['avg']:+.3%}/trade  wr={best['wr']:.0%}  n={best['n']}")
    print(f"     CALL: n={best['call_n']} wr={best['call_wr']:.0%} avg={best['call_avg']:+.3%}")
    print(f"     PUT:  n={best['put_n']} wr={best['put_wr']:.0%} avg={best['put_avg']:+.3%}")


if __name__ == "__main__":
    main()
