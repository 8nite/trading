#!/usr/bin/env python3
"""Frozen-belief walk-forward replay over decision rows (Phil-inspired port).

Sorts rows by ts; fold 0 is train-only (beliefs frozen — never refit).
Held-out folds are bet per edge band: bet iff |final_prob-0.5| >= band,
side CALL if prob > 0.5 else PUT. Reports per band: n_bets, wins,
brier_delta vs constant-0.5, confidence-weighted return
(sum of signed-edge * outcome[+1/-1] in edge units).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hsi.calibration_score import brier, decision_to_pwin  # noqa: E402


def load_rows(path):
    data = json.loads(Path(path).read_text())
    rows = data["rows"] if isinstance(data, dict) else data
    return sorted(rows, key=lambda r: str(r.get("ts", "")))


def replay(rows, folds, bands):
    """Fold 0 train-only; aggregate held-out stats per band."""
    held = rows[len(rows) // folds:] if folds > 1 else rows
    table = []
    for band in bands:
        bets = [r for r in held
                if abs(float(r.get("final_prob", 0.5)) - 0.5) >= band
                and r.get("win") is not None]
        pw = [decision_to_pwin(float(r["final_prob"]),
              "CALL" if float(r["final_prob"]) > 0.5 else "PUT") for r in bets]
        w = [1 if r["win"] else 0 for r in bets]
        n = len(bets)
        b = brier(pw, w) if n else 0.0
        base = brier([0.5] * n, w) if n else 0.0
        cw = sum((p - 0.5) * (1 if x else -1) for p, x in zip(pw, w))
        table.append({"band": band, "n_bets": n,
                      "wins": sum(w), "brier": round(b, 4),
                      "brier_delta": round(b - base, 4), "cw_return": round(cw, 4)})
    return table


def main():
    ap = argparse.ArgumentParser(description="Frozen-belief walk-forward replay")
    ap.add_argument("--rows-json", required=True)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--bands", default="0.03,0.05,0.08")
    a = ap.parse_args()
    rows = load_rows(a.rows_json)
    bands = [float(x) for x in a.bands.split(",") if x.strip()]
    table = replay(rows, max(a.folds, 1), bands)
    print(f"rows={len(rows)} folds={a.folds} held_out={len(rows) - len(rows) // max(a.folds, 1)}")
    print(f"{'band':>6} {'n_bets':>7} {'wins':>5} {'brier':>7} {'delta_vs_.5':>11} {'cw_ret':>8}")
    for t in table:
        print(f"{t['band']:>6.2f} {t['n_bets']:>7d} {t['wins']:>5d} "
              f"{t['brier']:>7.4f} {t['brier_delta']:>11.4f} {t['cw_return']:>8.4f}")


if __name__ == "__main__":
    main()
