#!/usr/bin/env python3
"""Model shootout: compare algorithms, targets, and calibrations by PnL.

Tests multiple model types, target definitions, and calibration methods.
Judged by non-overlapping directional PnL (Sharpe, avg_ret, win_rate).

Usage:
  .venv/bin/python scripts/model_shootout.py [--horizon 7] [--quick]
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.isotonic import IsotonicRegression

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "raw" / "hsi_history.parquet"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hsi.features import FEATURE_COLS, build_features_multi

PARAMS_HGB = dict(max_iter=300, learning_rate=0.05, max_depth=3,
                  l2_regularization=0.5, min_samples_leaf=30, random_state=42)


# ── Model builders ──────────────────────────────────────────────────────
def build_hgb():
    return HistGradientBoostingClassifier(**PARAMS_HGB)

def build_xgb_binary():
    import xgboost as xgb
    return xgb.XGBClassifier(n_estimators=300, learning_rate=0.05, max_depth=3,
                             reg_lambda=0.5, subsample=0.8, colsample_bytree=0.8,
                             eval_metric='logloss', random_state=42, verbosity=0)

def build_xgb_reg():
    import xgboost as xgb
    return xgb.XGBRegressor(n_estimators=300, learning_rate=0.05, max_depth=3,
                            reg_lambda=0.5, subsample=0.8, colsample_bytree=0.8,
                            random_state=42, verbosity=0)

def build_lgb_binary():
    import lightgbm as lgb
    return lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05, max_depth=3,
                              reg_lambda=0.5, subsample=0.8, colsample_bytree=0.8,
                              random_state=42, verbose=-1)

def build_lgb_reg():
    import lightgbm as lgb
    return lgb.LGBMRegressor(n_estimators=300, learning_rate=0.05, max_depth=3,
                             reg_lambda=0.5, subsample=0.8, colsample_bytree=0.8,
                             random_state=42, verbose=-1)

def build_rf():
    return RandomForestClassifier(n_estimators=300, max_depth=5, min_samples_leaf=30,
                                  random_state=42, n_jobs=-1)

def build_mlp():
    return MLPClassifier(hidden_layer_sizes=(64, 32), max_iter=500,
                         early_stopping=True, random_state=42)

def build_lr():
    return LogisticRegression(max_iter=500, random_state=42)


# ── Calibration wrappers ────────────────────────────────────────────────
def _fit_sigmoid(probs, y_true):
    """Fit sigmoid calibration (Platt scaling). Returns (A, B) params."""
    from sklearn.linear_model import LogisticRegression as LR
    lr = LR()
    lr.fit(probs.reshape(-1, 1), y_true)
    return lr

def _apply_sigmoid(lr, probs):
    return lr.predict_proba(probs.reshape(-1, 1))[:, 1]

def _fit_iso(probs, y_true):
    iso = IsotonicRegression(out_of_bounds='clip', y_min=0.0, y_max=1.0)
    iso.fit(probs, y_true)
    return iso

def _apply_iso(iso, probs):
    return iso.predict(probs)


# ── Expanding window prediction core ────────────────────────────────────
def generate_predictions(df_raw, horizon, build_model, target_col):
    """Expanding window with annual retrain. Returns DataFrame with prob/reg + fwd_ret."""
    fwd_col = f"fwd_ret_{horizon}d"
    df = df_raw.copy()
    df[fwd_col] = df["close"].shift(-horizon) / df["close"] - 1
    feats = build_features_multi(df, horizons=[horizon])
    # fwd_ret lives on df (not in build_features output), so align it
    feats[fwd_col] = df.iloc[:len(feats)][fwd_col].values
    # target_col is "target_{h}d" (already in feats from build_features_multi)
    # or "fwd_ret_{h}d" (regression target, same as fwd_col)
    if target_col not in feats.columns:
        # Regression: use fwd_ret as the training target
        feats[target_col] = feats[fwd_col].values
    feats = feats.dropna(subset=[fwd_col, target_col]).reset_index(drop=True)
    n = len(feats)

    start = int(n * 0.4)
    model = None
    rows = []
    for i in range(start, n):
        if model is None or (i - start) % 252 == 0:
            embargoed_end = max(0, i - horizon)
            train_y = feats.iloc[:embargoed_end][target_col]
            if len(train_y) < 100:
                continue
            model = build_model()
            model.fit(feats.iloc[:embargoed_end][FEATURE_COLS], train_y)

        X_row = feats.iloc[i:i + 1][FEATURE_COLS]
        fwd_ret = feats.iloc[i][fwd_col]
        actual_up = int(fwd_ret > 0)
        try:
            if hasattr(model, 'predict_proba'):
                p = model.predict_proba(X_row)[0, 1]
                rows.append({"prob_up": p, "fwd_ret": fwd_ret, "actual_up": actual_up})
            else:
                pred = model.predict(X_row)[0]
                rows.append({"pred_ret": pred, "fwd_ret": fwd_ret, "actual_up": actual_up})
        except Exception:
            continue
    return pd.DataFrame(rows)


def _compute_auc(preds):
    """Compute ROC AUC from binary predictions."""
    from sklearn.metrics import roc_auc_score
    if "prob_up" not in preds.columns or len(preds) < 50:
        return 0.0
    try:
        return roc_auc_score(preds["actual_up"], preds["prob_up"])
    except Exception:
        return 0.0
    # PnL evaluation —────
def eval_pnl(preds, horizon, direction_fn, label=""):
    """Evaluate PnL: non-overlapping trades. Skips signal=0 (HOLD) rows."""
    signal = direction_fn(preds)
    trades = preds.iloc[::horizon].copy()
    sig = signal.iloc[::horizon].values
    trades["signal"] = sig
    trades["trade_ret"] = sig * trades["fwd_ret"]
    trades["win"] = trades["trade_ret"] > 0
    # Drop HOLD rows (signal=0) before computing stats
    active = trades[trades["signal"] != 0]
    n = len(active)
    if n == 0:
        return None
    wr = active["win"].mean()
    avg = active["trade_ret"].mean()
    med = active["trade_ret"].median()
    std = active["trade_ret"].std()
    ann = 252 / horizon
    sharpe = avg / std * np.sqrt(ann) if std > 0 else 0
    pos = active[active["signal"] == 1]
    neg = active[active["signal"] == -1]
    return dict(horizon=horizon, n=n, wr=wr, avg=avg, med=med, sharpe=sharpe,
                ann=ann, pos_n=len(pos), pos_wr=pos["win"].mean() if len(pos) else 0,
                pos_avg=pos["trade_ret"].mean() if len(pos) else 0,
                neg_n=len(neg), neg_wr=neg["win"].mean() if len(neg) else 0,
                neg_avg=neg["trade_ret"].mean() if len(neg) else 0,
                label=label)


# ── Direction functions ─────────────────────────────────────────────────
def make_binary_direction(preds, threshold=0.5):
    """Standard binary: prob_up > threshold → CALL."""
    p = preds["prob_up"].values
    return pd.Series(np.where(p > threshold, 1, -1), index=preds.index)

def make_regression_direction(preds, buy_sigma=0.0, sell_sigma=0.0, vol_series=None):
    """Predicted return > threshold → CALL, < -threshold → PUT, else HOLD (0).

    With buy_sigma=0, every row gets a signal (sign of predicted return).
    With buy_sigma>0, trades only execute when |pred| exceeds sigma*vol.
    HOLD rows (signal=0) are filtered out during evaluation for Sharpe calc.
    """
    pred = preds["pred_ret"].values
    sig = np.zeros(len(pred))
    sigma = vol_series.values if vol_series is not None else np.full(len(pred), 0.015)
    for i in range(len(pred)):
        pos_thresh = buy_sigma * sigma[i]
        neg_thresh = sell_sigma * sigma[i]
        if pred[i] > pos_thresh:
            sig[i] = 1
        elif pred[i] < -neg_thresh:
            sig[i] = -1
        else:
            sig[i] = 0
    return pd.Series(sig, index=preds.index)


# ── Run one trial ───────────────────────────────────────────────────────
def run_trial(df_raw, horizon, name, build_model, target_col):
    """Run one model+target+calibration combo, return PnL results."""
    results = []
    is_reg = ("reg" in name.lower() or
              target_col.startswith("fwd_ret"))

    if is_reg:
        preds = generate_predictions(df_raw, horizon, build_model, target_col)
        if len(preds) == 0:
            return [], preds
        base_auc = _compute_auc(preds.assign(prob_up=np.where(preds["pred_ret"] > 0, 1.0, 0.0)))
        r1 = df_raw["close"].pct_change().dropna()
        vol = r1.rolling(60).std().dropna()
        vol_series = pd.Series(vol.values[-len(preds):], index=preds.index)
        # Regression also compute "pseudo-AUC": sign(pred_ret) vs actual_up
        base_auc = _compute_auc(preds.assign(prob_up=np.where(preds["pred_ret"] > 0, 1.0, 0.0)))
        # ... rest of regression eval ...
        for buy_sig in [0.0, 0.25, 0.5, 1.0]:
            direction = make_regression_direction(preds, buy_sig, buy_sig, vol_series)
            r = eval_pnl(preds, horizon, lambda p: direction, label=f"{name}|σ>{buy_sig}")
            if r:
                r["auc"] = base_auc
                results.append(r)
        return results, preds

    # Binary classifier path
    preds = generate_predictions(df_raw, horizon, build_model, target_col)
    if len(preds) == 0:
        return [], preds

    base_auc = _compute_auc(preds)
    prob = preds["prob_up"].values

    # Raw thresholds
    for thresh in [0.45, 0.50, 0.55, 0.58, 0.60, 0.65]:
        direction = lambda p, t=thresh: pd.Series(np.where(p["prob_up"] > t, 1, -1), index=p.index)
        r = eval_pnl(preds, horizon, direction, label=f"{name}|raw|P>{thresh}")
        if r:
            r["auc"] = base_auc
            results.append(r)

    # Out-of-sample calibration
    calib_split = len(preds) // 2
    if calib_split >= 100:
        calib_prob = prob[:calib_split]
        calib_true = (preds["fwd_ret"].values[:calib_split] > 0).astype(int)
        eval_prob = prob[calib_split:]
        eval_true = (preds["fwd_ret"].values[calib_split:] > 0).astype(int)

        eval_preds = preds.iloc[calib_split:].copy()
        eval_auc = _compute_auc(eval_preds)

        # Platt
        try:
            lr = _fit_sigmoid(calib_prob, calib_true)
            eval_preds["prob_up"] = _apply_sigmoid(lr, eval_prob)
            cal_auc = _compute_auc(eval_preds)
            for thresh in [0.45, 0.50, 0.55, 0.58, 0.60, 0.65]:
                direction = lambda p, t=thresh: pd.Series(np.where(p["prob_up"] > t, 1, -1), index=p.index)
                r = eval_pnl(eval_preds, horizon, direction,
                            label=f"{name}|platt|P>{thresh}")
                if r:
                    r["auc"] = eval_auc
                    r["cal_auc"] = cal_auc
                    results.append(r)
        except Exception:
            pass

        # Isotonic
        try:
            iso = _fit_iso(calib_prob, calib_true)
            eval_preds["prob_up"] = _apply_iso(iso, eval_prob)
            cal_auc = _compute_auc(eval_preds)
            for thresh in [0.45, 0.50, 0.55, 0.58, 0.60, 0.65]:
                direction = lambda p, t=thresh: pd.Series(np.where(p["prob_up"] > t, 1, -1), index=p.index)
                r = eval_pnl(eval_preds, horizon, direction,
                            label=f"{name}|iso|P>{thresh}")
                if r:
                    r["auc"] = eval_auc
                    r["cal_auc"] = cal_auc
                    results.append(r)
        except Exception:
            pass

    return results, preds


# ── Main ────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, nargs="+", default=[7])
    ap.add_argument("--quick", action="store_true", help="Only binary classifiers")
    args = ap.parse_args()

    df_raw = pd.read_parquet(DATA)
    print("=" * 78)
    print("HSI Model Shootout — Algo × Target × Calibration by PnL")
    print("=" * 78)
    print(f"  Data: {len(df_raw)} rows  |  Features: {len(FEATURE_COLS)}")
    print(f"  Expanding window (40/60 split), annual retrain, embargo")
    print(f"  Non-overlapping trades, H={args.horizon}d horizon")
    print()

    models = [
        ("HistGB-bin", build_hgb, "target_{h}d"),
        ("XGB-bin", build_xgb_binary, "target_{h}d"),
        ("LGB-bin", build_lgb_binary, "target_{h}d"),
        ("RF-bin", build_rf, "target_{h}d"),
    ]
    if not args.quick:
        models += [
            ("LR-bin", build_lr, "target_{h}d"),
            ("MLP-bin", build_mlp, "target_{h}d"),
            ("XGB-reg", build_xgb_reg, "fwd_ret_{h}d"),
            ("LGB-reg", build_lgb_reg, "fwd_ret_{h}d"),
        ]

    all_results = []
    for hz in args.horizon:
        print(f"{'─'*78}")
        print(f"  Horizon: {hz}d")
        print(f"{'─'*78}")
        for name, build_fn, tcol_temp in models:
            tcol = tcol_temp.format(h=hz)
            sys.stdout.write(f"  {name:12s} ... ")
            sys.stdout.flush()
            results, preds = run_trial(df_raw, hz, name, build_fn, tcol)
            all_results.extend(results)
            best = max(results, key=lambda x: x["sharpe"]) if results else {"sharpe": -999, "label": "N/A"}
            print(f"best Sharpe={best['sharpe']:.2f} ({best['label']})")

    # Sort by Sharpe, print top 20
    all_results.sort(key=lambda x: -x["sharpe"])
    print()
    print("=" * 78)
    print("TOP 20 by Sharpe (all horizons)")
    print("=" * 78)
    print(f"  {'rank':>4s}  {'H':>3s}  {'label':<40s}  {'n':>5s}  "
          f"{'wr':>5s}  {'avg/trade':>10s}  {'sharpe':>7s}  "
          f"{'pos_wr':>6s}  {'neg_wr':>6s}  {'AUC':>6s}")
    print(f"  {'─'*90}")
    for i, r in enumerate(all_results[:20]):
        auc_val = r.get("auc", "N/A")
        auc_str = f"{auc_val:.3f}" if isinstance(auc_val, float) else str(auc_val)
        print(f"  {i+1:>4d}  {r['horizon']:>3d}d  {r['label']:<40s}  {r['n']:>5d}  "
              f"{r['wr']:>4.0%}  {r['avg']:>+9.3%}  {r['sharpe']:>7.2f}  "
              f"{r['pos_wr']:>5.0%}  {r['neg_wr']:>5.0%}  {auc_str:>6s}")

    # Best overall
    if all_results:
        best = all_results[0]
        print()
        print(f"  ★  Best: {best['label']}")
        print(f"     Sharpe={best['sharpe']:.2f}  avg={best['avg']:+.3%}/trade  "
              f"wr={best['wr']:.0%}  n={best['n']}")
        print(f"     CALL: wr={best['pos_wr']:.0%} avg={best['pos_avg']:+.3%}  "
              f"PUT: wr={best['neg_wr']:.0%} avg={best['neg_avg']:+.3%}")


if __name__ == "__main__":
    main()
