"""Frozen-belief walk-forward replay (Phil replay.py pattern).

Rows: [{ts, p_win, win}] sorted by ts, split into K contiguous folds.
Fold 0 is train-only (no scoring — thresholds are fixed, fit() is none).
Held-out folds score each buy_floor policy: n_bets, wins, win_rate,
brier_delta vs 0.5, cw_return = roi - SE. Pure + CLI only.
"""
from __future__ import annotations

import argparse
import json
import math

DEFAULT_FLOORS = (0.55, 0.60, 0.65)


def _r(x: float) -> float:
    return round(float(x), 4)


def _score_fold(rows, floor: float) -> dict:
    bets = [r for r in rows if r["p_win"] >= floor]
    n = len(bets)
    w = sum(1 for r in bets if r["win"])
    wr = w / n if n else 0.0
    roi = (2 * wr - 1) if n else 0.0
    se = math.sqrt(wr * (1 - wr) / n) if n and 0 < wr < 1 else 0.0
    ba = sum((b["p_win"] - b["win"]) ** 2 for b in bets) / n if n else 0.0
    bb = sum((0.5 - b["win"]) ** 2 for b in bets) / n if n else 0.0
    return {"n_bets": n, "wins": w, "win_rate": _r(wr),
            "brier_delta": _r(ba - bb), "cw_return": _r(roi - se)}


def replay(rows, folds: int = 5, buy_floors=DEFAULT_FLOORS) -> list[dict]:
    rows = sorted(rows, key=lambda r: r["ts"])
    n = len(rows)
    if folds < 2 or n < folds:
        raise ValueError("need n >= folds >= 2")
    out = []
    for k in range(1, folds):
        held = rows[k * n // folds:(k + 1) * n // folds]
        for f in buy_floors:
            out.append({"fold": k, "floor": f, **_score_fold(held, f)})
    return out


def _cli():
    ap = argparse.ArgumentParser(description="Frozen-belief walk-forward replay")
    ap.add_argument("--labels-json", required=True,
                    help="JSON list of {ts, p_win, win}")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--buy-floors", default=",".join(map(str, DEFAULT_FLOORS)))
    args = ap.parse_args()
    with open(args.labels_json) as f:
        rows = json.load(f)
    floors = [float(x) for x in args.buy_floors.split(",") if x.strip()]
    out = replay(rows, folds=args.folds, buy_floors=floors)
    print(f"{'fold':>4} {'floor':>6} {'n':>5} {'wins':>5} "
          f"{'win_rate':>8} {'brier_d':>8} {'cw_ret':>8}")
    for r in out:
        print(f"{r['fold']:>4} {r['floor']:>6} {r['n_bets']:>5} "
              f"{r['wins']:>5} {r['win_rate']:>8.4f} "
              f"{r['brier_delta']:>8.4f} {r['cw_return']:>8.4f}")


if __name__ == "__main__":
    _cli()
