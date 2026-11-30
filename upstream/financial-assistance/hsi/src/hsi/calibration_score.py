"""Decision calibration scoring — Phil-inspired port (frozen beliefs, offline-first).

Scores direction decisions against realized outcomes. The primary path takes
explicit win labels so it runs offline with no journal dependency; the
trade-linked helper joins journal decision rows to trade outcomes by order
linkage when available.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

EDGE_FLOORS = [0.02, 0.03, 0.05, 0.08]


def decision_to_pwin(final_prob, direction):
    """Map a direction decision to win probability. HOLD -> None (excluded)."""
    if direction == "CALL":
        return float(final_prob)
    if direction == "PUT":
        return 1.0 - float(final_prob)
    return None


def brier(pwins, wins):
    """Mean squared error between win probs and 0/1 outcomes."""
    pwins, wins = list(pwins), list(wins)
    if not pwins:
        return 0.0
    return sum((p - float(w)) ** 2 for p, w in zip(pwins, wins)) / len(pwins)


def _scored(rows):
    """Normalize decision rows to (pwin, win) pairs; skip HOLD/unlabeled."""
    out = []
    for r in rows:
        p = decision_to_pwin(r.get("final_prob", 0.5), r.get("direction"))
        if p is None or r.get("win") is None:
            continue
        out.append((p, 1 if r["win"] else 0))
    return out


def buckets(rows, n_bins=5):
    """Calibration buckets over pwin in [0,1]: n, avg predicted p, hit rate."""
    scored = _scored(rows)
    out = []
    for i in range(n_bins):
        lo, hi = i / n_bins, (i + 1) / n_bins
        cell = [(p, w) for p, w in scored if p >= lo and (p < hi or hi == 1.0)]
        n = len(cell)
        out.append({"bin": [lo, hi], "n": n,
                    "avg_p": sum(p for p, _ in cell) / n if n else None,
                    "hit_rate": sum(w for _, w in cell) / n if n else None})
    return out


def threshold_sweep(rows, floors=EDGE_FLOORS):
    """Filter to |final_prob-0.5| >= floor; report n, brier, hit_rate per floor."""
    out = []
    for f in floors:
        s = _scored([r for r in rows if abs(float(r.get("final_prob", 0.5)) - 0.5) >= f])
        n = len(s)
        out.append({"floor": f, "n": n,
                    "brier": brier([p for p, _ in s], [w for _, w in s]) if n else None,
                    "hit_rate": sum(w for _, w in s) / n if n else None})
    return out


def _outcome_win(outcome):
    """Outcome win flag: bool/int direct, or trade dict with realized_pnl_hkd > 0."""
    if isinstance(outcome, dict):
        return outcome.get("realized_pnl_hkd", 0) > 0
    return bool(outcome)


def _row_key(r):
    for k in ("order_id", "key", "id", "code"):
        if r.get(k) is not None:
            return str(r[k])
    return None


def join_trades_to_decisions(decisions, trades_by_key):
    """Attach win labels from trade outcomes keyed by order linkage.

    trades_by_key: {order_id: win-bool | trade-dict-with-realized_pnl_hkd}.
    Rows with no matching linkage stay unlabeled (win=None -> skipped by
    score_decisions). Optional: score_decisions does this join inline.
    """
    out = []
    for r in decisions:
        r = dict(r)
        if r.get("win") is None:
            o = trades_by_key.get(_row_key(r) or "")
            r["win"] = _outcome_win(o) if o is not None else None
        out.append(r)
    return out


def score_decisions(decision_rows, outcome_by_key=None):
    """Score decisions; join trade outcomes on order linkage when win absent."""
    rows = [dict(r) for r in decision_rows]
    if outcome_by_key:
        rows = join_trades_to_decisions(rows, outcome_by_key)
    s = _scored(rows)
    n = len(s)
    return {"n": n,
            "brier": brier([p for p, _ in s], [w for _, w in s]) if n else None,
            "hit_rate": sum(w for _, w in s) / n if n else None,
            "buckets": buckets(rows), "sweep": threshold_sweep(rows)}


def main():
    ap = argparse.ArgumentParser(description="Score decision calibration from rows JSON")
    ap.add_argument("--rows-json", required=True)
    a = ap.parse_args()
    data = json.loads(Path(a.rows_json).read_text())
    rows = data["rows"] if isinstance(data, dict) else data
    outcomes = data.get("outcomes") if isinstance(data, dict) else None
    print(json.dumps(score_decisions(rows, outcomes), indent=2))


if __name__ == "__main__":
    main()
