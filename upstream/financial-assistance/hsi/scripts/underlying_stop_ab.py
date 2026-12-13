#!/usr/bin/env python3
"""Underlying-stop A/B on journal fills — read-only (2026-12-13).

Question (from trade_audit STOP-slippage tail): would stopping on the
UNDERLYING (-1.5x ATR14 adverse move, close-based) have beaten the live
premium-% stops, which fill a median 17pp past trigger?

Method: for each FIFO-paired journal fill, walk daily bars from entry to
the actual exit date. If the underlying stop triggers first, estimate the
exit premium by Black-Scholes repricing at that bar's close (IV from
iv_history, carry-forward) and compare per-contract P&L vs actual:
  - on CLOSE_STOP trades: did it cut losses earlier?
  - on TAKE/TRAIL winners: would it have false-triggered and killed them?
Daily closes only — intraday path unknown; entry underlying = entry-date
close (fills are intraday). Output /tmp/opencode/hsi_underlying_stop_ab.json.

ponytail: one rule (1.5xATR14, Oct-2026 candidate), no sweep. Live wiring
needs shadow-logged intraday triggers first — this sizes the prize only.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from sim_replay import bs_price  # noqa: E402
from trade_audit import load_paired  # noqa: E402

ATR_MULT = 1.5
ATR_WINDOW = 14


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def atr_series(bars: list[dict], window: int = ATR_WINDOW) -> dict[str, float]:
    """bars: [{date, high, low, close}] sorted -> {date: ATR} (needs window+1 bars)."""
    out: dict[str, float] = {}
    for i in range(1, len(bars)):
        trs = []
        for j in range(max(1, i - window + 1), i + 1):
            h, l, pc = bars[j]["high"], bars[j]["low"], bars[j - 1]["close"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        if len(trs) == window:
            out[bars[i]["date"]] = sum(trs) / window
    return out


def stop_index(entry_close: float, direction: str, future_closes: list[float],
               threshold_abs: float) -> int | None:
    """First i where adverse underlying move >= threshold_abs, else None."""
    for i, c in enumerate(future_closes):
        adverse = (entry_close - c) if direction == "CALL" else (c - entry_close)
        if adverse >= threshold_abs:
            return i
    return None


def summarize(rows: list[dict]) -> dict:
    """rows: [{group, actual_pts, est_pts|None}] -> per-group delta stats."""
    out = {}
    for group in sorted({r["group"] for r in rows}):
        sub = [r for r in rows if r["group"] == group]
        fired = [r for r in sub if r["est_pts"] is not None]
        out[group] = {
            "n": len(sub),
            "would_fire": len(fired),
            "actual_avg_pts": round(sum(r["actual_pts"] for r in sub) / len(sub), 1) if sub else None,
            "est_avg_pts_fired": round(sum(r["est_pts"] for r in fired) / len(fired), 1) if fired else None,
            "delta_avg_pts_fired": round(
                sum(r["est_pts"] - r["actual_pts"] for r in fired) / len(fired), 1) if fired else None,
        }
    return out


# ─── Runner ─────────────────────────────────────────────────────────────────

def load_iv_by_date(path: Path) -> dict[date, float]:
    days: dict[date, float] = {}
    for line in open(path):
        try:
            r = json.loads(line)
            d = date.fromisoformat(str(r["ts"])[:10])
            days[d] = max(days.get(d, 0.0), float(r["iv"]))
        except Exception:
            continue
    return days


def iv_on(iv_by_date: dict[date, float], d: date) -> float | None:
    cands = [k for k in iv_by_date if k <= d]
    return iv_by_date[max(cands)] if cands else None


def main() -> int:
    ap = argparse.ArgumentParser(description="Underlying-stop A/B on journal fills (read-only)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_underlying_stop_ab.json")
    ap.add_argument("--atr-mult", type=float, default=ATR_MULT)
    args = ap.parse_args()

    import pandas as pd

    bars_df = pd.read_parquet(ROOT / "data" / "raw" / "hsi_history.parquet").sort_values("date")
    bars = [{"date": str(d), "high": float(h), "low": float(l), "close": float(c)}
            for d, h, l, c in zip(bars_df["date"], bars_df["high"], bars_df["low"], bars_df["close"])]
    idx = {b["date"]: i for i, b in enumerate(bars)}
    atr = atr_series(bars)
    iv_by_date = load_iv_by_date(ROOT / "data" / "processed" / "iv_history.jsonl")

    paired, _unmatched = load_paired(ROOT / "memory" / "trades")
    rows: list[dict] = []
    skipped = 0
    for p in paired:
        try:
            ei, xi = idx[p["entry_date"]], idx[p["exit_date"]]
            strike, entry_ask = float(p["strike"]), float(p["entry_ask"])
            expiry = date.fromisoformat(str(p["expiry"])[:10])
            qty = int(p.get("qty") or 1)
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        if p["pnl_pts"] is None or xi <= ei:
            skipped += 1
            continue
        entry_atr = atr.get(p["entry_date"])
        if not entry_atr:
            skipped += 1
            continue
        entry_close = bars[ei]["close"]
        future = bars[ei + 1: xi + 1]
        hit = stop_index(entry_close, p["direction"], [b["close"] for b in future],
                         args.atr_mult * entry_atr)
        est_pts = None
        if hit is not None:
            bar = future[hit]
            bd = date.fromisoformat(bar["date"])
            iv = iv_on(iv_by_date, bd) or iv_on(iv_by_date, date.fromisoformat(p["entry_date"])) or 0.25
            t = max((expiry - bd).days, 1) / 365.0
            est_exit = bs_price(bar["close"], strike, t, iv, p["direction"] == "CALL")
            est_pts = round(est_exit - entry_ask, 2)  # per-contract points
        group = ("stops" if p["action"] == "CLOSE_STOP"
                 else "winners" if p["action"] in ("CLOSE_TAKE", "CLOSE_TRAIL")
                 else "other")
        rows.append({
            "code": p["code"], "group": group, "direction": p["direction"],
            "actual_pts": round(float(p["pnl_pts"]) / qty, 2),  # per-contract
            "est_pts": est_pts,
            "hit_bar": future[hit]["date"] if hit is not None else None,
            "exit_date": p["exit_date"],
        })

    summary = summarize(rows)
    payload = {"atr_mult": args.atr_mult, "trades_scored": len(rows), "skipped": skipped,
               "summary": summary, "rows": rows}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1))

    print(f"scored={len(rows)} skipped={skipped} atr_mult={args.atr_mult} -> {out}\n")
    for g, s in summary.items():
        print(f"{g:8s} n={s['n']:3d} would_fire={s['would_fire']:3d} "
              f"actual_avg={s['actual_avg_pts']} est_avg_fired={s['est_avg_pts_fired']} "
              f"delta_fired={s['delta_avg_pts_fired']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
