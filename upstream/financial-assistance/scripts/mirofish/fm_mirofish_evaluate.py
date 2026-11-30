#!/usr/bin/env python3
"""FM MiroFish evaluator — shadow performance vs baselines over resolved outcomes.

Reads ~/.mirofish/fm/outcomes.jsonl (written by fm_mirofish_resolver.py) and
produces per-horizon metrics: Brier (model + baselines), direction accuracy,
expected-return MAE, calibration error, interval coverage, and a block-bootstrap
CI for Brier skill vs the best baseline. No synthetic history — resolved outcomes
only.

Output: ~/.mirofish/fm/evaluation-latest.json + human-readable stdout.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from datetime import datetime, timezone

FM_STATE = os.path.expanduser("~/.mirofish/fm")
OUTCOMES = os.path.join(FM_STATE, "outcomes.jsonl")
HORIZONS = ("t1", "t5", "t20")


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def brier(probs, ups):
    return sum((p - (1 if u else 0)) ** 2 for p, u in zip(probs, ups)) / len(probs)


def calibration_error(probs, ups, bins=5):
    """Mean |predicted - observed| weighted by bin size."""
    total, n = 0.0, len(probs)
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        bucket = [(p, u) for p, u in zip(probs, ups) if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if not bucket:
            continue
        obs = sum(1 for _, u in bucket if u) / len(bucket)
        pred = sum(p for p, _ in bucket) / len(bucket)
        total += len(bucket) / n * abs(pred - obs)
    return round(total, 4)


def block_bootstrap_skill(model_err, base_err, blocks=5, iters=1000, seed=42):
    """CI for (base_err - model_err) via circular block bootstrap on paired errors."""
    n = len(model_err)
    if n < 10:
        return None
    rng = random.Random(seed)
    skills = []
    for _ in range(iters):
        idx = []
        while len(idx) < n:
            start = rng.randrange(n)
            idx.extend((start + j) % n for j in range(blocks))
        idx = idx[:n]
        skills.append(
            sum(base_err[i] for i in idx) / n - sum(model_err[i] for i in idx) / n)
    skills.sort()
    # true 95% central interval: 2.5th / 97.5th percentiles (5/95 was a 90% CI)
    return {"p025": round(skills[int(0.025 * iters)], 4),
            "p50": round(skills[iters // 2], 4),
            "p975": round(skills[int(0.975 * iters)], 4)}


def evaluate_horizon(rows):
    ups = [bool(r["realized_up"]) for r in rows]
    model_probs = [float(r["prob_up"]) for r in rows]
    out = {
        "n": len(rows),
        "brier_model": round(brier(model_probs, ups), 4),
        "direction_accuracy": round(sum(1 for p, u in zip(model_probs, ups)
                                        if (p >= 0.5) == u) / len(rows), 4),
        "mae_expected_bps": round(sum(abs((r.get("expected_return_bps") or 0) - r["realized_return_bps"])
                                      for r in rows) / len(rows), 1),
        "calibration_error": calibration_error(model_probs, ups),
        "interval_coverage": round(sum(1 for r in rows
                                       if (r.get("p10_return_bps") is not None
                                           and r["p10_return_bps"] <= r["realized_return_bps"]
                                           <= (r.get("p90_return_bps") or 0)))
                                   / len(rows), 3),
        "baselines": {},
    }
    model_err = [(p - (1 if u else 0)) ** 2 for p, u in zip(model_probs, ups)]
    best_name, best_err = None, None
    for name in ("zero", "prev_dir", "trend5"):
        probs = [(r.get("baselines") or {}).get(name) for r in rows]
        if any(p is None for p in probs):
            continue
        err = [(p - (1 if u else 0)) ** 2 for p, u in zip(probs, ups)]
        out["baselines"][name] = round(sum(err) / len(err), 4)
        if best_err is None or sum(err) < sum(best_err):
            best_name, best_err = name, err
    out["best_baseline"] = best_name
    if best_err is not None:
        out["brier_skill_vs_best_baseline"] = round(
            (sum(best_err) - sum(model_err)) / len(rows), 4)
        out["brier_skill_ci95_blockboot"] = block_bootstrap_skill(model_err, best_err)
    return out


def main():
    rows = read_jsonl(OUTCOMES)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "n_total": len(rows), "horizons": {}}
    for h in HORIZONS:
        hrows = [r for r in rows if r["horizon"] == h]
        if not hrows:
            report["horizons"][h] = {"n": 0}
            continue
        report["horizons"][h] = evaluate_horizon(hrows)

    os.makedirs(FM_STATE, exist_ok=True)
    with open(os.path.join(FM_STATE, "evaluation-latest.json"), "w") as f:
        json.dump(report, f, indent=1)

    print(f"FM MiroFish shadow evaluation ({report['n_total']} resolved outcomes)")
    for h, m in report["horizons"].items():
        if m.get("n", 0) == 0:
            print(f"  {h}: no resolved outcomes yet")
            continue
        line = (f"  {h}: n={m['n']} brier={m['brier_model']} dir_acc={m['direction_accuracy']} "
                f"mae_bps={m['mae_expected_bps']} calib_err={m['calibration_error']} "
                f"cover={m['interval_coverage']}")
        if m.get("best_baseline"):
            line += f" | best baseline {m['best_baseline']} brier={m['baselines'][m['best_baseline']]}"
            if m.get("brier_skill_ci95_blockboot"):
                ci = m["brier_skill_ci95_blockboot"]
                line += f" | skill {m['brier_skill_vs_best_baseline']:+} CI95[{ci['p025']},{ci['p975']}]"
        print(line)
    print("promotion gates: see MIROFISH-FM-PLAN.md §9 (requires >=126 shadow sessions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
