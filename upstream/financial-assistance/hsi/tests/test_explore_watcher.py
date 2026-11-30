"""Watcher decision tests — pure decide() + journal metrics on tmp dirs."""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from watch_explore import (  # noqa: E402
    MAX_BUDGET,
    MIN_BUDGET,
    decide,
    session_dates,
    window_metrics,
)


def _write(jd: Path, day: str, rows: list[dict]):
    p = jd / f"trades-{day}.jsonl"
    with open(p, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _decision(prob=0.49, ts="2026-10-09T01:00:00+00:00"):
    return {"kind": "decision", "strategy_id": "s1_control", "final_prob": prob, "ts": ts}


def _fill(strategy="s5_explore", ts="2026-10-09T06:00:00+00:00", code="HK.X"):
    return {"kind": "trade", "strategy_id": strategy, "status": "SUBMITTED", "ts": ts, "code": code}


def _close(pnl, oid, strategy="s5_explore", ts="2026-10-09T02:00:00+00:00"):
    return {"kind": "monitor", "status": "CLOSED", "strategy_id": strategy,
            "realized_pnl_hkd": pnl, "order_id": oid, "ts": ts, "code": "HK.X"}


def test_drought_steps_up_within_cap(tmp_path):
    assert decide({"s1_fills": 0, "s5_avg_per_day": 1.0, "s5_net": 0.0, "s5_net_n": 5}, 1) == (
        2, "drought (s1 0 fills) + explore avg 1.00/day — step up to 2")
    # capped at MAX_BUDGET
    t, _ = decide({"s1_fills": 0, "s5_avg_per_day": 1.0, "s5_net": 0.0, "s5_net_n": 5}, MAX_BUDGET)
    assert t == MAX_BUDGET


def test_s1_alive_stands_down(tmp_path):
    t, reason = decide({"s1_fills": 2, "s5_avg_per_day": 0.2, "s5_net": 0.0, "s5_net_n": 5}, 3)
    assert t == MIN_BUDGET and "stand down" in reason


def test_bleeding_pulls_back(tmp_path):
    t, reason = decide({"s1_fills": 0, "s5_avg_per_day": 1.0, "s5_net": -500.0, "s5_net_n": 10}, 3)
    assert t == MIN_BUDGET and "pull back" in reason


def test_on_target_holds(tmp_path):
    t, _ = decide({"s1_fills": 0, "s5_avg_per_day": 2.0, "s5_net": 50.0, "s5_net_n": 10}, 2)
    assert t == 2


def test_metrics_from_journal(tmp_path):
    for i, d in enumerate(["2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09"]):
        _write(tmp_path, d, [_decision(ts=f"{d}T01:00:00+00:00")])
    _write(tmp_path, "2026-10-09", [_fill(), _close(20.0, "o1"), _close(-500.0, "o2"), _close(20.0, "o1")])  # o1 dup
    dates = session_dates(tmp_path, 5)
    assert dates == ["2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09"]
    m = window_metrics(tmp_path, dates)
    assert m["s1_fills"] == 0
    assert m["s5_avg_per_day"] == 0.25
    assert m["s5_net"] == -480.0 and m["s5_net_n"] == 2  # deduped
    t, _ = decide(m, 2)
    assert t == MIN_BUDGET  # floor trips despite drought
