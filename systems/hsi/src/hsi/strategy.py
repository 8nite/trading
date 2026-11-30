"""Strategy: convert P(up) → concrete option trade (code, side, qty, price)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class TradeIdea:
    direction: str          # "CALL" | "PUT"
    code: str               # Futu option code
    name: str
    strike: float
    expiry: str             # yyyy-MM-dd
    delta: float | None
    bid: float | None
    ask: float | None
    mid: float | None
    spread_pct: float | None
    qty: int
    est_cost_hkd: float
    rationale: str


def pick_target_expiries(
    expiries: list[str],
    today: date | None = None,
    dte_min: int = 14,
    dte_max: int = 35,
    min_dte_floor: int | None = None,
    fallback_closest: bool = False,
) -> list[str]:
    """Return expiry dates whose DTE is in [dte_min, dte_max].

    min_dte_floor: hard lower bound from expiry_safety.min_dte. If an expiry
    falls below this, skip it entirely (gamma risk too close to expiry).
    fallback_closest: if True and no expiries match [dte_min, dte_max], return
    the closest valid expiry with dte >= min_dte_floor (useful for sleeves targeting
    longer DTEs when only weeklies are currently quoted).
    """
    today = today or date.today()
    out = []
    valid_with_dte: list[tuple[str, int]] = []
    for e in expiries:
        try:
            d = date.fromisoformat(e)
        except ValueError:
            continue
        dte = (d - today).days
        if min_dte_floor is not None and dte < min_dte_floor:
            continue
        valid_with_dte.append((e, dte))
        if dte_min <= dte <= dte_max:
            out.append(e)

    if not out and fallback_closest and valid_with_dte:
        target_mid = (dte_min + dte_max) / 2.0
        # Sort by distance to target midpoint
        valid_with_dte.sort(key=lambda x: abs(x[1] - target_mid))
        out.append(valid_with_dte[0][0])

    return out


def select_option(
    chain: pd.DataFrame,
    direction: str,
    call_target_delta: float = 0.40,
    put_target_delta: float = -0.40,
    spread_max_pct: float = 0.06,
) -> dict | None:
    """Pick the option whose delta is closest to the target. Skip if spread too wide.

    chain: rows from get_option_chain + (optionally) merged with snapshot for bid/ask.
    """
    # Normalize: chain has 'option_type' as 'CALL' or 'PUT'
    df = chain.copy()
    df = df[df["option_type"] == direction]
    if df.empty:
        return None
    if "delta" not in df.columns:
        log.warning("chain_no_delta")
        return None
    # Drop options with no real quote (bid or ask == 0 / NaN)
    if {"bid_price", "ask_price"}.issubset(df.columns):
        df = df[(df["bid_price"] > 0) & (df["ask_price"] > 0)]
    if df.empty:
        return None
    target = call_target_delta if direction == "CALL" else put_target_delta
    df["delta_err"] = (df["delta"] - target).abs()
    df = df.sort_values("delta_err")
    # Compute spread
    if {"bid_price", "ask_price"}.issubset(df.columns):
        df["mid"] = (df["bid_price"] + df["ask_price"]) / 2
        df["spread_pct"] = (df["ask_price"] - df["bid_price"]) / df["mid"].replace(0, pd.NA)
        df = df[df["spread_pct"].fillna(1) <= spread_max_pct]
    if df.empty:
        return None
    best = df.iloc[0]
    out = {
        "code": best["code"],
        "name": best.get("name", ""),
        "strike": float(best["strike_price"]),
        "expiry": str(best["strike_time"]),
        "delta": float(best["delta"]) if pd.notna(best["delta"]) else None,
        "bid": float(best.get("bid_price", 0)) if pd.notna(best.get("bid_price", 0)) else None,
        "ask": float(best.get("ask_price", 0)) if pd.notna(best.get("ask_price", 0)) else None,
        "lot_size": int(best.get("lot_size", 1)),
    }
    if out["bid"] is not None and out["ask"] is not None:
        out["mid"] = (out["bid"] + out["ask"]) / 2
        out["spread_pct"] = (out["ask"] - out["bid"]) / out["mid"] if out["mid"] else None
    return out


def build_trade_idea(
    prob_up: float,
    threshold: float,
    chain: pd.DataFrame,
    cash_hkd: float,
    max_contracts: int,
    max_position_hkd: float,
    call_target_delta: float = 0.40,
    put_target_delta: float = -0.40,
    spread_max_pct: float = 0.30,
    force_direction: str | None = None,
    confidence: float | None = None,
    conviction_min_frac: float = 0.20,
) -> TradeIdea | None:
    """If |prob_up - 0.5| > |0.5 - threshold|, size and return a TradeIdea; else None.

    force_direction: if set to "CALL" or "PUT", use that direction regardless of
        prob_up's relation to threshold. Useful when the upstream decision engine
        has multi-factor conviction but the dte-aligned model prob is on the
        other side. The prob_up is still used for sizing (higher = more size).
    confidence: 0-1 overall conviction from the decision engine. When provided,
        position size scales by conviction: a barely-over-threshold signal
        (confidence ~0.1-0.2) gets a fraction of the base size; a strong signal
        (confidence ~0.7+) gets full size. This replaces the old flat 20% sizing
        that gave a barely-over-threshold trade the same exposure as a strong one.
        Saturates at conviction_min_frac floor (default 0.2) so we never size to
        zero (still want the trade in the journal for learning even on weak reads).
    """
    if force_direction in ("CALL", "PUT"):
        direction = force_direction
    elif prob_up > threshold:
        direction = "CALL"
    elif prob_up < (1 - threshold):
        direction = "PUT"
    else:
        log.info("no_edge", prob_up=prob_up, threshold=threshold)
        return None

    opt = select_option(
        chain, direction,
        call_target_delta=call_target_delta,
        put_target_delta=put_target_delta,
        spread_max_pct=spread_max_pct,
    )
    if opt is None:
        log.warning("no_liquid_option", direction=direction)
        return None

    # HSI options are quoted in index points; contract value is in HKD via lot_size
    # For HK index options lot_size is typically 1 and price is in points.
    # Premium HKD = price * lot_size * qty
    price = opt["ask"] or opt["mid"] or 0
    cost_per_contract = price * opt["lot_size"]
    if cost_per_contract <= 0:
        return None

    # ── Sizing with conviction scaling ────────────────────────────────
    base_budget = min(max_position_hkd, cash_hkd * 0.20)  # max 20% of cash per trade
    if confidence is not None:
        # Scale by decision confidence: a strong signal (0.8) gets full budget,
        # a weak one (0.15) gets ~20% of budget. Floor at conviction_min_frac
        # so weak trades still appear in the journal for learning.
        scale = max(conviction_min_frac, min(1.0, confidence))
        budget = base_budget * scale
        log.info("sizing_conviction",
                 confidence=round(confidence, 3),
                 scale=round(scale, 3),
                 budget_hkd=round(budget),
                 base_budget_hkd=round(base_budget))
    else:
        budget = base_budget

    qty = max(1, min(max_contracts, int(budget / cost_per_contract)))
    est_cost = qty * cost_per_contract

    forced = " [forced]" if force_direction else ""
    conv = f" conf={confidence:.3f}" if confidence is not None else ""
    return TradeIdea(
        direction=direction,
        code=opt["code"],
        name=opt["name"],
        strike=opt["strike"],
        expiry=opt["expiry"],
        delta=opt["delta"],
        bid=opt["bid"],
        ask=opt["ask"],
        mid=opt.get("mid"),
        spread_pct=opt.get("spread_pct"),
        qty=qty,
        est_cost_hkd=est_cost,
        rationale=(
            f"prob_up={prob_up:.3f} threshold={threshold} "
            f"target_delta={call_target_delta if direction=='CALL' else put_target_delta}"
            f"{forced}{conv}"
        ),
    )
