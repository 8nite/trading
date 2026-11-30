"""Explore-budget watcher (2026-10-09).

Tunes the s5 learning-budget fill rate within hard guardrails so the system
keeps producing experience data through s1 NO_EDGE droughts — and stands down
when the control arm is alive or explore is bleeding.

Runs once/day after close (cron 04:00 EDT weekdays). Dry-run by default;
`--apply` writes data/state/explore_budget.json, which run_signal.py prefers
over the config/settings.yaml base (clamped). Never touches qty (stays 1),
never touches s1 gates.

Guardrails (constants below):
  max_per_day in [1, 3], stepwise +-1/day, min_gap_minutes fixed 60.
  Stand down to 1 when s1 filled in-window OR s5 net < LOSS_FLOOR_HKD.
  Step up when s1 drought AND s5 avg/day < TARGET_AVG.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.config import PROJECT_ROOT, load_settings  # noqa: E402

MIN_BUDGET = 1
MAX_BUDGET = 3
GAP_MINUTES = 60
LOOKBACK_SESSIONS = 5
TARGET_AVG_PER_DAY = 1.5
LOSS_FLOOR_HKD = -400.0  # s5 net over last 10 closes below this → pull back
NET_WINDOW_CLOSES = 10

JOURNAL_DIR = PROJECT_ROOT / "memory" / "trades"
STATE_DIR = PROJECT_ROOT / "data" / "state"
BUDGET_PATH = STATE_DIR / "explore_budget.json"


def session_dates(journal_dir: Path, lookback: int) -> list[str]:
    """Last `lookback` HKT dates whose journal holds >=1 decision row."""
    out: list[str] = []
    for path in sorted(journal_dir.glob("trades-*.jsonl")):
        m = path.name[7:17]
        try:
            with open(path) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if r.get("kind") == "decision":
                        out.append(m)
                        break
        except OSError:
            continue
    return out[-lookback:]


def window_metrics(journal_dir: Path, dates: list[str]) -> dict:
    """s1 fills + s5 fills/day + s5 net over last NET_WINDOW_CLOSES closes."""
    s1_fills = 0
    s5_by_date: dict[str, int] = {d: 0 for d in dates}
    closes: list[tuple[str, float, str]] = []  # (ts, pnl, order_id)
    for d in dates:
        try:
            lines = (journal_dir / f"trades-{d}.jsonl").read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = r.get("kind")
            if kind is None or kind == "" or kind == "trade":
                if r.get("strategy_id") == "s5_explore":
                    s5_by_date[d] += 1
                else:
                    s1_fills += 1
            elif kind == "monitor" and str(r.get("status", "")).upper() == "CLOSED":
                if r.get("strategy_id") == "s5_explore" and r.get("order_id") is not None:
                    pnl = r.get("realized_pnl_hkd", r.get("realized_pnl"))
                    try:
                        closes.append((str(r.get("ts", "")), float(pnl), str(r["order_id"])))
                    except (TypeError, ValueError):
                        continue
    closes.sort()
    seen: set[str] = set()
    net = 0.0
    n = 0
    for _, pnl, oid in closes[-NET_WINDOW_CLOSES:]:
        if oid in seen:
            continue
        seen.add(oid)
        net += pnl
        n += 1
    avg = sum(s5_by_date.values()) / len(s5_by_date) if s5_by_date else 0.0
    return {"s1_fills": s1_fills, "s5_avg_per_day": avg, "s5_net": net, "s5_net_n": n}


def decide(m: dict, current: int) -> tuple[int, str]:
    """Stepwise target within [MIN_BUDGET, MAX_BUDGET]. Pure — unit-tested."""
    if m["s1_fills"] >= 1:
        return MIN_BUDGET, f"s1 alive ({m['s1_fills']} fills in window) — stand down to base"
    if m["s5_net"] < LOSS_FLOOR_HKD:
        return MIN_BUDGET, f"explore net {m['s5_net']:+.0f} < floor {LOSS_FLOOR_HKD:.0f} — pull back"
    if m["s5_avg_per_day"] < TARGET_AVG_PER_DAY:
        target = min(MAX_BUDGET, current + 1)
        return target, f"drought (s1 0 fills) + explore avg {m['s5_avg_per_day']:.2f}/day — step up to {target}"
    return current, "on target — hold"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write explore_budget.json on change (default: dry-run)")
    ap.add_argument("--lookback", type=int, default=LOOKBACK_SESSIONS)
    args = ap.parse_args()

    try:
        cfg = load_settings()
    except OSError as e:
        print(f"watch_explore: cannot load settings: {e}")
        return 2
    base = (cfg.get("strategy", {}).get("explore_fill", {}) or {})
    current = int(base.get("max_per_day", 1))
    try:
        cur_doc = json.loads(BUDGET_PATH.read_text())
        current = int(cur_doc.get("max_per_day", current))
    except (OSError, ValueError, AttributeError):
        pass

    dates = session_dates(JOURNAL_DIR, args.lookback)
    if not dates:
        print("watch_explore: no decision sessions found — no change")
        return 0
    m = window_metrics(JOURNAL_DIR, dates)
    target, reason = decide(m, current)
    target = max(MIN_BUDGET, min(MAX_BUDGET, target))
    verdict = (
        f"sessions={len(dates)} s1_fills={m['s1_fills']} "
        f"s5_avg={m['s5_avg_per_day']:.2f}/day s5_net={m['s5_net']:+.0f}(n={m['s5_net_n']}) "
        f"budget {current}->{target} :: {reason}"
    )
    if target == current:
        print(f"watch_explore HOLD :: {verdict}")
        return 0
    if not args.apply:
        print(f"watch_explore DRY-RUN (use --apply) :: {verdict}")
        return 0
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    BUDGET_PATH.write_text(json.dumps({
        "max_per_day": target,
        "min_gap_minutes": GAP_MINUTES,
        "reason": reason,
        "metrics": m,
        "window_sessions": dates,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, indent=2) + "\n")
    print(f"watch_explore APPLIED :: {verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
