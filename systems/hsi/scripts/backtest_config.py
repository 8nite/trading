#!/usr/bin/env python3
"""Counterfactual config backtest.

Replays recorded journal skips under a hypothetical config (target_dte_max +
conviction_gate.min_confidence) and scores the directional signals that would
newly trade against HSI daily forward returns.

Answers: "if we had run config X over the journal window, which extra trades
would have fired, and would their directional calls have been right?"

Method
------
Every signal run already records its decision outcome (direction, confidence,
final_prob, reason_code) in the journal, including the skips. So instead of
re-simulating the 9-signal engine (which needs live news/flow/intermarket data
we don't have historically), we replay the RECORDED decisions and toggle which
gates block them under the new config:

  - NO_EDGE        : prob in no-trade band [put_thr, call_thr] -> never unlocks
                     (we do not change the decision thresholds here).
  - NO_LIQUID_OPTION: DTE window had no tradeable expiry. Resolved per-date by
                     checking the REAL weekly expiry calendar (parsed from chain
                     snapshot strike_time + journal option codes) for any expiry
                     with DTE in [dte_min, dte_max] on the signal date.
  - CONVICTION_LOW : unlocks when recorded confidence >= new min_confidence.

A directional skip (CALL/PUT) newly TRADES under the new config iff its DTE
block is resolved AND recorded confidence >= new min_confidence.

Caveat: this replays RECORDED journal rows only (2026-06-05 onward). For pre-journal
backtests or decision-engine changes, see scripts/full_backtest.py which re-simulates
the full 9-factor engine from raw data.
weekly was listed but never snapshotted, this understates availability. In the
current journal window only three expiries were ever observed (260629, 260703,
260710); 260717 appears in no snapshot, so signals on 07-07 (where the only
listed expiry was 260710 at DTE 3) remain unresolved under any min_dte>=4.

Ground truth = HSI daily close-to-close forward return over up to max_hold_days.
Directional hit = sign(forward return) agrees with the signal direction.
Per-trade option P&L is NOT modeled (no historical bid/ask/IV for most dates);
directional hit-rate is the rigorous, assumption-light output.

Usage
-----
  .venv/bin/python scripts/backtest_config.py                 # v07a vs v07t
  .venv/bin/python scripts/backtest_config.py --dte-max 10 --conv-min 0.08
  .venv/bin/python scripts/backtest_config.py --dte-max 6 --conv-min 0.15   # v07a
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd

from hsi.config import load_settings


def load_journals(trades_dir: Path) -> list[dict]:
    rows = []
    for p in sorted(glob.glob(str(trades_dir / "trades-*.jsonl"))):
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def load_expiry_calendar(data_dir: Path, journals: list[dict]) -> list[str]:
    """Union of all observed HSI option expiries, from chain snapshot
    strike_time + option codes referenced in journals."""
    exp = set()
    for p in glob.glob(str(data_dir / "options_chain_*.parquet")):
        try:
            df = pd.read_parquet(p)
            if "strike_time" in df.columns:
                for v in pd.to_datetime(df["strike_time"]).dt.strftime("%Y-%m-%d").unique():
                    exp.add(v)
        except Exception:
            continue
    for r in journals:
        c = r.get("code")
        if c:
            m = re.search(r"HSI(\d{6})[CP]\d+", c)
            if m:
                d = m.group(1)
                exp.add(f"20{d[:2]}-{d[2:4]}-{d[4:6]}")
    return sorted(exp)


def dte_available(signal_date: str, dte_min: int, dte_max: int,
                  calendar: list[str]) -> bool:
    """True if any listed expiry has DTE in [dte_min, dte_max] on signal_date."""
    d0 = date.fromisoformat(signal_date)
    for e in calendar:
        dte = (date.fromisoformat(e) - d0).days
        if dte_min <= dte <= dte_max:
            return True
    return False


def load_closes(hsi_path: Path) -> dict[str, float]:
    df = pd.read_parquet(hsi_path)
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return dict(zip(df["date"], df["close"].astype(float))), list(df["date"])


def forward_return(closes: dict[str, float], dates: list[str], entry_date: str,
                   horizon: int) -> float | None:
    """Close-to-close forward return, entry_date close -> close `horizon`
    trading days later. None if the window is not yet in history."""
    try:
        i = dates.index(entry_date)
    except ValueError:
        return None
    j = i + horizon
    if j >= len(dates):
        return None
    a, b = closes[dates[i]], closes[dates[j]]
    return (b - a) / a


def would_trade(skip: dict, dte_min: int, dte_max: int, conv_min: float,
                calendar: list[str]) -> bool:
    """Would a directional skip newly trade under the given config?"""
    reason = skip.get("reason_code")
    conf = skip.get("confidence") or 0.0
    if reason == "NO_LIQUID_OPTION":
        if not dte_available(skip["date"], dte_min, dte_max, calendar):
            return False  # still no tradeable expiry on this date
    return conf >= conv_min


def _direction_of(s: dict) -> str | None:
    """Direction from the direction field, falling back to the option code
    (entries journal direction=None; the C/P in the code disambiguates)."""
    d = s.get("direction")
    if d in ("CALL", "PUT"):
        return d
    c = s.get("code") or ""
    m = re.search(r"HSI\d{6}([CP])\d+", c)
    return {"C": "CALL", "P": "PUT"}.get(m.group(1)) if m else None


def score_signals(signals: list[dict], closes, dates, max_hold: int) -> list[dict]:
    """Score directional signals (skips or realized trades) by forward return.
    Each signal must resolve to CALL/PUT (via direction field or option code)."""
    out = []
    for s in signals:
        d = _direction_of(s)
        if d not in ("CALL", "PUT"):
            continue
        entry = s["date"]
        ret = None
        h_used = None
        for h in range(max_hold, 0, -1):
            r = forward_return(closes, dates, entry, h)
            if r is not None:
                ret, h_used = r, h
                break
        if ret is None:
            continue
        correct = (ret < 0) if d == "PUT" else (ret > 0)
        out.append({
            "date": entry, "dir": d, "conf": s.get("confidence") or 0.0,
            "reason": s.get("reason_code", "TRADE"),
            "hold_h": h_used, "fwd_ret": ret, "correct": correct,
        })
    return out


def report(label: str, scored: list[dict], all_n: int) -> None:
    n = len(scored)
    hits = sum(1 for x in scored if x["correct"])
    print(f"\n{'='*64}\n{label}\n{'='*64}")
    print(f"  signals (would trade / realized): {all_n}")
    print(f"  scoreable (forward in history): {n}")
    if n == 0:
        print("  (none scoreable)")
        return
    hr = hits / n
    print(f"  directional hit rate: {hits}/{n} = {hr:.1%}   (random=50%)")
    by_date = defaultdict(lambda: [0, 0])
    for x in scored:
        by_date[x["date"]][1] += 1
        by_date[x["date"]][0] += int(x["correct"])
    print("  by date:")
    for dt in sorted(by_date):
        h, t = by_date[dt]
        print(f"    {dt}: {h}/{t} correct ({h/t:.0%})")
    print("  by confidence bucket:")
    for lo, hi in [(0.08, 0.15), (0.15, 0.20), (0.20, 0.30), (0.30, 1.0)]:
        m = [x for x in scored if lo <= x["conf"] < hi]
        if m:
            hh = sum(1 for x in m if x["correct"])
            print(f"    conf [{lo:.2f},{hi:.2f}): {hh}/{len(m)} correct "
                  f"({hh/len(m):.0%})  avg fwd {sum(x['fwd_ret'] for x in m)/len(m):+.2%}")
    avg_fwd = sum(x["fwd_ret"] for x in scored) / n
    print(f"  avg forward HSI return at exit: {avg_fwd:+.2%}")
    if hits == 0:
        print("  >> 0% hit rate: every directional call was WRONG.")
    elif hr < 0.5:
        print(f"  >> hit rate BELOW random.")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dte-min", type=int, default=None,
                    help="override target_dte_min (default: current config)")
    ap.add_argument("--dte-max", type=int, default=None,
                    help="override target_dte_max (default: current config)")
    ap.add_argument("--conv-min", type=float, default=None,
                    help="override conviction min_confidence (default: current)")
    ap.add_argument("--hold", type=int, default=None,
                    help="max holding days for scoring (default: config max_hold_days)")
    args = ap.parse_args()

    cfg = load_settings()["strategy"]
    dte_min = args.dte_min if args.dte_min is not None else cfg["target_dte_min"]
    dte_max = args.dte_max if args.dte_max is not None else cfg["target_dte_max"]
    conv_min = args.conv_min if args.conv_min is not None else \
        cfg["conviction_gate"]["min_confidence"]
    max_hold = args.hold if args.hold is not None else cfg["max_hold_days"]

    root = Path(__file__).resolve().parents[1]
    hsi_path = root / cfg.get("hsi_history_path", "data/raw/hsi_history.parquet")
    closes, dates = load_closes(hsi_path)
    rows = load_journals(root / "memory" / "trades")
    calendar = load_expiry_calendar(root / "data" / "raw", rows)
    skips = [r for r in rows if r.get("kind") == "skip"]
    dir_skips = [s for s in skips if s.get("direction") in ("CALL", "PUT")]
    realized = [r for r in rows if r.get("kind") is None
                and r.get("code")]  # entry orders (kind=None)

    print(f"Config under test: target_dte=[{dte_min},{dte_max}]  "
          f"conv_min={conv_min}  max_hold={max_hold}d")
    print(f"Expiry calendar (observed): {calendar}")
    print(f"Journals: {len(rows)} rows | {len(skips)} skips | "
          f"{len(dir_skips)} directional skips | {len(realized)} realized trades")
    print(f"HSI history: {dates[0]} -> {dates[-1]} ({len(dates)} bars)")

    # Baseline A: v07a as it actually ran (realized trades only — the skips
    # were all blocked by dead-zone/conviction, so they produced nothing).
    base_scored = score_signals(realized, closes, dates, max_hold)
    report("BASELINE v07a  (realized trades only; dte 4-6, conv>=0.15)",
           base_scored, len(realized))

    # Baseline B: v07a gates applied counterfactually to skips (expected 0).
    cf_a = [s for s in dir_skips if would_trade(s, dte_min, 6, 0.15, calendar)]
    report("BASELINE v07a  (skips replayed under v07a gates; expect 0)",
           score_signals(cf_a, closes, dates, max_hold), len(cf_a))

    # Config under test: skips replayed under the new gates.
    new = [s for s in dir_skips if would_trade(s, dte_min, dte_max, conv_min, calendar)]
    new_scored = score_signals(new, closes, dates, max_hold)
    report(f"CONFIG UNDER TEST  (dte [{dte_min},{dte_max}], conv>={conv_min})",
           new_scored, len(new))

    print(f"\n{'='*64}\nDELTA (test skips - baseline realized)\n{'='*64}")
    print(f"  extra directional trades unlocked by config change: {len(new)}")
    if new_scored:
        nh = sum(1 for x in new_scored if x["correct"])
        print(f"  of those scoreable: {nh}/{len(new_scored)} directionally correct")
    return 0


if __name__ == "__main__":
    sys.exit(main())
