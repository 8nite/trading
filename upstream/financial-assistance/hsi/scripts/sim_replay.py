#!/usr/bin/env python3
"""3-month HSI options replay — per-sleeve construction economics (Realism v2).

Evaluates candidate strategy sleeves ([[hsi-multi-strategy-plan-2026-08-17]])
over the trailing 3 months on historical HSI data, using Black-Scholes
synthetic option pricing + realistic measured costs and execution realism.

Upgrades in Realism v2 (architecture A1):
  1. Bar-gap stop-fill rule: when a bar opens beyond the stop trigger, fill
     at the bar's open (worse than trigger), not the trigger price.
  2. Probabilistic slippage: seeded per-fill draws calibrated to the journal-
     measured stop-slippage distribution (-26%..-84% tail) and entry markup
     (+0.6%..+7.8%).
  3. Seed determinism & sweep mode: identical --seed reproduces output bit-for-
     bit; sweep mode reports per-sleeve PF spread and calibrated draw distributions.
  4. Old-vs-new comparison mode: side-by-side comparison of old vs new realism
     with promotion verdicts against the promotion bar (net PF > 1.3 under pessimistic draws).

Window: 2026-05-17 -> today (3 months). Data:
  - daily HSI OHLC: data/raw/hsi_history.parquet (real)
  - IV proxy: data/processed/iv_history.jsonl where present (Jun 10+);
    realized-vol (20d ann.) fallback before that
  - option prices: Black-Scholes synthesized. Direction signals: journal
    decision rows where they exist (Jun 5+), mechanical 20d-MA trend filter otherwise.

Sleeves:
  S1 control      naked long 4-11 DTE ~40d — current v07 rules (the loser).
  S2 spread       defined-risk 30-45 DTE 30/20d debit spread (research fix).
  S4 iv-sell      sell 30-45 DTE 30/20d credit spread when IV pct >= 0.75
                  (VRP on what are today IV_EXTREME no-trade days).

Run:
  uv run python scripts/sim_replay.py [--period 93] [--seed 42] [--pessimistic-slippage]
  uv run python scripts/sim_replay.py --old-realism --json
  uv run python scripts/sim_replay.py --compare
  uv run python scripts/sim_replay.py --sweep 1,2,3,4,5 --pessimistic-slippage
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hsi.config import load_settings  # noqa: E402

# HSI option multiplier in the paper journal's convention: 1 index point =
# 1 HKD per contract (lot_size 1). Spreads use 1 contract per leg.
MULT = 1.0
R = 0.02  # risk-free rate for BS

# Calibrated journal-measured slippage bounds
ENTRY_MARKUP_MIN = 0.006   # +0.6%
ENTRY_MARKUP_MAX = 0.078   # +7.8%
STOP_SLIPPAGE_MIN = -0.84  # -84%
STOP_SLIPPAGE_MAX = -0.26  # -26%
PROMOTION_PF_BAR = 1.3


def _monthly_expiry(y: int, m: int) -> date:
    """Last business day of the month for standard HSI monthly expiry."""
    d = date(y, m, 1)
    nxt = (date(y, m, 28) + timedelta(days=4)).replace(day=1)
    d0 = nxt - timedelta(days=1)
    while d0.weekday() >= 5:
        d0 -= timedelta(days=1)
    return d0


def _weekly_expiry(d: date) -> date:
    """Next Friday on/after d (HSI weekly expiries settle Friday)."""
    d0 = d + timedelta(days=(4 - d.weekday()) % 7)
    return d0


def bs_price(S: float, K: float, T: float, sigma: float, is_call: bool) -> float:
    """Black-Scholes premium in index points."""
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return 0.0
    d1 = (math.log(S / K) + (R + 0.5 * sigma**2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    from scipy.stats import norm
    if is_call:
        return S * norm.cdf(d1) - K * math.exp(-R * T) * norm.cdf(d2)
    return K * math.exp(-R * T) * norm.cdf(-d2) - S * norm.cdf(-d1)


def bs_delta(S: float, K: float, T: float, sigma: float, is_call: bool) -> float:
    """Black-Scholes delta."""
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return 0.0
    from scipy.stats import norm
    d1 = (math.log(S / K) + (R + 0.5 * sigma**2) * T) / (sigma * math.sqrt(T))
    return norm.cdf(d1) if is_call else norm.cdf(d1) - 1


def strike_for_delta(S: float, T: float, sigma: float, is_call: bool, target_delta: float) -> float:
    """Bisect strike for a target |delta| (target_delta signed: + for calls)."""
    target = abs(target_delta) * (1 if is_call else -1)
    lo, hi = S * 0.3, S * 2.0
    for _ in range(60):
        mid = (lo + hi) / 2
        d = bs_delta(S, mid, T, sigma, is_call)
        if (d - target) * (bs_delta(S, lo, T, sigma, is_call) - target) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def realized_vol_20d(closes: np.ndarray) -> float:
    """Annualized 20-day realized volatility."""
    if len(closes) < 21:
        return 0.25
    r = np.diff(np.log(closes[-21:]))
    return float(np.std(r) * np.sqrt(252))


@dataclass
class Trade:
    sleeve: str
    enter_date: date
    exit_date: date
    direction: str
    entry: float        # net debit/credit per spread (or premium for long)
    exit: float         # net realized exit price/liability
    trigger_price: float # unadjusted trigger price
    gap_at_open: bool   # True if exit bar opened beyond trigger
    slippage_draw: float | None # realized slippage draw on exit
    pnl: float          # points * MULT * qty
    pnl_pct: float
    reason: str


@dataclass
class SlippageStats:
    count: int
    min: float
    max: float
    mean: float
    median: float
    p25: float
    p75: float
    band: str
    in_calibrated_band: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "min": round(self.min, 4),
            "max": round(self.max, 4),
            "mean": round(self.mean, 4),
            "median": round(self.median, 4),
            "p25": round(self.p25, 4),
            "p75": round(self.p75, 4),
            "band": self.band,
            "in_calibrated_band": self.in_calibrated_band,
        }


def compute_slippage_stats(draws: list[float], band_min: float = STOP_SLIPPAGE_MIN, band_max: float = STOP_SLIPPAGE_MAX) -> SlippageStats:
    if not draws:
        return SlippageStats(
            count=0, min=0.0, max=0.0, mean=0.0, median=0.0, p25=0.0, p75=0.0,
            band=f"[{band_min:.0%}, {band_max:.0%}]", in_calibrated_band=True,
        )
    arr = np.array(draws)
    in_band = bool(np.all(arr >= band_min - 1e-9) and np.all(arr <= band_max + 1e-9))
    return SlippageStats(
        count=len(draws),
        min=float(np.min(arr)),
        max=float(np.max(arr)),
        mean=float(np.mean(arr)),
        median=float(np.median(arr)),
        p25=float(np.percentile(arr, 25)),
        p75=float(np.percentile(arr, 75)),
        band=f"[{band_min:.0%}, {band_max:.0%}]",
        in_calibrated_band=in_band,
    )


@dataclass
class SleeveResult:
    sleeve: str
    trades: list[Trade]
    net_pnl: float
    win_rate: float
    avg_win: float
    avg_loss: float
    expectancy: float
    avg_day_pnl: float
    max_dd: float
    profit_factor: float
    realism_model: str = "v2"
    gap_fill_rule: bool = True
    slippage_model: str = "probabilistic"
    slippage_draws: list[float] = field(default_factory=list)
    slippage_distribution: SlippageStats | None = None
    promotion_verdict: str = "FAIL"
    exit_quality_enabled: bool = False
    giveback_closes: int = 0
    throttled_exits: int = 0


def _run_sleeve(
    sleeve: str,
    dates: list[date],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    iv_by_date: dict[date, float],
    iv_pct_by_date: dict[date, float],
    decisions: dict[date, str],
    signals: dict[date, str],
    entry_slip: float,
    exit_slip: float,
    max_hold_days: int,
    realism_model: str = "v2",
    gap_fill_rule: bool = True,
    pessimistic_slippage: bool = True,
    rng: np.random.RandomState | None = None,
    exit_quality_enabled: bool = False,
    min_hold_minutes: float = 90.0,
    bypass_loss_pct: float = -0.03,
    bypass_gain_pct: float = 0.08,
    giveback_arm_pct: float = 0.05,
    giveback_pct: float = 0.40,
    noise_band_enabled: bool = True,
    noise_band_min_pct: float = -0.02,
    noise_band_max_pct: float = 0.03,
    noise_band_max_hold_hours: float = 3.0,
    # ── Sweep-axis params (m3-hsi-sweeps). Defaults reproduce the pre-M3
    #    hardcoded literals exactly, so legacy behavior is bit-identical. ──
    s1_stop_pct: float = -0.25,          # S1 stop trigger vs entry premium
    s1_take_pct: float = 0.50,           # S1 take-profit trigger vs entry premium
    s1_delta: float = 0.40,              # S1 target |delta| for the naked leg
    s1_dte_min: int = 4,                 # S1 weekly expiry band
    s1_dte_max: int = 11,
    s1_iv_block_pct: float = 1.01,       # S1 buyer IV gate: block entries at iv_pct >= this (1.01 disables)
    dte_min: int = 30,                   # S2/S4 monthly expiry band
    dte_max: int = 45,
    s2_long_delta: float = 0.30,         # S2 debit-spread long-leg |delta|
    s2_short_delta: float = 0.20,        # S2 debit-spread short-leg |delta|
    s4_iv_block_pct: float = 0.75,       # S4 sell gate: require iv_pct >= this
    s4_iv_reduce_pct: float = 1.01,      # S4 reduce band floor: iv_pct >= this (but < block) -> half-size (1.01 disables)
    s4_iv_reduce_size: float = 0.5,      # S4 position size multiplier inside the reduce band
    s4_long_delta: float = -0.20,        # S4 credit-spread long-leg delta (signed)
    s4_short_delta: float = -0.30,       # S4 credit-spread short-leg delta (signed)
) -> tuple[list[Trade], list[float], int, int]:
    """Runs single sleeve simulation with optional v2 gap-fill, slippage, and exit-quality models."""
    if rng is None:
        rng = np.random.RandomState(42)

    trades: list[Trade] = []
    stop_slippage_draws: list[float] = []
    open_pos: dict[str, dict] = {}
    pos_key = 0
    giveback_closes_count = 0
    throttled_count = 0

    for i, d in enumerate(dates):
        S_c = float(closes[i])
        S_o = float(opens[i])
        iv = iv_by_date.get(d)
        if iv is None or iv <= 0:
            iv = realized_vol_20d(closes[max(0, i - 21):i + 1])
        iv_pct = iv_pct_by_date.get(d, 0.5)

        # Monthly expiry for S2/S4 (sweepable DTE band, default 30-45)
        exp_month = None
        for m in (d.month, d.month + 1):
            mm = (m - 1) % 12 + 1
            yy = d.year + (1 if m > 12 else 0)
            e = _monthly_expiry(yy, mm)
            dte = (e - d).days
            if dte_min <= dte <= dte_max:
                exp_month = e
                break

        # Weekly expiry for S1 (sweepable band, default 4-11 DTE)
        exp_week = None
        for offset in range(0, 21):
            e = _weekly_expiry(d + timedelta(days=offset))
            dte = (e - d).days
            if s1_dte_min <= dte <= s1_dte_max:
                exp_week = e
                break

        now_open = len(open_pos)
        if now_open == 0:
            # ---- Entries ----
            if sleeve == "s1_control" and exp_week:
                sig = decisions.get(d) or signals.get(d)
                # Sweep axis: buyer-side IV gate (default 1.01 = disabled, legacy behavior).
                if iv_pct >= s1_iv_block_pct:
                    continue
                if sig in ("CALL", "PUT"):
                    T = (exp_week - d).days / 365.0
                    is_call = sig == "CALL"
                    K = strike_for_delta(S_c, T, iv, is_call, s1_delta)
                    mid = bs_price(S_c, K, T, iv, is_call)
                    actual_entry_slip = rng.uniform(ENTRY_MARKUP_MIN, ENTRY_MARKUP_MAX) if realism_model == "v2" else entry_slip
                    entry = mid * (1 + actual_entry_slip)
                    pos_key += 1
                    open_pos[f"s1_{pos_key}"] = {
                        "dir": sig, "entry": entry, "strike": K,
                        "expiry": exp_week, "enter": d, "mult": 1.0,
                        "stop_trigger": entry * (1 + s1_stop_pct),  # sweepable stop vs premium
                        "take_pct": s1_take_pct,                    # sweepable take vs premium
                    }

            elif sleeve in ("s2_spread", "s4_ivsell") and exp_month:
                sig = decisions.get(d) or signals.get(d)
                if sleeve == "s4_ivsell":
                    sig = "PUT"
                    # Sweep axes: block threshold (default 0.75) + reduce band
                    # (iv_pct in [reduce_pct, block_pct) -> half-size entry,
                    # mirroring the live runner's iv_gate_reduce sizing).
                    if s4_iv_reduce_pct <= iv_pct < s4_iv_block_pct:
                        s4_entry_size_mult = s4_iv_reduce_size
                    elif iv_pct >= s4_iv_block_pct:
                        s4_entry_size_mult = 1.0
                    else:
                        continue
                else:
                    s4_entry_size_mult = 1.0
                    if sig not in ("CALL", "PUT"):
                        continue

                T = (exp_month - d).days / 365.0
                is_call = sig == "CALL"
                actual_entry_slip = rng.uniform(ENTRY_MARKUP_MIN, ENTRY_MARKUP_MAX) if realism_model == "v2" else entry_slip

                if sleeve == "s2_spread":
                    K_buy = strike_for_delta(S_c, T, iv, is_call, s2_long_delta)
                    K_sell = strike_for_delta(S_c, T, iv, is_call, s2_short_delta)
                    if abs(K_buy - K_sell) >= 1:
                        p_buy = bs_price(S_c, K_buy, T, iv, is_call) * (1 + actual_entry_slip)
                        p_sell = bs_price(S_c, K_sell, T, iv, is_call) * (1 - actual_entry_slip)
                        net = (p_buy - p_sell) * s4_entry_size_mult
                        if net > 0:
                            pos_key += 1
                            open_pos[f"s2_{pos_key}"] = {
                                "dir": sig, "entry": net, "strike": (K_buy, K_sell),
                                "expiry": exp_month, "enter": d,
                                "mult": 1.0, "max_profit": abs(K_buy - K_sell) * 1.0 * s4_entry_size_mult,
                                "stop_trigger": net * 0.50,  # 50% stop loss
                            }
                else:  # s4_ivsell: short put credit spread
                    K_buy = strike_for_delta(S_c, T, iv, False, s4_long_delta)
                    K_sell = strike_for_delta(S_c, T, iv, False, s4_short_delta)
                    if abs(K_buy - K_sell) >= 1:
                        p_buy = bs_price(S_c, K_buy, T, iv, False) * (1 + actual_entry_slip)
                        p_sell = bs_price(S_c, K_sell, T, iv, False) * (1 - actual_entry_slip)
                        credit_per_unit = p_sell - p_buy
                        net = credit_per_unit * s4_entry_size_mult  # credit received
                        if net > 0:
                            pos_key += 1
                            open_pos[f"s4_{pos_key}"] = {
                                "dir": "SELL_PUT", "entry": net, "strike": (K_buy, K_sell),
                                "expiry": exp_month, "enter": d,
                                "mult": s4_entry_size_mult, "max_profit": net,
                                # Store the per-unit stop and scale it with the
                                # position below, just like the spread liability.
                                "stop_trigger": credit_per_unit * 3.0,  # per-unit liability = 3x credit
                            }

        # ---- Manage open positions ----
        for key in list(open_pos.keys()):
            p = open_pos[key]
            if d == p["enter"]:
                continue

            T = (p["expiry"] - d).days / 365.0
            if T <= 0:
                # Expired position
                exit_price = 0.0
                trades.append(Trade(
                    sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction=p.get("dir", "?"),
                    entry=p["entry"], exit=exit_price, trigger_price=0.0, gap_at_open=False,
                    slippage_draw=None, pnl=-p["entry"] * MULT, pnl_pct=-1.0, reason="EXPIRED",
                ))
                del open_pos[key]
                continue

            if sleeve == "s1_control":
                K = p["strike"]
                is_call = p["dir"] == "CALL"
                stop_trig = p["stop_trigger"]

                # 1. Check open bar for gap-through
                bs_open = bs_price(S_o, K, T, iv, is_call)
                bs_close = bs_price(S_c, K, T, iv, is_call)
                p_open = bs_open * (1 - exit_slip)
                p_close = bs_close * (1 - exit_slip)
                is_gapped_stop = bs_open <= stop_trig

                # Exit quality tracking
                if exit_quality_enabled:
                    peak = max(p.get("peak_price", p["entry"]), p_open, p_close)
                    p["peak_price"] = peak
                    peak_pnl = (peak - p["entry"]) / p["entry"] if p["entry"] > 0 else 0.0
                    if not p.get("giveback_armed", False) and peak_pnl >= giveback_arm_pct:
                        p["giveback_armed"] = True
                    giveback_armed = bool(p.get("giveback_armed", False))
                    pnl_c = (p_close - p["entry"]) / p["entry"] if p["entry"] > 0 else 0.0
                    giveback_frac = (peak_pnl - pnl_c) / peak_pnl if (giveback_armed and peak_pnl > 0) else 0.0
                    giveback_triggered = giveback_armed and (giveback_frac >= giveback_pct)
                else:
                    giveback_triggered = False

                cand_reason = None
                cand_raw_exit = 0.0
                cand_gap_flag = False

                # Use the selected take percentage for both the trigger and the
                # close-side fill. At the default 0.50 this remains 1.50x entry.
                take_trig = p["entry"] * (1 + p["take_pct"])
                if is_gapped_stop or p_close <= stop_trig:
                    if is_gapped_stop and realism_model == "v2" and gap_fill_rule:
                        cand_raw_exit = p_open  # fills at bar open (worse than trigger)
                        cand_gap_flag = True
                    else:
                        cand_raw_exit = stop_trig  # fills at trigger
                        cand_gap_flag = False
                    cand_reason = "STOP"
                elif p_open >= take_trig:
                    cand_raw_exit = p_open
                    cand_gap_flag = False
                    cand_reason = "TAKE"
                elif p_close >= take_trig:
                    cand_raw_exit = take_trig
                    cand_gap_flag = False
                    cand_reason = "TAKE"
                elif exit_quality_enabled and giveback_triggered:
                    cand_raw_exit = p_close
                    cand_gap_flag = False
                    cand_reason = "GIVEBACK"
                elif (p["expiry"] - d).days <= 4:
                    cand_raw_exit = p_close
                    cand_gap_flag = False
                    cand_reason = "DTE_URGENCY"
                elif (d - p["enter"]).days >= max_hold_days:
                    cand_raw_exit = p_close
                    cand_gap_flag = False
                    cand_reason = "TIME"

                if cand_reason is not None:
                    blocked = False
                    pnl_cand = (cand_raw_exit - p["entry"]) / p["entry"] if p["entry"] else 0.0
                    days_held = (d - p["enter"]).days

                    if exit_quality_enabled:
                        hold_minutes = days_held * 390.0
                        if hold_minutes < min_hold_minutes:
                            if not (pnl_cand <= bypass_loss_pct or pnl_cand >= bypass_gain_pct):
                                blocked = True
                                throttled_count += 1
                        if not blocked and noise_band_enabled:
                            hold_hours = days_held * 6.5
                            if noise_band_min_pct <= pnl_cand <= noise_band_max_pct and hold_hours < noise_band_max_hold_hours:
                                blocked = True
                                throttled_count += 1

                    if not blocked:
                        if cand_reason == "GIVEBACK":
                            giveback_closes_count += 1
                        # Draw slippage
                        if cand_reason == "STOP" and realism_model == "v2":
                            draw = float(rng.uniform(STOP_SLIPPAGE_MIN, STOP_SLIPPAGE_MAX)) if pessimistic_slippage else -abs(exit_slip)
                            stop_slippage_draws.append(draw)
                            if pessimistic_slippage:
                                exit_price = max(0.0, cand_raw_exit * (1 + draw))  # draw is negative
                            else:
                                # Non-pessimistic mode: cand_gap_flag already has exit_slip applied in p_open.
                                # Apply flat slip once (avoiding double-application on gap fills).
                                exit_price = cand_raw_exit if cand_gap_flag else max(0.0, cand_raw_exit * (1 + draw))
                        else:
                            draw = None
                            exit_price = cand_raw_exit

                        pnl = (exit_price - p["entry"]) * MULT
                        pnl_pct = (exit_price - p["entry"]) / p["entry"] if p["entry"] else 0.0
                        trig_price = stop_trig if cand_reason == "STOP" else (p["entry"] * (1 + p["take_pct"]) if cand_reason == "TAKE" else cand_raw_exit)
                        trades.append(Trade(
                            sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction=p["dir"],
                            entry=p["entry"], exit=exit_price, trigger_price=trig_price,
                            gap_at_open=cand_gap_flag, slippage_draw=draw, pnl=pnl, pnl_pct=pnl_pct, reason=cand_reason,
                        ))
                        del open_pos[key]

            elif sleeve == "s2_spread":
                Kb, Ks = p["strike"]
                is_call = p["dir"] == "CALL"
                stop_trig = p["stop_trigger"]

                raw_exit_o = bs_price(S_o, Kb, T, iv, is_call) - bs_price(S_o, Ks, T, iv, is_call)
                pb_o = bs_price(S_o, Kb, T, iv, is_call) * (1 - exit_slip)
                ps_o = bs_price(S_o, Ks, T, iv, is_call) * (1 + exit_slip)
                exit_o = pb_o - ps_o

                pb_c = bs_price(S_c, Kb, T, iv, is_call) * (1 - exit_slip)
                ps_c = bs_price(S_c, Ks, T, iv, is_call) * (1 + exit_slip)
                exit_c = pb_c - ps_c

                is_gapped_stop = raw_exit_o <= stop_trig

                if is_gapped_stop or exit_c <= stop_trig:
                    if is_gapped_stop and realism_model == "v2" and gap_fill_rule:
                        raw_exit = max(0.0, exit_o)
                        gap_flag = True
                    else:
                        raw_exit = stop_trig
                        gap_flag = False

                    if realism_model == "v2":
                        draw = float(rng.uniform(STOP_SLIPPAGE_MIN, STOP_SLIPPAGE_MAX)) if pessimistic_slippage else -abs(exit_slip)
                        stop_slippage_draws.append(draw)
                        if pessimistic_slippage:
                            exit_price = max(0.0, raw_exit * (1 + draw))
                        else:
                            # Non-pessimistic mode: gap_flag already has exit_slip applied in exit_o
                            exit_price = raw_exit if gap_flag else max(0.0, raw_exit * (1 + draw))
                    else:
                        draw = None
                        exit_price = raw_exit

                    pnl = (exit_price - p["entry"]) * MULT
                    pnl_pct = (exit_price - p["entry"]) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction=p["dir"],
                        entry=p["entry"], exit=exit_price, trigger_price=stop_trig,
                        gap_at_open=gap_flag, slippage_draw=draw, pnl=pnl, pnl_pct=pnl_pct, reason="STOP2X",
                    ))
                    del open_pos[key]

                elif exit_c >= p["entry"] + p["max_profit"] * 0.5:
                    exit_price = exit_c
                    pnl = (exit_price - p["entry"]) * MULT
                    pnl_pct = (exit_price - p["entry"]) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction=p["dir"],
                        entry=p["entry"], exit=exit_price, trigger_price=p["entry"] + p["max_profit"] * 0.5,
                        gap_at_open=False, slippage_draw=None, pnl=pnl, pnl_pct=pnl_pct, reason="TAKE50",
                    ))
                    del open_pos[key]

                elif (p["expiry"] - d).days <= 21:
                    exit_price = exit_c
                    pnl = (exit_price - p["entry"]) * MULT
                    pnl_pct = (exit_price - p["entry"]) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction=p["dir"],
                        entry=p["entry"], exit=exit_price, trigger_price=exit_c,
                        gap_at_open=False, slippage_draw=None, pnl=pnl, pnl_pct=pnl_pct, reason="21DTE",
                    ))
                    del open_pos[key]

            else:  # s4_ivsell credit spread
                Kb, Ks = p["strike"]
                # p["entry"] is already the size-adjusted credit, while the
                # stored stop is per-unit. Apply the same multiplier to the
                # trigger and each liability so reduced positions are truly
                # half-size on both entry and exit.
                stop_trig = p["stop_trigger"] * p["mult"]

                raw_liability_o = (bs_price(S_o, Ks, T, iv, False) - bs_price(S_o, Kb, T, iv, False)) * p["mult"]
                pb_o = bs_price(S_o, Kb, T, iv, False) * (1 - exit_slip)
                ps_o = bs_price(S_o, Ks, T, iv, False) * (1 + exit_slip)
                liability_o = (ps_o - pb_o) * p["mult"]

                pb_c = bs_price(S_c, Kb, T, iv, False) * (1 - exit_slip)
                ps_c = bs_price(S_c, Ks, T, iv, False) * (1 + exit_slip)
                liability_c = (ps_c - pb_c) * p["mult"]

                is_gapped_stop = raw_liability_o >= stop_trig

                if is_gapped_stop or liability_c >= stop_trig:
                    if is_gapped_stop and realism_model == "v2" and gap_fill_rule:
                        raw_liability = liability_o
                        gap_flag = True
                    else:
                        raw_liability = stop_trig
                        gap_flag = False

                    if realism_model == "v2":
                        draw = float(rng.uniform(STOP_SLIPPAGE_MIN, STOP_SLIPPAGE_MAX)) if pessimistic_slippage else -abs(exit_slip)
                        stop_slippage_draws.append(draw)
                        if pessimistic_slippage:
                            slipped_liability = raw_liability * (1 + abs(draw))
                        else:
                            # Non-pessimistic mode: gap_flag already has exit_slip applied in liability_o
                            slipped_liability = raw_liability if gap_flag else raw_liability * (1 + abs(draw))
                    else:
                        draw = None
                        slipped_liability = raw_liability

                    pnl = (p["entry"] - slipped_liability) * MULT
                    pnl_pct = (p["entry"] - slipped_liability) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction="SELL_PUT",
                        entry=p["entry"], exit=slipped_liability, trigger_price=stop_trig,
                        gap_at_open=gap_flag, slippage_draw=draw, pnl=pnl, pnl_pct=pnl_pct, reason="STOP2X",
                    ))
                    del open_pos[key]

                elif liability_c <= p["entry"] * 0.5:
                    exit_liability = liability_c
                    pnl = (p["entry"] - exit_liability) * MULT
                    pnl_pct = (p["entry"] - exit_liability) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction="SELL_PUT",
                        entry=p["entry"], exit=exit_liability, trigger_price=p["entry"] * 0.5,
                        gap_at_open=False, slippage_draw=None, pnl=pnl, pnl_pct=pnl_pct, reason="TAKE50",
                    ))
                    del open_pos[key]

                elif (p["expiry"] - d).days <= 21:
                    exit_liability = liability_c
                    pnl = (p["entry"] - exit_liability) * MULT
                    pnl_pct = (p["entry"] - exit_liability) / p["entry"] if p["entry"] else 0.0
                    trades.append(Trade(
                        sleeve=sleeve, enter_date=p["enter"], exit_date=d, direction="SELL_PUT",
                        entry=p["entry"], exit=exit_liability, trigger_price=liability_c,
                        gap_at_open=False, slippage_draw=None, pnl=pnl, pnl_pct=pnl_pct, reason="21DTE",
                    ))
                    del open_pos[key]

    # Force-close any position still open at end of window
    for key, p in open_pos.items():
        trades.append(Trade(
            sleeve=sleeve, enter_date=p["enter"], exit_date=dates[-1], direction=p.get("dir", "?"),
            entry=p["entry"], exit=p["entry"], trigger_price=p["entry"], gap_at_open=False,
            slippage_draw=None, pnl=0.0, pnl_pct=0.0, reason="END_OF_WINDOW",
        ))

    return trades, stop_slippage_draws, giveback_closes_count, throttled_count


def _signal_from_trend(closes: np.ndarray, dates: list[date]) -> dict[date, str]:
    """Mechanical 20d-MA trend filter for days without journal decisions."""
    out: dict[date, str] = {}
    for i in range(len(closes)):
        d = dates[i]
        if i < 20:
            out[d] = "HOLD"
            continue
        ma = float(np.mean(closes[i - 20:i]))
        r5 = (closes[i] - closes[i - 5]) / closes[i - 5] if i >= 5 else 0
        if closes[i] > ma and r5 > 0:
            out[d] = "CALL"
        elif closes[i] < ma and r5 < 0:
            out[d] = "PUT"
        else:
            out[d] = "HOLD"
    return out


def run_simulation(
    period: int = 93,
    entry_slip: float = 0.02,
    exit_slip: float = 0.02,
    max_hold_days: int = 4,
    no_s1: bool = False,
    realism_model: str = "v2",
    gap_fill_rule: bool = True,
    pessimistic_slippage: bool = True,
    seed: int = 42,
    exit_quality_enabled: bool | None = None,
    min_hold_minutes: float = 90.0,
    bypass_loss_pct: float = -0.03,
    bypass_gain_pct: float = 0.08,
    giveback_arm_pct: float = 0.05,
    giveback_pct: float = 0.40,
    noise_band_enabled: bool = True,
    noise_band_min_pct: float = -0.02,
    noise_band_max_pct: float = 0.03,
    noise_band_max_hold_hours: float = 3.0,
    iv_series_override: list[tuple[date, float]] | None = None,
    # Sweep-axis pass-through (m3-hsi-sweeps); defaults == pre-M3 literals.
    s1_stop_pct: float = -0.25,
    s1_take_pct: float = 0.50,
    s1_delta: float = 0.40,
    s1_dte_min: int = 4,
    s1_dte_max: int = 11,
    s1_iv_block_pct: float = 1.01,
    dte_min: int = 30,
    dte_max: int = 45,
    s2_long_delta: float = 0.30,
    s2_short_delta: float = 0.20,
    s4_iv_block_pct: float = 0.75,
    s4_iv_reduce_pct: float = 1.01,
    s4_iv_reduce_size: float = 0.5,
    s4_long_delta: float = -0.20,
    s4_short_delta: float = -0.30,
    hsi_history_override: str | None = None,
    journal_dir_override: str | None = None,
) -> tuple[list[SleeveResult], int, date, date]:
    """Executes full replay across configured sleeves and returns results."""
    cfg = load_settings()
    eq_cfg = (cfg.get("exit_quality") or cfg.get("strategy", {}).get("exit_quality") or {})
    if exit_quality_enabled is None:
        exit_quality_enabled = bool(eq_cfg.get("enabled", False))

    hsi_path = Path(cfg["data"]["hsi_history_path"])
    if hsi_history_override:
        # Flag-gated frozen-data path (m3-hsi-sweeps): pins the parquet so the
        # sliding window cannot shift mid-campaign when live collectors append
        # bars. Default (None) keeps the configured live path unchanged.
        hp = Path(hsi_history_override)
        if not hp.is_absolute():
            hp = ROOT / hp
        hsi_path = hp
    hsi = pd.read_parquet(hsi_path)
    hsi["date"] = pd.to_datetime(hsi["date"])
    hsi = hsi.sort_values("date").reset_index(drop=True)
    hsi["d"] = hsi["date"].dt.date
    end = hsi["d"].iloc[-1]
    start = end - timedelta(days=period)
    hsi = hsi[hsi["d"] >= start].reset_index(drop=True)

    closes = hsi["close"].to_numpy(dtype=float)
    opens = hsi["open"].to_numpy(dtype=float)
    highs = hsi["high"].to_numpy(dtype=float)
    lows = hsi["low"].to_numpy(dtype=float)
    dates = hsi["d"].tolist()
    n = len(dates)

    # IV series from iv_history.jsonl where available
    iv_series: list[tuple[date, float]] = []
    iv_path = ROOT / "data/processed/iv_history.jsonl"
    if iv_path.exists():
        for line in open(iv_path):
            try:
                r = json.loads(line)
                iv_series.append((datetime.fromisoformat(r["ts"]).date(), float(r["iv"])))
            except Exception:
                continue

    iv_by_date: dict[date, float] = {}
    for i, d in enumerate(dates):
        iv = realized_vol_20d(closes[max(0, i - 20):i + 1])
        iv_by_date[d] = iv

    if iv_series_override is not None:
        # Flag-gated external IV series (e.g. calibrated IV proxy from
        # build_iv_proxy.py). Default (no --iv-series) keeps the legacy path below.
        by_day: dict[date, float] = {}
        for d, iv in iv_series_override:
            by_day[d] = max(by_day.get(d, 0.0), iv)
        iv_keys = sorted(by_day)
        for i, d in enumerate(dates):
            for k in iv_keys:
                if k <= d:
                    iv_by_date[d] = by_day[k]
                else:
                    break
    elif iv_series:
        by_day: dict[date, float] = {}
        for d, iv in iv_series:
            by_day[d] = max(by_day.get(d, 0.0), iv)
        iv_keys = sorted(by_day)
        for i, d in enumerate(dates):
            for k in iv_keys:
                if k <= d:
                    iv_by_date[d] = by_day[k]
                else:
                    break

    iv_pct_by_date: dict[date, float] = {}
    for i, d in enumerate(dates):
        window = [iv_by_date[x] for x in dates[max(0, i - 60):i + 1]]
        if len(window) < 10:
            iv_pct_by_date[d] = 0.5
        else:
            iv_pct_by_date[d] = float((np.array(window) <= iv_by_date[d]).mean())

    # Journal decisions
    decisions: dict[date, str] = {}
    jd = ROOT / "memory/trades"
    if journal_dir_override:
        # Flag-gated frozen-journal path (m3-hsi-sweeps): pins the decision
        # journal so live-runner appends cannot shift entries mid-campaign.
        jp = Path(journal_dir_override)
        if not jp.is_absolute():
            jp = ROOT / jp
        jd = jp
    if jd.exists():
        for f in sorted(jd.glob("trades-*.jsonl")):
            for line in open(f):
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("kind") == "decision" and r.get("direction") in ("CALL", "PUT"):
                    d = date.fromisoformat(str(r.get("date")))
                    decisions.setdefault(d, r["direction"])

    signals = _signal_from_trend(closes, dates)

    sleeves = ["s2_spread", "s4_ivsell"]
    if not no_s1:
        sleeves = ["s1_control"] + sleeves

    results: list[SleeveResult] = []
    rng = np.random.RandomState(seed)

    for sleeve in sleeves:
        trades, draws, gb_count, throttle_count = _run_sleeve(
            sleeve=sleeve,
            dates=dates,
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            iv_by_date=iv_by_date,
            iv_pct_by_date=iv_pct_by_date,
            decisions=decisions,
            signals=signals,
            entry_slip=entry_slip,
            exit_slip=exit_slip,
            max_hold_days=max_hold_days,
            realism_model=realism_model,
            gap_fill_rule=gap_fill_rule,
            pessimistic_slippage=pessimistic_slippage,
            rng=rng,
            exit_quality_enabled=exit_quality_enabled,
            min_hold_minutes=min_hold_minutes,
            bypass_loss_pct=bypass_loss_pct,
            bypass_gain_pct=bypass_gain_pct,
            giveback_arm_pct=giveback_arm_pct,
            giveback_pct=giveback_pct,
            noise_band_enabled=noise_band_enabled,
            noise_band_min_pct=noise_band_min_pct,
            noise_band_max_pct=noise_band_max_pct,
            noise_band_max_hold_hours=noise_band_max_hold_hours,
            s1_stop_pct=s1_stop_pct,
            s1_take_pct=s1_take_pct,
            s1_delta=s1_delta,
            s1_dte_min=s1_dte_min,
            s1_dte_max=s1_dte_max,
            s1_iv_block_pct=s1_iv_block_pct,
            dte_min=dte_min,
            dte_max=dte_max,
            s2_long_delta=s2_long_delta,
            s2_short_delta=s2_short_delta,
            s4_iv_block_pct=s4_iv_block_pct,
            s4_iv_reduce_pct=s4_iv_reduce_pct,
            s4_iv_reduce_size=s4_iv_reduce_size,
            s4_long_delta=s4_long_delta,
            s4_short_delta=s4_short_delta,
        )

        wins = [t.pnl for t in trades if t.pnl > 0]
        losses = [t.pnl for t in trades if t.pnl < 0]
        net = sum(t.pnl for t in trades)
        cum = 0.0
        peak = 0.0
        maxdd = 0.0
        for t in trades:
            cum += t.pnl
            peak = max(peak, cum)
            maxdd = min(maxdd, cum - peak)

        gf = sum(wins)
        gl = -sum(losses)
        pf = gf / gl if gl > 0 else (0.0 if gf == 0 else float("inf"))
        stats = compute_slippage_stats(draws)

        # Promotion verdict: net PF > 1.3 under pessimistic draws
        is_promoted = (pf > PROMOTION_PF_BAR and net > 0)
        verdict = f"PROMOTED (PF {pf:.2f} > {PROMOTION_PF_BAR})" if is_promoted else f"REJECTED (PF {pf:.2f} <= {PROMOTION_PF_BAR})"

        results.append(SleeveResult(
            sleeve=sleeve,
            trades=trades,
            net_pnl=net,
            win_rate=len(wins) / len(trades) if trades else 0.0,
            avg_win=(gf / len(wins)) if wins else 0.0,
            avg_loss=(gl / len(losses)) if losses else 0.0,
            expectancy=(net / len(trades)) if trades else 0.0,
            avg_day_pnl=net / n if n else 0.0,
            max_dd=maxdd,
            profit_factor=pf,
            realism_model=realism_model,
            gap_fill_rule=gap_fill_rule,
            slippage_model="pessimistic" if (realism_model == "v2" and pessimistic_slippage) else ("probabilistic" if realism_model == "v2" else "flat"),
            slippage_draws=draws,
            slippage_distribution=stats,
            promotion_verdict=verdict,
            exit_quality_enabled=exit_quality_enabled,
            giveback_closes=gb_count,
            throttled_exits=throttle_count,
        ))

    return results, n, start, end


def format_results_json(results: list[SleeveResult]) -> list[dict[str, Any]]:
    out = []
    for r in results:
        trades_json = []
        for t in r.trades:
            trades_json.append({
                "enter_date": str(t.enter_date),
                "exit_date": str(t.exit_date),
                "direction": t.direction,
                "entry": round(t.entry, 2),
                "exit": round(t.exit, 2),
                "trigger_price": round(t.trigger_price, 2),
                "gap_at_open": t.gap_at_open,
                "slippage_draw": round(t.slippage_draw, 4) if t.slippage_draw is not None else None,
                "pnl": round(t.pnl, 2),
                "pnl_pct": round(t.pnl_pct, 4),
                "reason": t.reason,
            })

        out.append({
            "sleeve": r.sleeve,
            "net_pnl": round(r.net_pnl, 1),
            "trades": len(r.trades),
            "win_rate": round(r.win_rate, 3),
            "avg_win": round(r.avg_win, 1),
            "avg_loss": round(r.avg_loss, 1),
            "expectancy": round(r.expectancy, 1),
            "avg_day_pnl": round(r.avg_day_pnl, 2),
            "max_dd": round(r.max_dd, 1),
            "profit_factor": round(r.profit_factor, 2) if math.isfinite(r.profit_factor) else "Infinity",
            # Additive field (m2-hsi-test-staleness-fix): unrounded PF so
            # consumers/tests can distinguish near-identical sleeves that
            # collide at 2dp on short/sliding windows. Default-path behavior
            # (existing keys) unchanged.
            "profit_factor_full": r.profit_factor if math.isfinite(r.profit_factor) else "Infinity",
            "realism_model": r.realism_model,
            "gap_fill_rule": r.gap_fill_rule,
            "slippage_model": r.slippage_model,
            "slippage_distribution": r.slippage_distribution.to_dict() if r.slippage_distribution else None,
            "promotion_verdict": r.promotion_verdict,
            "sample_trades": trades_json,
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="HSI 3-Month Sim Replay with Realism v2")
    ap.add_argument("--period", type=int, default=93, help="replay window days (default 93 = 3mo)")
    ap.add_argument("--entry-slip", type=float, default=0.02, help="legacy flat entry slip")
    ap.add_argument("--exit-slip", type=float, default=0.02, help="legacy flat exit slip")
    ap.add_argument("--max-hold-days", type=int, default=4)
    ap.add_argument("--no-s1", action="store_true", help="exclude S1 sleeve")
    ap.add_argument("--json", action="store_true", help="output JSON")
    ap.add_argument("--realism", choices=["v2", "old"], default="v2", help="realism model: v2 (gap-fill + probabilistic slip) or old")
    ap.add_argument("--old-realism", action="store_true", help="alias for --realism old (trigger fills, flat slip)")
    ap.add_argument("--no-gap-fill", action="store_true", help="disable bar-gap stop-fill rule")
    ap.add_argument("--seed", type=int, default=42, help="RNG seed for deterministic draws")
    ap.add_argument("--pessimistic-slippage", action="store_true", default=True, help="use calibrated pessimistic stop-slippage distribution (-26%%..-84%%)")
    ap.add_argument("--no-pessimistic-slippage", action="store_false", dest="pessimistic_slippage", help="disable pessimistic slippage")
    ap.add_argument("--sweep", nargs="?", const="1,2,3,4,5", type=str, help="run seed sweep (e.g. 1,2,3,4,5)")
    ap.add_argument("--compare", action="store_true", help="compare old vs new realism per sleeve with promotion verdict")
    ap.add_argument("--exit-quality", action="store_true", help="enable exit-quality layer")
    ap.add_argument("--no-exit-quality", action="store_true", help="disable exit-quality layer")
    ap.add_argument("--min-hold-minutes", type=float, default=90.0, help="min-hold duration in minutes (default: 90)")
    ap.add_argument("--bypass-loss", type=float, default=-0.03, help="min-hold bypass loss threshold (default: -0.03)")
    ap.add_argument("--bypass-gain", type=float, default=0.08, help="min-hold bypass gain threshold (default: 0.08)")
    ap.add_argument("--giveback-arm", type=float, default=0.05, help="peak-profit giveback arm threshold (default: 0.05)")
    ap.add_argument("--giveback-pct", type=float, default=0.40, help="peak-profit giveback close threshold (default: 0.40)")
    ap.add_argument("--noise-band-min", type=float, default=-0.02, help="noise band min threshold (default: -0.02)")
    ap.add_argument("--noise-band-max", type=float, default=0.03, help="noise band max threshold (default: 0.03)")
    ap.add_argument("--iv-series", default="", help="path to an external IV series JSONL ({ts|date, iv} per line; e.g. data/processed/iv_proxy_history.jsonl). Default: legacy behavior (iv_history.jsonl overlay)")
    # ── Sweep axes (m3-hsi-sweeps): additive flags; every default equals the
    #    pre-M3 hardcoded literal, so omitting them preserves legacy behavior. ──
    ap.add_argument("--hsi-history", default=None, help="path to a frozen hsi_history parquet copy (pins the replay window against live-collector appends). Default: configured data path (legacy behavior)")
    ap.add_argument("--journal-dir", default=None, help="path to a frozen memory/trades journal copy (pins decision signals against live-runner appends). Default: ROOT/memory/trades (legacy behavior)")
    ap.add_argument("--s1-stop-pct", type=float, default=-0.25, help="S1 stop trigger vs entry premium (default -0.25)")
    ap.add_argument("--s1-take-pct", type=float, default=0.50, help="S1 take-profit trigger vs entry premium (default 0.50)")
    ap.add_argument("--s1-delta", type=float, default=0.40, help="S1 target |delta| of the naked leg (default 0.40)")
    ap.add_argument("--s1-dte-min", type=int, default=4, help="S1 weekly expiry min DTE (default 4)")
    ap.add_argument("--s1-dte-max", type=int, default=11, help="S1 weekly expiry max DTE (default 11)")
    ap.add_argument("--s1-iv-block-pct", type=float, default=1.01, help="S1 buyer IV gate: block entries at iv_pct >= this (default 1.01 = gate disabled, legacy behavior)")
    ap.add_argument("--dte-min", type=int, default=30, help="S2/S4 monthly expiry min DTE (default 30)")
    ap.add_argument("--dte-max", type=int, default=45, help="S2/S4 monthly expiry max DTE (default 45)")
    ap.add_argument("--s2-long-delta", type=float, default=0.30, help="S2 debit spread long-leg |delta| (default 0.30)")
    ap.add_argument("--s2-short-delta", type=float, default=0.20, help="S2 debit spread short-leg |delta| (default 0.20)")
    ap.add_argument("--s4-iv-block-pct", type=float, default=0.75, help="S4 sell gate: require iv_pct >= this (default 0.75)")
    ap.add_argument("--s4-iv-reduce-pct", type=float, default=1.01, help="S4 reduce band floor: iv_pct in [floor, block) sizes down (default 1.01 = disabled, legacy behavior)")
    ap.add_argument("--s4-iv-reduce-size", type=float, default=0.5, help="S4 size multiplier inside the reduce band (default 0.5)")
    ap.add_argument("--s4-long-delta", type=float, default=-0.20, help="S4 credit spread long-leg delta, signed (default -0.20)")
    ap.add_argument("--s4-short-delta", type=float, default=-0.30, help="S4 credit spread short-leg delta, signed (default -0.30)")
    args = ap.parse_args()

    # Flag-gated external IV series (VAL-DATA-015): empty default preserves the
    # legacy behavior exactly (iv_history.jsonl overlay on realized-vol fallback).
    iv_series_override: list[tuple[date, float]] | None = None
    if getattr(args, "iv_series", ""):
        ivp = Path(args.iv_series)
        if not ivp.is_absolute():
            ivp = ROOT / ivp
        if not ivp.exists():
            print(f"ERROR: --iv-series file not found: {ivp}", file=sys.stderr)
            return 2
        iv_series_override = []
        for line in open(ivp):
            try:
                r = json.loads(line)
                d_raw = r.get("date") or r.get("ts")
                iv_series_override.append((datetime.fromisoformat(str(d_raw)).date(), float(r["iv"])))
            except Exception:
                continue
        if not iv_series_override:
            print(f"ERROR: --iv-series file has no usable rows: {ivp}", file=sys.stderr)
            return 2

    realism_model = "old" if (args.old_realism or args.realism == "old") else "v2"
    gap_fill_rule = not args.no_gap_fill if realism_model == "v2" else False

    eq_flag: bool | None = None
    if args.exit_quality:
        eq_flag = True
    elif args.no_exit_quality:
        eq_flag = False

    # 1. Comparison Mode: Old Realism vs New Realism v2
    if args.compare:
        old_results, n, start, end = run_simulation(
            period=args.period, entry_slip=args.entry_slip, exit_slip=args.exit_slip,
            max_hold_days=args.max_hold_days, no_s1=args.no_s1,
            realism_model="old", gap_fill_rule=False, pessimistic_slippage=False, seed=args.seed,
            exit_quality_enabled=eq_flag, min_hold_minutes=args.min_hold_minutes,
            bypass_loss_pct=args.bypass_loss, bypass_gain_pct=args.bypass_gain,
            giveback_arm_pct=args.giveback_arm, giveback_pct=args.giveback_pct,
            noise_band_min_pct=args.noise_band_min, noise_band_max_pct=args.noise_band_max,
            iv_series_override=iv_series_override,
            s1_stop_pct=args.s1_stop_pct, s1_take_pct=args.s1_take_pct,
            s1_delta=args.s1_delta, s1_dte_min=args.s1_dte_min, s1_dte_max=args.s1_dte_max,
            s1_iv_block_pct=args.s1_iv_block_pct,
            dte_min=args.dte_min, dte_max=args.dte_max,
            s2_long_delta=args.s2_long_delta, s2_short_delta=args.s2_short_delta,
            s4_iv_block_pct=args.s4_iv_block_pct, s4_iv_reduce_pct=args.s4_iv_reduce_pct,
            s4_iv_reduce_size=args.s4_iv_reduce_size,
            s4_long_delta=args.s4_long_delta, s4_short_delta=args.s4_short_delta,
            hsi_history_override=args.hsi_history,
            journal_dir_override=args.journal_dir,
        )
        new_results, _, _, _ = run_simulation(
            period=args.period, entry_slip=args.entry_slip, exit_slip=args.exit_slip,
            max_hold_days=args.max_hold_days, no_s1=args.no_s1,
            realism_model="v2", gap_fill_rule=True, pessimistic_slippage=True, seed=args.seed,
            exit_quality_enabled=eq_flag, min_hold_minutes=args.min_hold_minutes,
            bypass_loss_pct=args.bypass_loss, bypass_gain_pct=args.bypass_gain,
            giveback_arm_pct=args.giveback_arm, giveback_pct=args.giveback_pct,
            noise_band_min_pct=args.noise_band_min, noise_band_max_pct=args.noise_band_max,
            s1_stop_pct=args.s1_stop_pct, s1_take_pct=args.s1_take_pct,
            s1_delta=args.s1_delta, s1_dte_min=args.s1_dte_min, s1_dte_max=args.s1_dte_max,
            s1_iv_block_pct=args.s1_iv_block_pct,
            dte_min=args.dte_min, dte_max=args.dte_max,
            s2_long_delta=args.s2_long_delta, s2_short_delta=args.s2_short_delta,
            s4_iv_block_pct=args.s4_iv_block_pct, s4_iv_reduce_pct=args.s4_iv_reduce_pct,
            s4_iv_reduce_size=args.s4_iv_reduce_size,
            s4_long_delta=args.s4_long_delta, s4_short_delta=args.s4_short_delta,
            hsi_history_override=args.hsi_history,
            journal_dir_override=args.journal_dir,
        )

        if args.json:
            comp_rows = []
            for o, nw in zip(old_results, new_results):
                comp_rows.append({
                    "sleeve": nw.sleeve,
                    "old_pf": round(o.profit_factor, 2) if math.isfinite(o.profit_factor) else "Infinity",
                    "new_pf": round(nw.profit_factor, 2) if math.isfinite(nw.profit_factor) else "Infinity",
                    "pf_delta": round(nw.profit_factor - o.profit_factor, 2) if (math.isfinite(nw.profit_factor) and math.isfinite(o.profit_factor)) else "N/A",
                    "old_expectancy": round(o.expectancy, 1),
                    "new_expectancy": round(nw.expectancy, 1),
                    "old_avg_day_pnl": round(o.avg_day_pnl, 2),
                    "new_avg_day_pnl": round(nw.avg_day_pnl, 2),
                    "old_net_pnl": round(o.net_pnl, 1),
                    "new_net_pnl": round(nw.net_pnl, 1),
                    "promotion_bar": f"Net PF > {PROMOTION_PF_BAR}",
                    "verdict": nw.promotion_verdict,
                })
            print(json.dumps({
                "window": {"start": str(start), "end": str(end), "trading_days": n},
                "old_realism": format_results_json(old_results),
                "new_realism": format_results_json(new_results),
                "comparison": comp_rows,
            }, indent=2))
            return 0

        print(f"================================================================================")
        print(f"HSI Replay Realism Comparison: Old vs New (Realism v2)")
        print(f"Window: {start} -> {end} ({n} trading days) | Seed: {args.seed}")
        print(f"Realism v2: Bar-Gap Stop Fills (Open Price) + Calibrated Slippage (-26%..-84% tail)")
        print(f"Promotion Bar: Net PF > {PROMOTION_PF_BAR} under pessimistic draws")
        print(f"================================================================================")
        print(f"{'Sleeve':<12}{'Old PF':>9}{'New PF':>9}{'Old Exp':>10}{'New Exp':>10}{'Old Avg/d':>11}{'New Avg/d':>11}  {'Verdict':<20}")
        print("-" * 80)
        for o, nw in zip(old_results, new_results):
            old_pf_str = f"{o.profit_factor:.2f}" if math.isfinite(o.profit_factor) else "Inf"
            new_pf_str = f"{nw.profit_factor:.2f}" if math.isfinite(nw.profit_factor) else "Inf"
            print(f"{nw.sleeve:<12}{old_pf_str:>9}{new_pf_str:>9}{o.expectancy:>10.1f}{nw.expectancy:>10.1f}{o.avg_day_pnl:>11.2f}{nw.avg_day_pnl:>11.2f}  {nw.promotion_verdict:<20}")
        print("=" * 80)
        return 0

    # 2. Sweep Mode across Seeds
    if args.sweep:
        seed_list = [int(s.strip()) for s in args.sweep.split(",") if s.strip().isdigit()]
        if not seed_list:
            seed_list = [1, 2, 3, 4, 5]

        sweep_records = []
        all_draws = []
        sleeves_seen = set()

        for s in seed_list:
            res, n, start, end = run_simulation(
                period=args.period, entry_slip=args.entry_slip, exit_slip=args.exit_slip,
                max_hold_days=args.max_hold_days, no_s1=args.no_s1,
                realism_model=realism_model, gap_fill_rule=gap_fill_rule,
                pessimistic_slippage=args.pessimistic_slippage, seed=s,
                exit_quality_enabled=eq_flag, min_hold_minutes=args.min_hold_minutes,
                bypass_loss_pct=args.bypass_loss, bypass_gain_pct=args.bypass_gain,
                giveback_arm_pct=args.giveback_arm, giveback_pct=args.giveback_pct,
                noise_band_min_pct=args.noise_band_min, noise_band_max_pct=args.noise_band_max,
                iv_series_override=iv_series_override,
                s1_stop_pct=args.s1_stop_pct, s1_take_pct=args.s1_take_pct,
                s1_delta=args.s1_delta, s1_dte_min=args.s1_dte_min, s1_dte_max=args.s1_dte_max,
                s1_iv_block_pct=args.s1_iv_block_pct,
                dte_min=args.dte_min, dte_max=args.dte_max,
                s2_long_delta=args.s2_long_delta, s2_short_delta=args.s2_short_delta,
                s4_iv_block_pct=args.s4_iv_block_pct, s4_iv_reduce_pct=args.s4_iv_reduce_pct,
                s4_iv_reduce_size=args.s4_iv_reduce_size,
                s4_long_delta=args.s4_long_delta, s4_short_delta=args.s4_short_delta,
                hsi_history_override=args.hsi_history,
                journal_dir_override=args.journal_dir,
            )
            for r in res:
                sleeves_seen.add(r.sleeve)
                all_draws.extend(r.slippage_draws)
                sweep_records.append({
                    "seed": int(s),
                    "sleeve": r.sleeve,
                    "pf": round(float(r.profit_factor), 2) if math.isfinite(r.profit_factor) else "Infinity",
                    "expectancy": round(float(r.expectancy), 1),
                    "avg_day_pnl": round(float(r.avg_day_pnl), 2),
                    "net_pnl": round(float(r.net_pnl), 1),
                    "draws_count": len(r.slippage_draws),
                    "draws_min": round(float(r.slippage_distribution.min), 4) if r.slippage_distribution else 0.0,
                    "draws_max": round(float(r.slippage_distribution.max), 4) if r.slippage_distribution else 0.0,
                })

        # Calculate per-sleeve spread
        sweep_summary = []
        for slv in sorted(sleeves_seen):
            recs = [r for r in sweep_records if r["sleeve"] == slv]
            finite_pfs = [r["pf"] for r in recs if isinstance(r["pf"], (int, float)) and math.isfinite(r["pf"]) and r["pf"] > 0]
            has_inf = any(r["pf"] == "Infinity" for r in recs)
            if finite_pfs:
                min_pf = min(finite_pfs)
                max_pf = max(finite_pfs)
                spread = max_pf / min_pf if min_pf > 0 else 1.0
            elif has_inf:
                min_pf, max_pf, spread = (float("inf"), float("inf"), 1.0)
            else:
                min_pf, max_pf, spread = (0.0, 0.0, 1.0)

            exps = [r["expectancy"] for r in recs]
            sweep_summary.append({
                "sleeve": slv,
                "min_pf": round(float(min_pf), 2) if math.isfinite(min_pf) else "Infinity",
                "max_pf": round(float(max_pf), 2) if math.isfinite(max_pf) else "Infinity",
                "pf_spread": round(float(spread), 2),
                "spread_bounded": bool(spread < 2.0),
                "min_expectancy": round(float(min(exps)), 1),
                "median_expectancy": round(float(np.median(exps)), 1),
                "max_expectancy": round(float(max(exps)), 1),
            })

        overall_stats = compute_slippage_stats(all_draws)

        if args.json:
            print(json.dumps({
                "seeds": seed_list,
                "sweep_runs": sweep_records,
                "sleeve_summary": sweep_summary,
                "slippage_distribution": overall_stats.to_dict(),
            }, indent=2))
            return 0

        print(f"================================================================================")
        print(f"HSI Seed Sweep Mode (Seeds: {seed_list})")
        print(f"Realism: {realism_model} | Gap-Fill: {gap_fill_rule} | Slippage: {'Pessimistic' if args.pessimistic_slippage else 'Flat'}")
        print(f"================================================================================")
        print(f"{'Sleeve':<12}{'Min PF':>10}{'Max PF':>10}{'Spread':>9}{'Spread < 2x':>13}{'Min Exp':>10}{'Med Exp':>10}{'Max Exp':>10}")
        print("-" * 85)
        for s in sweep_summary:
            print(f"{s['sleeve']:<12}{str(s['min_pf']):>10}{str(s['max_pf']):>10}{s['pf_spread']:>8.2f}x{'YES' if s['spread_bounded'] else 'NO':>13}{s['min_expectancy']:>10.1f}{s['median_expectancy']:>10.1f}{s['max_expectancy']:>10.1f}")
        print("-" * 85)
        print(f"Realized Slippage Draw Distribution (Calibrated Band: [-84%, -26%]):")
        print(f"  Count: {overall_stats.count} | Min: {overall_stats.min:.1%} | Max: {overall_stats.max:.1%} | Median: {overall_stats.median:.1%} | In Band: {overall_stats.in_calibrated_band}")
        print("=" * 85)
        return 0

    # 3. Standard Single Simulation Run
    results, n, start, end = run_simulation(
        period=args.period, entry_slip=args.entry_slip, exit_slip=args.exit_slip,
        max_hold_days=args.max_hold_days, no_s1=args.no_s1,
        realism_model=realism_model, gap_fill_rule=gap_fill_rule,
        pessimistic_slippage=args.pessimistic_slippage, seed=args.seed,
        exit_quality_enabled=eq_flag, min_hold_minutes=args.min_hold_minutes,
        bypass_loss_pct=args.bypass_loss, bypass_gain_pct=args.bypass_gain,
        giveback_arm_pct=args.giveback_arm, giveback_pct=args.giveback_pct,
        noise_band_min_pct=args.noise_band_min, noise_band_max_pct=args.noise_band_max,
        iv_series_override=iv_series_override,
        s1_stop_pct=args.s1_stop_pct, s1_take_pct=args.s1_take_pct,
        s1_delta=args.s1_delta, s1_dte_min=args.s1_dte_min, s1_dte_max=args.s1_dte_max,
        s1_iv_block_pct=args.s1_iv_block_pct,
        dte_min=args.dte_min, dte_max=args.dte_max,
        s2_long_delta=args.s2_long_delta, s2_short_delta=args.s2_short_delta,
        s4_iv_block_pct=args.s4_iv_block_pct, s4_iv_reduce_pct=args.s4_iv_reduce_pct,
        s4_iv_reduce_size=args.s4_iv_reduce_size,
        s4_long_delta=args.s4_long_delta, s4_short_delta=args.s4_short_delta,
        hsi_history_override=args.hsi_history,
        journal_dir_override=args.journal_dir,
    )

    if args.json:
        print(json.dumps(format_results_json(results), indent=2))
        return 0

    print(f"HSI 3-month replay: {start} -> {end} ({n} trading days)")
    print(f"  Realism Model: {realism_model.upper()} | Gap-Fill: {'ACTIVE' if gap_fill_rule else 'OFF'} | Slippage: {'Pessimistic (-26%..-84%)' if args.pessimistic_slippage else 'Flat'} | Seed: {args.seed}")
    print(f"  Promotion Bar: Net PF > {PROMOTION_PF_BAR} under pessimistic draws")
    print()
    print(f"{'sleeve':<12}{'trades':>7}{'WR':>7}{'avgW':>9}{'avgL':>9}{'net':>10}{'exp/t':>8}{'avg-day':>9}{'maxDD':>9}{'PF':>7}  {'verdict':<15}")
    for r in results:
        pf_str = f"{r.profit_factor:>7.2f}" if math.isfinite(r.profit_factor) else f"{'Inf':>7}"
        print(f"{r.sleeve:<12}{len(r.trades):>7}{(r.win_rate*100):>6.0f}%"
              f"{r.avg_win:>9.1f}{r.avg_loss:>9.1f}{r.net_pnl:>10.1f}"
              f"{r.expectancy:>8.1f}{r.avg_day_pnl:>9.2f}{r.max_dd:>9.1f}"
              f"{pf_str}  {r.promotion_verdict}")
    print()
    for r in results:
        if not r.trades:
            continue
        print(f"--- {r.sleeve} sample exits ({'Realism v2' if realism_model == 'v2' else 'Old Realism'}) ---")
        for t in r.trades[-6:]:
            gap_note = "[GAP]" if t.gap_at_open else ""
            slip_note = f"slip={t.slippage_draw:.1%}" if t.slippage_draw is not None else ""
            print(f"  {t.enter_date} {t.exit_date} {t.direction:<8} {t.entry:6.1f}->{t.exit:6.1f} "
                  f"(trig={t.trigger_price:5.1f}) {t.pnl:+7.1f} ({t.pnl_pct:+.0%}) {t.reason} {gap_note} {slip_note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())