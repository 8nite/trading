#!/usr/bin/env python3
"""Journal trade audit: IV-spike veto + STOP slippage + regime scale — read-only.

Three open levers from the Oct/Nov-2026 reviews, answered from the journal:

1. Spike veto: did fills entered 0-2 days after an IV spike (iv >= 0.25,
   ~VHSI>25) underperform clean entries? (Oct rec: veto longs 1-2d post-spike)
2. STOP slippage tail: slippage_vs_trigger on CLOSE_STOP closes — how far
   past the trigger do stops actually fill? (underlying-stop candidate)
3. Regime scale: distribution of journaled weights.model vs base 0.14, and
   next-day hit on scaled vs unscaled first-per-day decisions.

Fills pair to closes FIFO per code (close order_id != entry order_id).
P&L normalized to points (stamped HKD rows /50). Output:
summarize(stdout) + /tmp/opencode/hsi_trade_audit.json.

ponytail: calendar-date joins (journal dates are EDT, IV ts are UTC) —
buckets are coarse (0-2d vs >2d) so +/-1d alignment noise cannot flip them.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from signal_audit import first_per_day, load_decisions, next_day_labels  # noqa: E402

SPIKE_IV = 0.25
SPIKE_WINDOW_DAYS = 2
BASE_MODEL_WEIGHT = 0.14


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def spike_bucket(entry: date, spike_dates: list[date]) -> str:
    """'post_spike' if a spike fell in [entry-2d, entry], else 'clean'."""
    for s in spike_dates:
        if entry - timedelta(days=SPIKE_WINDOW_DAYS) <= s <= entry:
            return "post_spike"
    return "clean"


def group_stats(paired: list[dict]) -> dict:
    """paired: [{bucket, direction, pnl_pts}] -> per-group n/net/avg/WR."""
    groups: dict[str, list[float]] = defaultdict(list)
    for p in paired:
        groups[f"{p['bucket']}|{p['direction']}"].append(float(p["pnl_pts"]))
        groups[f"{p['bucket']}|ALL"].append(float(p["pnl_pts"]))
    out = {}
    for k, xs in sorted(groups.items()):
        out[k] = {"n": len(xs), "net_pts": round(sum(xs), 1),
                  "avg_pts": round(sum(xs) / len(xs), 1) if xs else 0.0,
                  "win_rate": round(sum(1 for x in xs if x > 0) / len(xs), 3) if xs else None}
    return out


def slippage_stats(slips: list[float]) -> dict:
    """slippage_vs_trigger values (<=0 = filled past trigger) -> tail stats."""
    if not slips:
        return {"n": 0}
    xs = sorted(slips)
    n = len(xs)
    return {
        "n": n,
        "mean": round(sum(xs) / n, 4),
        "median": round(xs[n // 2] if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2]), 4),
        "worst": round(xs[0], 4),
        "tail_beyond_-20pp": sum(1 for x in xs if x < -0.20),
    }


def regime_buckets(rows: list[dict], labels: dict[str, bool]) -> dict:
    """weights.model < base-0.001 = scaled. Hit = direction fired & correct next day."""
    out = {"scaled": {"days": 0, "fired": 0, "fired_hit": 0},
           "unscaled": {"days": 0, "fired": 0, "fired_hit": 0}}
    for r in rows:
        if str(r.get("date")) not in labels:
            continue
        w = (r.get("weights") or {}).get("model")
        if not isinstance(w, (int, float)):
            continue
        bucket = "scaled" if w < BASE_MODEL_WEIGHT - 0.001 else "unscaled"
        out[bucket]["days"] += 1
        d = r.get("direction")
        if d in ("CALL", "PUT"):
            out[bucket]["fired"] += 1
            if (d == "CALL") == labels[str(r["date"])]:
                out[bucket]["fired_hit"] += 1
    for b in out.values():
        b["fired_hit_rate"] = round(b["fired_hit"] / b["fired"], 3) if b["fired"] else None
    return out


# ─── Journal loading ────────────────────────────────────────────────────────

def _pts(r: dict) -> float | None:
    v = r.get("realized_pnl_hkd")
    if v is None:
        return None
    return float(v) / 50.0 if r.get("contract_multiplier") else float(v)


def _direction(r: dict) -> str:
    if r.get("direction") in ("CALL", "PUT"):
        return r["direction"]
    code = str(r.get("code") or "")
    return "CALL" if len(code) > 12 and code[12] == "C" else "PUT"


def load_paired(journal_dir: Path) -> tuple[list[dict], int]:
    """FIFO pair fills->closes per code. Returns (paired, unmatched_fills)."""
    fills: dict[str, list[dict]] = defaultdict(list)
    closes: dict[str, list[dict]] = defaultdict(list)
    seen_close = set()
    for f in sorted(journal_dir.glob("trades-*.jsonl")):
        for line in open(f):
            try:
                r = json.loads(line)
            except Exception:
                continue
            code = str(r.get("code") or "")
            if not code.startswith("HK.HSI"):
                continue
            if r.get("status") == "SUBMITTED" and r.get("kind") in ("trade", None):
                fills[code].append(r)
            elif r.get("kind") == "monitor" and r.get("status") == "CLOSED":
                key = (code, r.get("order_id"))
                if key in seen_close:
                    continue
                seen_close.add(key)
                closes[code].append(r)
    paired, unmatched = [], 0
    for code, fl in fills.items():
        cl = closes.get(code, [])
        for i, fill in enumerate(fl):
            if i >= len(cl):
                unmatched += 1  # expired worthless / still open ghosts
                continue
            c = cl[i]
            paired.append({
                "code": code,
                "entry_date": str(fill.get("date") or "")[:10],
                "direction": _direction(fill),
                "strategy_id": fill.get("strategy_id"),
                "pnl_pts": _pts(c),
                "action": c.get("action"),
                "slippage": c.get("slippage_vs_trigger"),
                "strike": fill.get("strike"),
                "expiry": fill.get("expiry"),
                "entry_ask": fill.get("ask") or fill.get("mid"),
                "qty": fill.get("qty") or 1,
                "exit_date": str(c.get("date") or "")[:10],
            })
    return paired, unmatched


def load_spike_dates(iv_path: Path) -> list[date]:
    days: dict[date, float] = {}
    for line in open(iv_path):
        try:
            r = json.loads(line)
            d = date.fromisoformat(str(r["ts"])[:10])
            days[d] = max(days.get(d, 0.0), float(r["iv"]))
        except Exception:
            continue
    return sorted(d for d, v in days.items() if v >= SPIKE_IV)


def main() -> int:
    ap = argparse.ArgumentParser(description="HSI journal trade audit (read-only)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_trade_audit.json")
    args = ap.parse_args()

    import pandas as pd

    paired, unmatched = load_paired(ROOT / "memory" / "trades")
    spikes = load_spike_dates(ROOT / "data" / "processed" / "iv_history.jsonl")

    usable = []
    for p in paired:
        if p["pnl_pts"] is None or not p["entry_date"]:
            continue
        try:
            ed = date.fromisoformat(p["entry_date"])
        except ValueError:
            continue
        usable.append({**p, "bucket": spike_bucket(ed, spikes)})
    by_spike = group_stats(usable)

    slips = [float(p["slippage"]) for p in paired
             if p["action"] == "CLOSE_STOP" and isinstance(p["slippage"], (int, float))]
    slip_stats = slippage_stats(slips)

    rows = load_decisions(ROOT / "memory" / "trades")
    hsi = pd.read_parquet(ROOT / "data" / "raw" / "hsi_history.parquet")
    hsi["d"] = pd.to_datetime(hsi["date"]).dt.date
    closes = {d: float(c) for d, c in zip(hsi["d"], hsi["close"])}
    regime = regime_buckets(first_per_day(rows), next_day_labels(closes))

    payload = {
        "paired_trades": len(usable), "unmatched_fills": unmatched,
        "spike_days_iv>=0.25": len(spikes),
        "by_spike_bucket": by_spike,
        "stop_slippage": slip_stats,
        "regime_scale": regime,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1))

    print(f"paired={len(usable)} unmatched_fills={unmatched} spike_days={len(spikes)} -> {out}\n")
    print("by spike bucket (0-2d after IV>=0.25 vs clean):")
    for k, v in by_spike.items():
        print(f"  {k:22s} n={v['n']:3d} net={v['net_pts']:+8.1f}pts avg={v['avg_pts']:+6.1f} WR={v['win_rate']}")
    print(f"\nSTOP slippage vs trigger: {slip_stats}")
    print(f"\nregime scale (first-per-day): {json.dumps(regime)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
