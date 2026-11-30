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

# Watcher guardrails (mirrored in scripts/watch_explore.py — keep in sync).
WATCHER_MIN_BUDGET = 1
WATCHER_MAX_BUDGET = 3
WATCHER_GAP_MIN = 30
WATCHER_GAP_MAX = 180


def load_explore_budget(journal_dir: Path, base: dict) -> dict:
    """Merge order: settings.yaml base < data/state/explore_budget.json override.

    The watcher writes the override file; only max_per_day/min_gap_minutes are
    honored, clamped to [1,3]/[30,180]. Missing or invalid file → base unchanged.
    Root is derived from the journal dir (…/memory/trades → project root).
    """
    merged = dict(base)
    try:
        root = journal_dir.resolve().parent.parent
        doc = json.loads((root / "data" / "state" / "explore_budget.json").read_text())
    except (OSError, ValueError, AttributeError):
        return merged
    if not isinstance(doc, dict):
        return merged
    try:
        merged["max_per_day"] = max(WATCHER_MIN_BUDGET,
                                    min(WATCHER_MAX_BUDGET, int(doc.get("max_per_day", merged.get("max_per_day", 1)))))
    except (TypeError, ValueError):
        pass
    try:
        merged["min_gap_minutes"] = max(WATCHER_GAP_MIN,
                                        min(WATCHER_GAP_MAX, int(doc.get("min_gap_minutes", merged.get("min_gap_minutes", 60)))))
    except (TypeError, ValueError):
        pass
    return merged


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


def is_direction_allowed(direction: str, allowed: list | tuple | set | None) -> bool:
    """PUT-only gate (2026-10-13 review: s5 CALL 1W/8L −309 vs PUT 9W/3L +518).

    `allowed` comes from settings `explore_fill.allowed_directions` (default
    both). Unknown/missing config → allow (fail-open, legacy behavior).
    """
    if not allowed:
        return True
    try:
        up = {str(d).upper() for d in allowed}
    except TypeError:
        return True
    return str(direction).upper() in up


def has_fill_today(journal_dir: Path, today: date) -> bool:
    """True if any SUBMITTED fill is already journaled for this HKT date."""
    return len(fills_today_times(journal_dir, today)) > 0


def fills_today_times(journal_dir: Path, today: date) -> list:
    """UTC datetimes of today's SUBMITTED fills (ascending). Empty on no fills."""
    from datetime import datetime, timezone

    path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("status") != "SUBMITTED" or not r.get("ts"):
            continue
        try:
            ts = datetime.fromisoformat(str(r["ts"]))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        out.append(ts)
    return sorted(out)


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
    assert is_direction_allowed("PUT", ["PUT"]) is True
    assert is_direction_allowed("CALL", ["PUT"]) is False
    assert is_direction_allowed("CALL", ["PUT", "CALL"]) is True
    assert is_direction_allowed("CALL", None) is True  # missing config → legacy

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        md = root / "memory" / "trades"
        md.mkdir(parents=True)
        assert has_fill_today(md, date(2026, 9, 4)) is False  # missing file
        assert today_decision_probs(md, date(2026, 9, 4)) == []
        md.joinpath("trades-2026-09-04.jsonl").write_text(
            '{"kind":"decision","final_prob":0.49}\n'
            '{"kind":"skip","reason_code":"NO_EDGE"}\n'
            'not json\n'
            '{"kind":null,"status":"SUBMITTED","code":"HK.X","ts":"2026-09-04T06:00:00+00:00"}\n'
            '{"kind":null,"status":"SUBMITTED","code":"HK.Y","ts":"2026-09-04T07:30:00+00:00"}\n'
            '{"kind":null,"status":"SUBMITTED","code":"HK.Z"}\n'  # no ts → counted, untimed
        )
        assert has_fill_today(md, date(2026, 9, 4)) is True
        assert today_decision_probs(md, date(2026, 9, 4)) == [0.49]
        assert has_fill_today(md, date(2026, 9, 3)) is False
        assert len(fills_today_times(md, date(2026, 9, 4))) == 2  # ts-less row untimed
        # budget override: data/state/explore_budget.json wins, clamped
        (root / "data" / "state").mkdir(parents=True)
        base = {"max_per_day": 1, "min_gap_minutes": 60}
        assert load_explore_budget(md, base) == base  # missing file → base
        (root / "data" / "state" / "explore_budget.json").write_text(
            '{"max_per_day": 9, "min_gap_minutes": 5, "reason": "t"}')
        assert load_explore_budget(md, base) == {"max_per_day": 3, "min_gap_minutes": 30}
        (root / "data" / "state" / "explore_budget.json").write_text('not json')
        assert load_explore_budget(md, base) == base  # invalid → base
    print("explore self-check: all PASS")
