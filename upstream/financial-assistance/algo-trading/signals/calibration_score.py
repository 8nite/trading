"""Prediction scoring — Brier, calibration buckets, threshold/blend sweeps.

Pure functions (no Mongo/network). Rows are dicts {p_win, win}.
All floats rounded to 4dp like signals/calibration.py.
"""
from __future__ import annotations

import argparse
import json
import math

BASELINE = 0.5
GRID = [0.55, 0.60, 0.65, 0.70]
BLEND_GRID = [0.5, 0.6, 0.7, 0.8, 0.9]


def _r(x: float) -> float:
    return round(float(x), 4)


def brier(preds, wins) -> float:
    preds, wins = list(preds), list(wins)
    if not preds:
        return 0.0
    return _r(sum((p - w) ** 2 for p, w in zip(preds, wins)) / len(preds))


def brier_delta(agent: float, baseline: float) -> float:
    return _r(agent - baseline)


def calibration_buckets(preds, wins, n: int = 10) -> list[dict]:
    preds, wins = list(preds), list(wins)
    out = []
    for i in range(n):
        lo, hi = i / n, (i + 1) / n
        grp = [w for p, w in zip(preds, wins)
               if p >= lo and (p < hi or (i == n - 1 and p <= hi))]
        out.append({"range": f"{lo:.1f}-{hi:.1f}", "n": len(grp),
                    "realized": _r(sum(grp) / len(grp)) if grp else 0.0})
    return out


def threshold_sweep(rows, grid=GRID) -> list[dict]:
    out = []
    for t in grid:
        bets = [r for r in rows if r["p_win"] >= t]
        w = sum(1 for r in bets if r["win"])
        out.append({"floor": t, "n_bets": len(bets), "wins": w,
                    "win_rate": _r(w / len(bets)) if bets else 0.0})
    return out


def blend_sweep(preds, wins, baseline: float = BASELINE,
                grid=BLEND_GRID) -> dict:
    preds, wins = list(preds), list(wins)
    res = [{"w": w, "brier": brier([w * p + (1 - w) * baseline
                                    for p in preds], wins)} for w in grid]
    num = sum((y - baseline) * (p - baseline) for p, y in zip(preds, wins))
    den = sum((p - baseline) ** 2 for p in preds)
    w_opt = _r(min(1.0, max(0.0, num / den))) if den > 0 else None
    return {"grid": res, "w_opt": w_opt}


def luck_adjusted(preds, wins) -> float:
    preds, wins = list(preds), list(wins)
    if not preds:
        return 0.0
    var = sum(p * (1 - p) for p in preds)
    if var <= 0:
        return 0.0
    return _r((sum(wins) - sum(preds)) / math.sqrt(var))


def score_predictions(rows) -> dict:
    rows = list(rows)
    preds = [r["p_win"] for r in rows]
    wins = [r["win"] for r in rows]
    ba = brier(preds, wins)
    bb = brier([BASELINE] * len(preds), wins)
    return {"brier_agent": ba, "brier_baseline_05": bb,
            "brier_delta": brier_delta(ba, bb),
            "buckets": calibration_buckets(preds, wins),
            "threshold_sweep": threshold_sweep(rows),
            "w_opt": blend_sweep(preds, wins)["w_opt"],
            "luck_z": luck_adjusted(preds, wins), "n": len(rows)}


def _cli():
    ap = argparse.ArgumentParser(description="Score P(win) predictions")
    ap.add_argument("--labels-json", required=True,
                    help="JSON list of {p_win, win}")
    args = ap.parse_args()
    with open(args.labels_json) as f:
        print(json.dumps(score_predictions(json.load(f)), indent=2))


if __name__ == "__main__":
    _cli()
