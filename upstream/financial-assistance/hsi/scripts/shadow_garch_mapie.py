"""HSI shadow: GARCH vol regime + MAPIE-style prediction intervals (read-only).

- Uses arch GARCH(1,1) when installed, else EWMA fallback (no behavior change to live).
- Uses MAPIE MapieRegressor when installed, else empirical-residual intervals.
- Never touches live decision.py / cron. Prints a shadow report + writes JSON.
- ponytail: one file, stdlib+pandas+sklearn, optional arch/mapie upgrades.
"""
from __future__ import annotations
import json, math, sys
from pathlib import Path

import numpy as np
import pandas as pd

HIST = Path("/home/herbert/financial-assistance/hsi/data/raw/hsi_history.parquet")
OUT = Path("/tmp/opencode/hsi_shadow_garch_mapie.json")

def load_returns(n_last: int = 2534) -> pd.DataFrame:
    df = pd.read_parquet(HIST).tail(n_last).copy()
    df["logret"] = np.log(df["close"] / df["close"].shift(1))
    return df.dropna().reset_index(drop=True)

def garch_forecast(rets: pd.Series):
    """Returns (ann_vol_forecast, regime, used_arch)."""
    try:
        from arch import arch_model
        am = arch_model(rets * 100, vol="Garch", p=1, q=1, rescale=False)
        res = am.fit(disp="off")
        var = float(res.forecast(horizon=1).variance.values[-1, 0])
        ann_vol = math.sqrt(var * 252) / 100
        return ann_vol, "arch", {"params": dict(res.params)}
    except Exception as e:
        lam, var = 0.94, float(rets.var())
        for r in rets.values[-252:]:
            var = lam * var + (1 - lam) * r * r
        return math.sqrt(var * 252), "ewma_fallback", {"note": str(e)[:120]}

def interval_report(df: pd.DataFrame):
    """Next-day return intervals: MAPIE if present else residual-quantile fallback."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    feat = pd.DataFrame({
        "r1": df["logret"].shift(1), "r5": df["logret"].rolling(5).mean(),
        "vol20": df["logret"].rolling(20).std(),
        "mom10": df["close"] / df["close"].shift(10) - 1,
    }).dropna()
    y = np.asarray(df.loc[feat.index, "logret"].values)
    n = len(feat)
    tr = slice(0, int(n * 0.7))
    Xtr, ytr = feat.iloc[tr].values, y[tr]
    Xte, yte = feat.iloc[int(n * 0.7):].values, y[int(n * 0.7):]
    est = HistGradientBoostingRegressor(max_iter=200, random_state=0)
    try:  # MAPIE 1.x: SplitConformal (split) then TimeSeries, else fallback
        try:
            from mapie.regression.regression import SplitConformalRegressor
            mr = SplitConformalRegressor(estimator=est, confidence_level=0.9, prefit=False)
            mr.fit(Xtr, ytr)
            mr.conformalize(Xte[:len(Xte)//2], yte[:len(yte)//2])
            _, pis = mr.predict_interval(Xte[len(Xte)//2:])
            lo, hi = np.asarray(pis)[:, 0], np.asarray(pis)[:, 1]
            yt = yte[len(yte)//2:]
            coverage = float(np.mean((yt >= lo) & (yt <= hi)))
            return {"method": "mapie_SplitConformal_90", "coverage": round(coverage, 4),
                    "mean_width": round(float(np.mean(hi - lo)), 6), "n_test": len(yt)}
        except Exception:
            from mapie.regression.time_series_regression import TimeSeriesRegressor
            mr = TimeSeriesRegressor(estimator=est, confidence_level=0.9)
            mr.fit(Xtr, ytr)
            _, pis = mr.predict_interval(Xte)
            lo, hi = np.asarray(pis)[:, 0], np.asarray(pis)[:, 1]
            coverage = float(np.mean((yte >= lo) & (yte <= hi)))
            return {"method": "mapie_TimeSeries_90", "coverage": round(coverage, 4),
                    "mean_width": round(float(np.mean(hi - lo)), 6), "n_test": len(yte)}
    except Exception as e:
        est.fit(Xtr, ytr)
        pred_tr = est.predict(Xtr)
        resid = ytr - pred_tr
        qlo, qhi = float(np.quantile(resid, 0.05)), float(np.quantile(resid, 0.95))
        pred_te = est.predict(Xte)
        lo, hi = pred_te + qlo, pred_te + qhi
        coverage = float(np.mean((yte >= lo) & (yte <= hi)))
        return {"method": f"residual_quantile_fallback:{str(e)[:80]}",
                "coverage": round(coverage, 4),
                "mean_width": round(float(np.mean(hi - lo)), 6), "n_test": len(yte)}

def main():
    df = load_returns()
    rets = df["logret"]
    ann_vol, src, det = garch_forecast(rets)
    # vol regime by 252d percentile of 20d realized vol (mirrors iv_percentile)
    rv20 = rets.rolling(20).std() * math.sqrt(252)
    pct = float((rv20 <= rv20.iloc[-1]).mean())
    regime = "HIGH" if pct >= 0.8 else ("LOW" if pct <= 0.2 else "MID")
    iv = interval_report(df)
    # gate suggestion: wide interval or HIGH vol -> lean HOLD (maps to [0.47,0.53] band logic)
    gate = (regime == "HIGH") or (iv["mean_width"] > 2 * rets.std())
    report = {
        "last_close": round(float(df['close'].iloc[-1]), 2),
        "ann_vol_forecast": round(float(ann_vol), 4), "vol_src": src,
        "rv20_pct": round(pct, 3), "regime": regime,
        "intervals": iv, "shadow_gate_suggest_hold": bool(gate),
        "note": "shadow only; not wired to decision.py. Promote only if walk-forward Brier improves.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    sys.exit(main())
