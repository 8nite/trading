"""Regime-adaptive model weight — shrink the ML signal when it's been wrong.

Evidence (2026-11-14 analysis, n=2096 decisions): the HistGB model is
regime-unstable — monthly 1d-forward IC −0.27 (Sep), −0.17 (Oct), +0.79
(4 live Nov days) — while macro is positive at every horizon (+0.17…+0.21).
A static model weight bleeds through inverted months (Aug: 5 PUT stops,
−1370; lifetime expectancy −17/trade on 34% direction hit rate).

Rule (conservative — only ever shrinks, never boosts):
  scale = 1.0                               if trailing IC >= -0.05
  scale = clip(1.0 + 3 * IC, floor, 1.0)    otherwise
Fewer than min_decisions rows in the window -> 1.0 (cold start = status quo).
The scale multiplies weights['model'] before decide(); the scaled weight is
what gets journaled, so attribution stays honest. Kill switch: enabled:false.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RegimeScale:
    scale: float = 1.0
    applied: bool = False
    detail: str = ""


def model_weight_scale(
    model_probs: list[float],
    outcomes: list[float],
    *,
    min_decisions: int = 50,
    floor: float = 0.25,
    neutral_ic: float = -0.05,
) -> RegimeScale:
    """Pure: map trailing (model_prob, next-session up/down) pairs to a scale."""
    pairs = [(p, o) for p, o in zip(model_probs, outcomes)
             if p is not None and o is not None]
    n = len(pairs)
    if n < min_decisions:
        return RegimeScale(detail=f"cold start ({n} < {min_decisions})")
    import statistics
    ps = [p for p, _ in pairs]
    os_ = [o for _, o in pairs]
    try:
        mp, mo = statistics.fmean(ps), statistics.fmean(os_)
        cov = sum((p - mp) * (o - mo) for p, o in pairs)
        vp = sum((p - mp) ** 2 for p in ps)
        vo = sum((o - mo) ** 2 for o in os_)
        ic = cov / ((vp * vo) ** 0.5) if vp > 0 and vo > 0 else 0.0
    except statistics.StatisticsError:
        return RegimeScale(detail="no variance")
    if ic >= neutral_ic:
        return RegimeScale(detail=f"healthy (IC={ic:+.3f}, n={n})")
    scale = max(floor, min(1.0, 1.0 + 3.0 * ic))
    return RegimeScale(scale=scale, applied=True,
                       detail=f"inverted (IC={ic:+.3f}, n={n}) scale={scale:.2f}")


def trailing_model_pairs(journal_dir, closes, window_sessions: int = 20,
                         ) -> tuple[list[float], list[float | None]]:
    """Load (model_prob, next-session outcome) pairs from recent journals.

    closes: date -> close mapping (date objects) from hsi history.
    Outcome for a decision date = sign(next recorded close - close[date]);
    unknown (today / gap) -> None, dropped downstream by model_weight_scale.
    Only the last `window_sessions` journal files are read.
    """
    import json
    from pathlib import Path
    files = sorted(Path(journal_dir).glob("trades-*.jsonl"))[-window_sessions:]
    dates = sorted({c for c in closes})
    pos = {d: i for i, d in enumerate(dates)}
    probs: list[float] = []
    outs: list[float | None] = []
    for path in files:
        try:
            text = path.read_text()
        except OSError:
            continue
        for line in text.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") != "decision":
                continue
            sig = r.get("signals") or {}
            p = sig.get("model")
            if p is None:
                continue
            try:
                d = __import__("datetime").date.fromisoformat(str(r.get("date"))[:10])
            except ValueError:
                continue
            i = pos.get(d)
            o = None
            if i is not None and i + 1 < len(dates):
                try:
                    o = 1.0 if float(closes[dates[i + 1]]) > float(closes[d]) else 0.0
                except (KeyError, TypeError, ValueError):
                    o = None
            probs.append(float(p))
            outs.append(o)
    return probs, outs
