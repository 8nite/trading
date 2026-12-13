#!/usr/bin/env python3
"""Signal variance/correlation audit — read-only (2026-12-13).

Answers the open Oct-2026 diagnosis: s1 never fires because the 10-signal
blend cancels (final_prob sd ~0.017 vs conviction gate 0.15). Per signal:
sd + share pinned at 0.5 (dead weight), pairwise correlations (flag |r|>=0.8
duplicate pairs), and extreme-value next-day hit rates (first decision per
day only — intraday runs share one label, the shadow_gate_ab lesson).

Output: /tmp/opencode/hsi_signal_audit.json + stdout table. No live wiring —
repair (drop/replace dead signals, log-odds combine) needs its own A/B.

ponytail: sd/corr on all per-run rows; hit rates on first-per-day rows.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

LIVE_STRATEGIES = ("s1_control", None)  # current sleeve + pre-sleeve legacy rows
DEAD_SD = 0.02
EXTREME_HI, EXTREME_LO = 0.65, 0.35
DUP_R = 0.8


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def _sd(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3:
        return 0.0
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den > 0 else 0.0


def signal_variance(rows: list[dict]) -> dict:
    """Per-signal sd / pinned-at-0.5 share over per-run decision rows."""
    vals: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        for name, v in (r.get("signals") or {}).items():
            if isinstance(v, (int, float)):
                vals[name].append(float(v))
    out = {}
    for name, xs in sorted(vals.items()):
        out[name] = {
            "n": len(xs),
            "sd": round(_sd(xs), 4),
            "mean": round(sum(xs) / len(xs), 4) if xs else None,
            "share_at_0.5": round(sum(1 for x in xs if x == 0.5) / len(xs), 3) if xs else None,
            "dead": _sd(xs) < DEAD_SD,
        }
    return out


def corr_pairs(rows: list[dict], threshold: float = DUP_R) -> list[dict]:
    """Pairs with |r| >= threshold across per-run rows."""
    names = sorted({k for r in rows for k in (r.get("signals") or {})})
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            xs, ys = [], []
            for r in rows:
                s = r.get("signals") or {}
                if isinstance(s.get(a), (int, float)) and isinstance(s.get(b), (int, float)):
                    xs.append(float(s[a])); ys.append(float(s[b]))
            r_ = _pearson(xs, ys)
            if abs(r_) >= threshold:
                out.append({"pair": [a, b], "r": round(r_, 3), "n": len(xs)})
    return sorted(out, key=lambda d: -abs(d["r"]))


def extreme_hit_rates(day_rows: list[dict], labels: dict[str, bool]) -> dict:
    """day_rows: first-per-day decisions. labels: date -> next-day up?
    Aligned hit = (signal>=0.65 and up) or (signal<=0.35 and down)."""
    vals: dict[str, list[float]] = defaultdict(list)
    for r in day_rows:
        if r["date"] not in labels:
            continue
        up = labels[r["date"]]
        for name, v in (r.get("signals") or {}).items():
            if not isinstance(v, (int, float)):
                continue
            if v >= EXTREME_HI:
                vals[name].append(1.0 if up else 0.0)
            elif v <= EXTREME_LO:
                vals[name].append(0.0 if up else 1.0)
    return {
        name: {"n_extreme": len(xs), "aligned_hit": round(sum(xs) / len(xs), 3) if xs else None}
        for name, xs in sorted(vals.items())
    }


# ─── Journal / market loading ───────────────────────────────────────────────

def load_decisions(journal_dir: Path) -> list[dict]:
    rows = []
    for f in sorted(journal_dir.glob("trades-*.jsonl")):
        for line in open(f):
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("kind") != "decision" or r.get("strategy_id") not in LIVE_STRATEGIES:
                continue
            sig = r.get("signals") or {}
            if "futures" not in sig or "intraday" not in sig:  # v07x+ 10-signal era only
                continue
            rows.append(r)
    return rows


def next_day_labels(closes: dict[date, float]) -> dict[str, bool]:
    days = sorted(closes)
    return {str(days[i]): closes[days[i + 1]] > closes[days[i]] for i in range(len(days) - 1)}


def first_per_day(rows: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for r in rows:  # files sorted by name, rows in ts order within the day-file
        seen.setdefault(str(r.get("date")), r)
    return [seen[d] for d in sorted(seen)]


def main() -> int:
    ap = argparse.ArgumentParser(description="HSI signal sd/corr audit (read-only)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_signal_audit.json")
    args = ap.parse_args()

    import pandas as pd

    rows = load_decisions(ROOT / "memory" / "trades")
    hsi = pd.read_parquet(ROOT / "data" / "raw" / "hsi_history.parquet")
    hsi["d"] = pd.to_datetime(hsi["date"]).dt.date
    closes = {d: float(c) for d, c in zip(hsi["d"], hsi["close"])}
    labels = next_day_labels(closes)
    days = first_per_day(rows)

    variance = signal_variance(rows)
    dups = corr_pairs(rows)
    hits = extreme_hit_rates(days, labels)
    final_sd = _sd([float(r["final_prob"]) for r in rows if isinstance(r.get("final_prob"), (int, float))])

    payload = {
        "rows": len(rows), "days": len(days),
        "final_prob_sd": round(final_sd, 4),
        "pause_note": "dead = sd < %.2f" % DEAD_SD,
        "variance": variance,
        "duplicate_pairs_r_ge_0.8": dups,
        "extreme_hit_rates_first_per_day": hits,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1))

    print(f"rows={len(rows)} days={len(days)} final_prob_sd={final_sd:.4f} -> {out}\n")
    print(f"{'signal':14s} {'sd':>7s} {'mean':>6s} {'@0.5':>6s}  dead  n_extreme  aligned_hit")
    for name, v in variance.items():
        h = hits.get(name, {})
        flag = "DEAD" if v["dead"] else "    "
        print(f"{name:14s} {v['sd']:7.4f} {v['mean']:6.3f} {v['share_at_0.5']:6.2f}  "
              f"{flag}  {str(h.get('n_extreme')):>9s}  {h.get('aligned_hit')}")
    print("\nduplicate pairs |r|>=0.8:")
    for d in dups or [{"pair": ["(none)", ""], "r": 0, "n": 0}]:
        print(f"  {d['pair']} r={d['r']} n={d['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
