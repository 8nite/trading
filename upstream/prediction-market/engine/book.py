"""Canonical cumulative-depth book walk shared by paper and live execution."""
from __future__ import annotations

import math
from typing import Any, Dict, List


def walk_cents_book(levels: List[Dict[str, Any]], side: str, size: float,
                    limit_cents: float, *, price_key: str = "price") -> Dict[str, Any]:
    """Walk touch-outward cents levels within *limit_cents*.

    BUY lifts asks ascending while price <= limit; SELL hits bids descending
    while price >= limit. Returns consumed levels, VWAP cents and shortfall.
    The caller decides whether a shortfall is acceptable (paper/live FOK: no;
    live GTD: the resting order may still fill later).
    """
    side = str(side).upper()
    want = float(size)
    limit = float(limit_cents)
    if side not in ("BUY", "SELL") or not math.isfinite(want) or want <= 0:
        return {"taken": [], "avg_cents": None, "shortfall": want,
                "reason": "invalid side or size"}
    normalized: List[Dict[str, float]] = []
    for level in levels or []:
        try:
            price = float(level.get(price_key))
            available = float(level.get("size"))
        except (TypeError, ValueError, AttributeError):
            continue
        if math.isfinite(price) and math.isfinite(available) and available > 0:
            normalized.append({"price": price, "size": available})
    normalized.sort(key=lambda row: row["price"], reverse=(side == "SELL"))
    taken: List[Dict[str, float]] = []
    for level in normalized:
        price = level["price"]
        available = level["size"]
        if side == "BUY" and price > limit:
            break
        if side == "SELL" and price < limit:
            break
        take = min(available, want)
        taken.append({"price_cents": price, "size": take})
        want -= take
        if want <= 1e-9:
            want = 0.0
            break
    if not taken:
        return {"taken": [], "avg_cents": None, "shortfall": float(size),
                "reason": "no executable depth within limit"}
    gross = sum(row["price_cents"] * row["size"] for row in taken)
    quantity = sum(row["size"] for row in taken)
    return {"taken": taken, "avg_cents": gross / quantity,
            "shortfall": want, "reason": "" if want == 0 else "partial book"}
