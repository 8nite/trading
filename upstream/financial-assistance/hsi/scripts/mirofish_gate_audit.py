#!/usr/bin/env python3
"""MiroFish paper-gate audit — read-only (2026-12-13).

The gate (risk_off/high-vol shrink, block below one contract) went live on
paper 2026-11-26 with no verdict yet. This audit asks, on first-fired-
per-day decisions since then:
  1. Did blocked entries avoid losers? (would-be aligned hit on blocked)
  2. Did applied (shrunk) entries fare worse than neutral ones?
  3. Sanity: do gate-flagged days actually show larger |next-day move|?
Next-day close direction/magnitude is a crude label (see shadow_gate_ab
caveats); n is tiny since Nov 26 — this sets the baseline, it does not
promote or demote the gate. Re-run monthly alongside shadow_spreads.

Output: /tmp/opencode/hsi_mirofish_gate_audit.json + stdout table.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from signal_audit import load_decisions, next_day_labels  # noqa: E402

SINCE = "2026-11-26"


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def classify(row: dict) -> str:
    """blocked > applied > neutral > uninstrumented (pre-wiring rows)."""
    mf = row.get("mirofish")
    if mf is None and row.get("block_reason") != "MIROFISH_BLOCK":
        return "uninstrumented"
    if row.get("block_reason") == "MIROFISH_BLOCK":
        return "blocked"
    if isinstance(mf, dict) and mf.get("applied"):
        return "applied"
    return "neutral"


def evaluate(day_rows: list[dict], labels: dict[str, bool],
             moves: dict[str, float]) -> dict:
    """day_rows: first-fired-per-day decisions with a label; moves: |next-day %|."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in day_rows:
        if str(r.get("date")) not in labels:
            continue
        groups[classify(r)].append(r)
    out = {}
    for name, rows in sorted(groups.items()):
        hits = sum(1 for r in rows
                   if (r.get("direction") == "CALL") == labels[str(r["date"])])
        mv = [moves[str(r["date"])] for r in rows if str(r["date"]) in moves]
        out[name] = {
            "n_days": len(rows),
            "aligned_hit": round(hits / len(rows), 3) if rows else None,
            "avg_abs_nextday_move_pct": round(sum(mv) / len(mv), 3) if mv else None,
        }
    return out


def first_fired_per_day(rows: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for r in rows:
        if r.get("direction") in ("CALL", "PUT"):
            seen.setdefault(str(r.get("date")), r)
    return [seen[d] for d in sorted(seen)]


# ─── Runner ─────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description="MiroFish gate audit (read-only)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_mirofish_gate_audit.json")
    ap.add_argument("--since", default=SINCE)
    args = ap.parse_args()

    import pandas as pd

    all_rows = load_decisions(ROOT / "memory" / "trades")
    rows = [r for r in all_rows if str(r.get("date") or "") >= args.since]
    dist: dict[str, int] = defaultdict(int)
    for r in rows:
        dist[classify(r)] += 1

    hsi = pd.read_parquet(ROOT / "data" / "raw" / "hsi_history.parquet")
    hsi["d"] = pd.to_datetime(hsi["date"]).dt.date
    closes = {d: float(c) for d, c in zip(hsi["d"], hsi["close"])}
    labels = next_day_labels(closes)
    days = sorted(closes)
    moves = {str(days[i]): abs(closes[days[i + 1]] - closes[days[i]]) / closes[days[i]] * 100
             for i in range(len(days) - 1)}

    fired_days = first_fired_per_day(rows)
    results = evaluate(fired_days, labels, moves)

    payload = {"since": args.since, "decision_rows": len(rows),
               "class_distribution_all_rows": dict(dist),
               "fired_days": len(fired_days), "by_class": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1))

    print(f"rows={len(rows)} fired_days={len(fired_days)} since={args.since} -> {out}")
    print(f"class distribution (all rows): {dict(dist)}\n")
    print(f"{'class':14s} {'days':>4s} {'aligned_hit':>12s} {'avg|move|%':>11s}")
    for name, v in results.items():
        print(f"{name:14s} {v['n_days']:4d} {str(v['aligned_hit']):>12s} {v['avg_abs_nextday_move_pct']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
