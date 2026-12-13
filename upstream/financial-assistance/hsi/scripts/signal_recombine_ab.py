#!/usr/bin/env python3
"""Recombine A/B: status-quo blend vs log-odds vs log-odds+de-bias — read-only.

Follow-up to signal_audit.py (2026-12-13): the blend cancels because model
(mean 0.631) and TA (mean 0.299) carry opposite structural offsets, not
because signals duplicate (max |r| = 0.34). This A/B replays three combines
over first-per-day journal decisions and scores next-day direction:

  A weighted_mean   status-quo approximation (prob-space weighted mean)
  B logodds         weighted mean in logit space, sigmoid back
  C logodds_debias  B with each signal's logit centered by its EXPANDING
                    trailing mean (prior days only, >=10d history else 0)

Metrics per variant: sd(final), fired days (outside 0.47/0.53 band),
aligned hit on fired days, Brier vs next-day-up label. 77 days is tiny —
this sizes the repair, it does not approve wiring it live.

ponytail: post-processing of journaled signal probs only; no decision.py
change, no live gate. Promotion needs a sim_replay/full_backtest A/B.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from signal_audit import first_per_day, load_decisions, next_day_labels  # noqa: E402

EPS = 1e-6
BAND_HI, BAND_LO = 0.53, 0.47
MIN_HIST = 10


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def _logit(p: float) -> float:
    p = min(max(p, EPS), 1 - EPS)
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def combine(signals: dict, weights: dict, mode: str, biases: dict | None = None) -> float | None:
    """Combine present signals under weighted_mean / logodds / logodds_debias."""
    pairs = [(float(v), weights.get(k, 0.0)) for k, v in signals.items()
             if isinstance(v, (int, float)) and weights.get(k, 0.0) > 0]
    if not pairs:
        return None
    tw = sum(w for _, w in pairs)
    if mode == "weighted_mean":
        return sum(p * w for p, w in pairs) / tw
    vals = []
    for k, v in signals.items():
        if not isinstance(v, (int, float)) or weights.get(k, 0.0) <= 0:
            continue
        lg = _logit(float(v))
        if mode == "logodds_debias":
            lg -= (biases or {}).get(k, 0.0)
        vals.append((lg, weights[k]))
    return _sigmoid(sum(x * w for x, w in vals) / tw)


def expanding_biases(history: list[dict]) -> dict:
    """Per-signal expanding mean of logits over prior days (>=MIN_HIST obs)."""
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for sig in history:
        for k, v in sig.items():
            if isinstance(v, (int, float)):
                sums[k] = sums.get(k, 0.0) + _logit(float(v))
                counts[k] = counts.get(k, 0) + 1
    return {k: sums[k] / counts[k] for k in sums if counts[k] >= MIN_HIST}


def evaluate(finals: list[float | None], labels: list[bool]) -> dict:
    pairs = [(f, up) for f, up in zip(finals, labels) if f is not None]
    if not pairs:
        return {"n": 0, "sd": 0.0, "fired_days": 0, "fired_hit": None, "brier": None}
    m = sum(f for f, _ in pairs) / len(pairs)
    sd = math.sqrt(sum((f - m) ** 2 for f, _ in pairs) / len(pairs))
    fired = [(f, up) for f, up in pairs if f > BAND_HI or f < BAND_LO]
    hit = (sum(1 for f, up in fired if (f > BAND_HI) == up) / len(fired)) if fired else None
    brier = sum((f - (1.0 if up else 0.0)) ** 2 for f, up in pairs) / len(pairs)
    return {"n": len(pairs), "sd": round(sd, 4), "fired_days": len(fired),
            "fired_hit": round(hit, 3) if hit is not None else None,
            "brier": round(brier, 4)}


# ─── Runner ─────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description="Signal recombine A/B (read-only)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_signal_recombine_ab.json")
    args = ap.parse_args()

    import pandas as pd
    from hsi.config import load_settings

    weights = (load_settings().get("decision", {}) or {}).get("weights", {})
    rows = load_decisions(ROOT / "memory" / "trades")
    days = first_per_day(rows)
    hsi = pd.read_parquet(ROOT / "data" / "raw" / "hsi_history.parquet")
    hsi["d"] = pd.to_datetime(hsi["date"]).dt.date
    closes = {d: float(c) for d, c in zip(hsi["d"], hsi["close"])}
    labels_map = next_day_labels(closes)

    jan = [(r, labels_map[str(r["date"])]) for r in days if str(r["date"]) in labels_map]
    sigs = [(r.get("signals") or {}) for r, _ in jan]
    labels = [up for _, up in jan]

    finals = {}
    finals["weighted_mean"] = [combine(s, weights, "weighted_mean") for s in sigs]
    finals["logodds"] = [combine(s, weights, "logodds") for s in sigs]
    finals["logodds_debias"] = [
        combine(s, weights, "logodds_debias", expanding_biases(sigs[:i])) for i, s in enumerate(sigs)
    ]
    finals["journal_final_prob"] = [
        float(r["final_prob"]) if isinstance(r.get("final_prob"), (int, float)) else None for r, _ in jan
    ]

    results = {name: evaluate(fs, labels) for name, fs in finals.items()}
    payload = {"days": len(jan), "weights": weights, "variants": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1))

    print(f"days={len(jan)} -> {out}\n")
    print(f"{'variant':18s} {'sd':>7s} {'fired':>6s} {'fired_hit':>10s} {'brier':>7s}")
    for name, r in results.items():
        print(f"{name:18s} {r['sd']:7.4f} {r['fired_days']:6d} {str(r['fired_hit']):>10s} {r['brier']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
