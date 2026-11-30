#!/usr/bin/env python3
"""Backtest macro/bonds factor: does macro data predict HSI direction?

Downloads 10y of macro data (US yields, VIX, DXY, S&P 500, HSCEI), aligns with
HSI daily returns, and tests directional prediction at multiple horizons.

Usage:
  .venv/bin/python scripts/macro_backtest.py
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from sklearn.metrics import roc_auc_score
from sklearn.ensemble import HistGradientBoostingClassifier

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "raw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def download_macro():
    """Download and cache macro data from yfinance."""
    cache = DATA / "macro_history.parquet"
    if cache.exists():
        age_h = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(cache.stat().st_mtime, tz="UTC")).total_seconds() / 3600
        if age_h < 12:
            print(f"  Using cached macro data ({age_h:.1f}h old)")
            return pd.read_parquet(cache)

    print("  Downloading macro data from yfinance...")
    tickers = {
        "tnx": "^TNX",       # US 10Y Treasury yield
        "irx": "^IRX",       # US 13-week (risk-free)
        "fvx": "^FVX",       # US 5Y
        "vix": "^VIX",       # Volatility index
        "dxy": "DX-Y.NYB",   # Dollar index
        "spx": "^GSPC",      # S&P 500
        "hscei": "^HSCE",    # HSCEI (H-shares)
    }
    frames = {}
    for key, ticker in tickers.items():
        df = yf.download(ticker, period="10y", progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        frames[key] = df["Close"].rename(key)
        print(f"    {ticker:12s} → {len(df)} rows")

    macro = pd.concat(frames.values(), axis=1)
    macro.index = pd.to_datetime(macro.index).tz_localize(None)
    macro.index.name = "date"
    macro.to_parquet(cache)
    print(f"  Cached {len(macro)} rows to {cache.name}")
    return macro


def build_macro_features(macro: pd.DataFrame) -> pd.DataFrame:
    """Compute macro signals from raw data."""
    df = macro.copy()

    # Yield curve (10Y - 13W)
    df["yield_curve"] = df["tnx"] - df["irx"]
    df["yield_curve_5d_chg"] = df["yield_curve"].diff(5)

    # 10Y yield changes
    df["tnx_5d_chg"] = df["tnx"].diff(5)
    df["tnx_20d_chg"] = df["tnx"].diff(20)
    df["tnx_level"] = df["tnx"]
    df["tnx_zscore"] = (df["tnx"] - df["tnx"].rolling(60).mean()) / df["tnx"].rolling(60).std()

    # VIX signals
    df["vix_level"] = df["vix"]
    df["vix_zscore"] = (df["vix"] - df["vix"].rolling(60).mean()) / df["vix"].rolling(60).std()
    df["vix_5d_chg"] = df["vix"].pct_change(5)
    df["vix_1d_chg"] = df["vix"].pct_change(1)

    # S&P 500 signals (overnight lead)
    df["spx_ret_1d"] = df["spx"].pct_change(1)
    df["spx_ret_5d"] = df["spx"].pct_change(5)
    df["spx_ret_20d"] = df["spx"].pct_change(20)
    df["spx_above_ma50"] = (df["spx"] > df["spx"].rolling(50).mean()).astype(float)
    df["spx_above_ma200"] = (df["spx"] > df["spx"].rolling(200).mean()).astype(float)

    # DXY signals
    df["dxy_5d_chg"] = df["dxy"].pct_change(5)
    df["dxy_20d_chg"] = df["dxy"].pct_change(20)
    df["dxy_zscore"] = (df["dxy"] - df["dxy"].rolling(60).mean()) / df["dxy"].rolling(60).std()

    # HSCEI / HSI relationship (will join with HSI later)
    df["hscei_ret_5d"] = df["hscei"].pct_change(5)
    df["hscei_ret_20d"] = df["hscei"].pct_change(20)

    return df


def main():
    print("=" * 80)
    print("  Macro/Bonds Factor — HSI Directional Prediction Backtest")
    print("=" * 80)

    # Load HSI data
    hsi = pd.read_parquet(DATA / "hsi_history.parquet")
    hsi["date"] = pd.to_datetime(hsi["date"])
    print(f"  HSI: {len(hsi)} rows ({hsi['date'].iloc[0].date()} → {hsi['date'].iloc[-1].date()})")

    # Load/build macro data
    macro = download_macro()
    print(f"  Macro: {len(macro)} rows ({macro.index[0].date()} → {macro.index[-1].date()})")

    # Build macro features
    macro_feats = build_macro_features(macro)

    # Merge HSI with macro on date
    merged = hsi.merge(macro_feats, on="date", how="inner")
    merged = merged.sort_values("date").reset_index(drop=True)
    print(f"  Merged: {len(merged)} rows")

    # Macro feature columns
    macro_cols = [
        "tnx_level", "tnx_5d_chg", "tnx_20d_chg", "tnx_zscore",
        "yield_curve", "yield_curve_5d_chg",
        "vix_level", "vix_zscore", "vix_5d_chg", "vix_1d_chg",
        "spx_ret_1d", "spx_ret_5d", "spx_ret_20d", "spx_above_ma50", "spx_above_ma200",
        "dxy_5d_chg", "dxy_20d_chg", "dxy_zscore",
        "hscei_ret_5d", "hscei_ret_20d",
    ]

    # ── Test 1: Individual feature AUC ──────────────────────────────
    print(f"\n{'─'*80}")
    print("  Individual macro feature AUC (7d forward HSI return > 0)")
    print(f"{'─'*80}")

    merged["fwd_ret_7d"] = merged["close"].shift(-7) / merged["close"] - 1
    merged["target_7d"] = (merged["fwd_ret_7d"] > 0).astype(int)
    valid = merged.dropna(subset=["fwd_ret_7d"] + macro_cols)

    print(f"  {'Feature':<25s}  {'AUC':>6s}  {'Corr':>7s}  {'Signal':>30s}")
    print(f"  {'─'*72}")

    feature_aucs = {}
    for col in macro_cols:
        v = valid.dropna(subset=[col])
        if len(v) < 100 or v[col].nunique() < 2:
            continue
        try:
            auc = roc_auc_score(v["target_7d"], v[col])
            corr = v[col].corr(v["fwd_ret_7d"])
            # Adjust AUC: if < 0.5, invert
            auc_adj = max(auc, 1 - auc)
            direction = "+" if auc >= 0.5 else "-"
            feature_aucs[col] = auc_adj
            print(f"  {col:<25s}  {auc_adj:.3f}  {corr:+7.4f}  {direction}{col}")
        except Exception:
            pass

    # ── Test 2: Combined macro model AUC across horizons ────────────
    print(f"\n{'─'*80}")
    print("  Combined macro model — Walk-forward AUC")
    print(f"{'─'*80}")

    HORIZONS = [3, 7, 10, 14, 28]
    for hz in HORIZONS:
        fwd_col = f"fwd_ret_{hz}d"
        tcol = f"target_{hz}d"
        merged[fwd_col] = merged["close"].shift(-hz) / merged["close"] - 1
        merged[tcol] = (merged[fwd_col] > 0).astype(int)

        v = merged.dropna(subset=[fwd_col] + macro_cols).reset_index(drop=True)
        n = len(v)
        if n < 200:
            continue

        start = int(n * 0.4)
        model = None
        rows = []
        for i in range(start, n):
            if model is None or (i - start) % 252 == 0:
                embargoed_end = max(0, i - hz)
                train = v.iloc[:embargoed_end]
                if len(train) < 100 or train[tcol].nunique() < 2:
                    continue
                model = HistGradientBoostingClassifier(
                    max_iter=200, learning_rate=0.05, max_depth=3,
                    l2_regularization=1.0, min_samples_leaf=50, random_state=42)
                model.fit(train[macro_cols], train[tcol])
            p = model.predict_proba(v.iloc[i:i+1][macro_cols])[0, 1]
            rows.append({"prob": p, "fwd_ret": v.iloc[i][fwd_col], "target": v.iloc[i][tcol]})

        preds = pd.DataFrame(rows)
        if len(preds) < 50:
            continue
        auc = roc_auc_score(preds["target"], preds["prob"])

        # PnL
        trades = preds.iloc[::hz].copy()
        sig = np.where(trades["prob"] > 0.5, 1, -1)
        trades["ret"] = sig * trades["fwd_ret"]
        avg = trades["ret"].mean()
        std = trades["ret"].std()
        sharpe = avg / std * np.sqrt(252/hz) if std > 0 else 0
        wr = (trades["ret"] > 0).mean()

        # HOLD zone
        sig_hold = np.where(trades["prob"] > 0.58, 1, np.where(trades["prob"] < 0.42, -1, 0))
        active = trades[sig_hold != 0]
        h_n = len(active)
        h_avg = active["ret"].mean() if h_n > 0 else 0
        h_std = active["ret"].std() if h_n > 0 else 0
        h_sharpe = h_avg / h_std * np.sqrt(252/hz) if h_n > 0 and h_std > 0 else 0

        print(f"  {hz:2d}d: AUC={auc:.3f}  Binary: sharpe={sharpe:+.2f} wr={wr:.0%} avg={avg:+.3%}  |  "
              f"HOLD: n={h_n} sharpe={h_sharpe:+.2f} avg={h_avg:+.3%}")

    # ── Test 3: Combined model + existing ML features ───────────────
    print(f"\n{'─'*80}")
    print("  Macro + existing ML features — Walk-forward AUC")
    print(f"{'─'*80}")

    from hsi.features import FEATURE_COLS, build_features_multi

    # Build existing ML features and merge with macro
    ml_feats = build_features_multi(hsi, horizons=HORIZONS)
    ml_feats["date"] = hsi.iloc[:len(ml_feats)]["date"].values
    combined = ml_feats.merge(macro_feats, on="date", how="inner")
    combined = combined.dropna(subset=macro_cols).reset_index(drop=True)

    all_features = FEATURE_COLS + macro_cols
    print(f"  ML features: {len(FEATURE_COLS)}  |  Macro features: {len(macro_cols)}  |  Total: {len(all_features)}")
    print(f"  Combined rows: {len(combined)}")

    for hz in HORIZONS:
        tcol = f"target_{hz}d"
        if tcol not in combined.columns:
            continue
        v = combined.dropna(subset=[tcol] + all_features).reset_index(drop=True)
        n = len(v)
        if n < 200:
            continue

        start = int(n * 0.4)
        model = None
        rows = []
        for i in range(start, n):
            if model is None or (i - start) % 252 == 0:
                embargoed_end = max(0, i - hz)
                train = v.iloc[:embargoed_end]
                if len(train) < 100 or train[tcol].nunique() < 2:
                    continue
                model = HistGradientBoostingClassifier(
                    max_iter=300, learning_rate=0.05, max_depth=3,
                    l2_regularization=0.5, min_samples_leaf=30, random_state=42)
                model.fit(train[all_features], train[tcol])
            p = model.predict_proba(v.iloc[i:i+1][all_features])[0, 1]
            fwd = v.iloc[i]["close"].shift(-hz) / v.iloc[i]["close"] - 1 if "close" in v else None
            # Need fwd_ret
            fwd_col = f"fwd_ret_{hz}d"
            if fwd_col not in v.columns:
                hsi_idx = hsi.set_index("date")
                v[fwd_col] = v["date"].map(lambda d: hsi.loc[d, "close"] if d in hsi_idx.index else np.nan)
                # Simpler: just compute from close
            rows.append({"prob": p, "target": v.iloc[i][tcol]})

        preds = pd.DataFrame(rows)
        if len(preds) < 50:
            continue
        auc = roc_auc_score(preds["target"], preds["prob"])
        print(f"  {hz:2d}d: AUC={auc:.3f}  (vs ML-only baseline)")

    print()


if __name__ == "__main__":
    main()
