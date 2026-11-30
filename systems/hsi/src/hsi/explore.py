"""Learning-budget explore fill (2026-09-04).

Guarantees ~1 evaluable paper trade per day through NO_EDGE stretches so the
system keeps producing experience data. Fires ONLY when the main sleeve
declined (HOLD) — never overrides a real signal or any safety gate (event
blackout, window, expiry, IV, risk blocks all still apply in run_signal.py).

Attribution: fills carry strategy_id s5_explore + qty 1, so S1 stats stay pure
and the dashboard groups explore P&L separately (generic sleeve grouping).

// ponytail: fixed qty + HKT time gate instead of a scheduler; add a real
// scheduler only if cron runs get irregular.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

EXPLORE_STRATEGY_ID = "s5_explore"


def day_lean(final_probs: list[float]) -> float | None:
    """Strongest directional lean of the day: prob furthest from 0.5.

    Returns None when there are no decision probs yet.
    """
    if not final_probs:
        return None
    return max(final_probs, key=lambda p: abs(p - 0.5))


def explore_direction(day_probs: list[float], fallback_prob: float) -> str:
    """CALL/PUT from the day's strongest lean (fallback: current run's prob)."""
    lean = day_lean(day_probs)
    p = fallback_prob if lean is None else lean
    return "CALL" if p > 0.5 else "PUT"


def has_fill_today(journal_dir: Path, today: date) -> bool:
    """True if any SUBMITTED fill is already journaled for this HKT date."""
    path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("status") == "SUBMITTED":
            return True
    return False


def today_decision_probs(journal_dir: Path, today: date) -> list[float]:
    """All final_probs from today's kind:'decision' rows (any sleeve)."""
    path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    probs: list[float] = []
    for line in lines:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("kind") == "decision" and r.get("final_prob") is not None:
            try:
                probs.append(float(r["final_prob"]))
            except (ValueError, TypeError):
                pass
    return probs


if __name__ == "__main__":
    import tempfile

    assert day_lean([]) is None
    assert day_lean([0.49, 0.51, 0.486]) == 0.486
    assert day_lean([0.49, 0.47]) == 0.47
    assert explore_direction([], 0.49) == "PUT"
    assert explore_direction([], 0.52) == "CALL"
    assert explore_direction([0.49, 0.52, 0.486], 0.49) == "CALL"  # day lean wins
    assert explore_direction([0.5], 0.49) == "PUT"  # exact 0.5 → PUT (below-or-at)

    with tempfile.TemporaryDirectory() as td:
        jd = Path(td)
        assert has_fill_today(jd, date(2026, 9, 4)) is False  # missing file
        assert today_decision_probs(jd, date(2026, 9, 4)) == []
        jd.joinpath("trades-2026-09-04.jsonl").write_text(
            '{"kind":"decision","final_prob":0.49}\n'
            '{"kind":"skip","reason_code":"NO_EDGE"}\n'
            'not json\n'
            '{"kind":null,"status":"SUBMITTED","code":"HK.X"}\n'
        )
        assert has_fill_today(jd, date(2026, 9, 4)) is True
        assert today_decision_probs(jd, date(2026, 9, 4)) == [0.49]
        assert has_fill_today(jd, date(2026, 9, 3)) is False
    print("explore self-check: all PASS")
