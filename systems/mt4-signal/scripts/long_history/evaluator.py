"""Daily-python evaluator: faithful port of the live S&R consolidation-zone
breakout rules (signal-api/strategy/*.pine) to daily bars.

This is the "simple daily-python evaluator" of architecture B3. The 5 live
strategies are all the same zone-breakout strategy with different parameters;
``strategies.STRATEGIES`` supplies the per-symbol config.

Lookahead discipline (VAL-MT4-013):
  * Zones at bar T are built ONLY from bars [T-N+1 .. T] (trailing window).
  * Entry is decided at the CLOSE of bar T using zones from <= T and the close
    of T. Exits evaluate from bar T+1 onward.
  * No bar T decision ever reads a bar > T. Verified by the prefix-truncation
    invariance test (test_harness.py): truncate history at date C and re-run;
    every trade dated <= C in the full run is reproduced identically in the
    truncated run.

Documented daily-bar adaptations (not lookahead, just granularity):
  * Trading-session filter (intraday) is a no-op on daily bars.
  * One position at a time; new breakouts skipped while a position is open
    (no pyramiding / same-bar reversal). Conservative vs Pine (which allows
    reversals); negligible impact on long-history verdicts, noted in the doc.
  * min_sl_ticks -> price via the live broker tick_size (strategies.tick_size).
  * Bar-gap stop-fill (architecture B2, now the live engine behavior): if a
    bar OPENS beyond the stop, fill at the open (worse), not the trigger.
"""

from __future__ import annotations
import math
import logging
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from strategies import StrategyConfig

log = logging.getLogger("long_history.evaluator")


@dataclass
class Trade:
    entry_date: pd.Timestamp
    entry_price: float
    exit_date: pd.Timestamp
    exit_price: float
    direction: int          # +1 long, -1 short
    sl: float
    tp: Optional[float]
    exit_reason: str        # "TP" | "SL" | "SL_GAP" | "FB" | "EOD"
    bars_held: int
    raw_pnl: float          # price P&L (exit-entry)*dir, 1 contract
    commission: float
    net_pnl: float          # raw_pnl - commission


@dataclass
class _Pos:
    active: bool = False
    dir: int = 0
    entry_idx: int = -1
    entry_price: float = 0.0
    sl: float = 0.0
    tp: float = math.nan
    zlo: float = 0.0
    zhi: float = 0.0


@dataclass
class _Pending:
    dir: int = 0
    zlo: float = 0.0
    zhi: float = 0.0
    strength: int = 0
    count: int = 0


def _detect_zones(low_win: np.ndarray, high_win: np.ndarray, close_win: np.ndarray,
                  cfg: StrategyConfig) -> tuple[list[tuple[float, float, int]], float]:
    """Detect consolidation zones over a trailing window. Returns
    (zones, bucket_sz). Faithful port of the Pine zone-detection + extraction."""
    N = len(low_win)
    if N < 2:
        return [], 0.0
    lo = float(low_win.min())
    hi = float(high_win.max())
    rng = hi - lo
    if rng <= 0.0:
        return [], 0.0
    B = cfg.buckets
    bucket_sz = rng / B
    b_start = np.maximum(0, np.floor((low_win - lo) / bucket_sz).astype(np.int64))
    b_end = np.minimum(B - 1, np.floor((high_win - lo) / bucket_sz).astype(np.int64))
    delta = np.zeros(B + 1, dtype=np.int64)
    np.add.at(delta, b_start, 1)
    np.add.at(delta, np.minimum(B, b_end + 1), -1)
    hist = np.cumsum(delta[:B])

    max_visits = int(hist.max()) if hist.size else 0
    if max_visits <= 0:
        return [], bucket_sz
    rel_floor = max(float(cfg.weak_min), max_visits * cfg.active_pct / 100.0)

    zones: list[tuple[float, float, int]] = []
    in_zone = False
    zone_start = 0
    zone_visits = 0
    gap_count = 0
    for b in range(B):
        visits = int(hist[b])
        active = visits >= rel_floor
        if in_zone and (b - zone_start) >= cfg.max_zone_w:
            zones.append((lo + zone_start * bucket_sz, lo + b * bucket_sz, zone_visits))
            in_zone = False; gap_count = 0; zone_visits = 0
        if active:
            if not in_zone:
                in_zone = True; zone_start = b; zone_visits = visits; gap_count = 0
            else:
                zone_visits += visits; gap_count = 0
        else:
            if in_zone:
                if gap_count < cfg.merge:
                    gap_count += 1; zone_visits += visits
                else:
                    z_top = lo + max(zone_start + 1, b - gap_count) * bucket_sz
                    zones.append((lo + zone_start * bucket_sz, z_top, zone_visits))
                    in_zone = False; gap_count = 0; zone_visits = 0
    if in_zone:
        zones.append((lo + zone_start * bucket_sz,
                      min(hi, lo + B * bucket_sz), zone_visits))
    return zones, bucket_sz


def _commission(cfg: StrategyConfig, price: float) -> float:
    if cfg.commission_type == "cash_per_contract":
        return cfg.commission_value
    if cfg.commission_type == "percent":
        return price * cfg.commission_value / 100.0
    return 0.0


def _scan_breakout(zones, cl, t, cfg, bo_margin, fo_zlo, fo_zhi, fo_idx):
    """Scan zones for a fresh breakout on bar t. Returns (dir,zlo,zhi,str) or None."""
    for (zlo, zhi, zstr) in zones:
        if zstr < cfg.min_signal:
            continue
        if cfg.cooldown > 0 and not math.isnan(fo_zlo):
            if (zlo <= fo_zhi and zhi >= fo_zlo) and (t - fo_idx) <= cfg.cooldown:
                continue
        if not (cl[t - 1] >= zlo and cl[t - 1] <= zhi):
            continue
        consol_ok = True
        if cfg.min_consol > 1:
            for c in range(2, cfg.min_consol + 1):
                if not (cl[t - c] >= zlo and cl[t - c] <= zhi):
                    consol_ok = False
                    break
        if not consol_ok:
            continue
        ba = (cl[t] - zhi) / zhi * 100.0 if zhi != 0 else 0.0
        bb = (zlo - cl[t]) / zlo * 100.0 if zlo != 0 else 0.0
        ok_a = cfg.min_break_pct <= 0.0 or ba >= cfg.min_break_pct
        ok_b = cfg.min_break_pct <= 0.0 or bb >= cfg.min_break_pct
        if cl[t] > (zhi + bo_margin) and ok_a:
            return (1, zlo, zhi, zstr)
        if cl[t] < (zlo - bo_margin) and ok_b:
            return (-1, zlo, zhi, zstr)
    return None


def _enter(trigger, zones, close, cfg, pos: _Pos) -> bool:
    """Compute SL/TP and enter if tradeable. Mutates ``pos``. Returns True if entered."""
    if pos.active:
        return False
    dir_, zlo, zhi, zstr = trigger
    if dir_ == 1 and not cfg.trade_long:
        return False
    if dir_ == -1 and not cfg.trade_short:
        return False

    tp = math.nan
    if dir_ == 1:
        best = math.nan
        for (jlo, jhi, jstr) in zones:
            if jstr >= cfg.min_signal and jlo > zhi and jlo > close:
                if math.isnan(best) or jlo < best:
                    best = jlo
        tp = best
        sl = zlo
        min_sl = close - cfg.min_sl_price
        if sl > min_sl:
            sl = min_sl
        if cfg.min_rr > 0.0:
            risk = close - sl
            if risk > 0:
                req_tp = close + risk * cfg.min_rr
                if math.isnan(tp) or tp < req_tp:
                    tp = req_tp
    else:
        best = math.nan
        for (jlo, jhi, jstr) in zones:
            if jstr >= cfg.min_signal and jhi < zlo and jhi < close:
                if math.isnan(best) or jhi > best:
                    best = jhi
        tp = best
        sl = zhi
        min_sl = close + cfg.min_sl_price
        if sl < min_sl:
            sl = min_sl
        if cfg.min_rr > 0.0:
            risk = sl - close
            if risk > 0:
                req_tp = close - risk * cfg.min_rr
                if math.isnan(tp) or tp > req_tp:
                    tp = req_tp

    if not math.isnan(tp):
        min_move = close * cfg.min_tp_pct / 100.0
        if abs(tp - close) < min_move:
            return False

    pos.active = True
    pos.dir = dir_
    pos.entry_price = close
    pos.sl = sl
    pos.tp = tp
    pos.zlo = zlo
    pos.zhi = zhi
    return True


def evaluate(df: pd.DataFrame, cfg: StrategyConfig,
             start: Optional[pd.Timestamp] = None,
             end: Optional[pd.Timestamp] = None) -> list[Trade]:
    """Run the daily zone-breakout evaluator over df[start:end]. Single pass,
    lookahead-free."""
    d = df.copy()
    if start is not None:
        d = d[d["Date"] >= start]
    if end is not None:
        d = d[d["Date"] <= end]
    d = d.reset_index(drop=True)
    n = len(d)
    if n < cfg.lookback + 2:
        return []

    dates = d["Date"].to_numpy()
    op = d["Open"].to_numpy(dtype=float)
    hi = d["High"].to_numpy(dtype=float)
    lo = d["Low"].to_numpy(dtype=float)
    cl = d["Close"].to_numpy(dtype=float)

    trades: list[Trade] = []
    pos = _Pos()
    pend = _Pending()
    fo_zlo = math.nan
    fo_zhi = math.nan
    fo_idx = -1

    def close_trade(t: int, exit_price: float, reason: str):
        raw = (exit_price - pos.entry_price) * pos.dir
        comm = _commission(cfg, pos.entry_price) + _commission(cfg, exit_price)
        trades.append(Trade(
            entry_date=pd.Timestamp(dates[pos.entry_idx]), entry_price=pos.entry_price,
            exit_date=pd.Timestamp(dates[t]), exit_price=exit_price,
            direction=pos.dir, sl=pos.sl, tp=(None if math.isnan(pos.tp) else pos.tp),
            exit_reason=reason, bars_held=t - pos.entry_idx,
            raw_pnl=raw, commission=comm, net_pnl=raw - comm))
        pos.active = False
        pos.dir = 0
        pos.entry_idx = -1

    for t in range(cfg.lookback, n):
        # --- Exit management (uses bars up to t) ---
        if pos.active:
            bars_held = t - pos.entry_idx
            filled = False
            if pos.dir == 1:
                if op[t] < pos.sl:                      # gap-through -> fill at open
                    close_trade(t, op[t], "SL_GAP"); filled = True
                elif lo[t] <= pos.sl:
                    close_trade(t, pos.sl, "SL"); filled = True
                elif (not math.isnan(pos.tp)) and hi[t] >= pos.tp:
                    close_trade(t, pos.tp, "TP"); filled = True
            else:
                if op[t] > pos.sl:
                    close_trade(t, op[t], "SL_GAP"); filled = True
                elif hi[t] >= pos.sl:
                    close_trade(t, pos.sl, "SL"); filled = True
                elif (not math.isnan(pos.tp)) and lo[t] <= pos.tp:
                    close_trade(t, pos.tp, "TP"); filled = True
            if not filled and cfg.use_fb and 1 <= bars_held <= cfg.fb_bars:
                re_long = pos.dir == 1 and pos.zlo <= cl[t] <= pos.zhi
                re_short = pos.dir == -1 and pos.zlo <= cl[t] <= pos.zhi
                if re_long or re_short:
                    close_trade(t, cl[t], "FB")

        # --- Build zones from trailing window [t-N+1 .. t] ---
        s = t - cfg.lookback + 1
        zones, bucket_sz = _detect_zones(lo[s:t + 1], hi[s:t + 1], cl[s:t + 1], cfg)
        if not zones:
            pend.dir = 0; pend.count = 0
            continue
        bo_margin = cfg.bo_margin * bucket_sz

        # --- Resolve pending confirmation (uses close[t]) ---
        if pend.dir != 0:
            confirmed_long = pend.dir == 1 and cl[t] > pend.zhi
            confirmed_short = pend.dir == -1 and cl[t] < pend.zlo
            if not (confirmed_long or confirmed_short):
                fo_zlo, fo_zhi, fo_idx = pend.zlo, pend.zhi, t
                pend.dir = 0; pend.count = 0
            else:
                pend.count += 1
                if pend.count >= cfg.confirm_bars:
                    trig = (pend.dir, pend.zlo, pend.zhi, pend.strength)
                    pend.dir = 0; pend.count = 0
                    _enter(trig, zones, cl[t], cfg, pos)
                    if pos.active:
                        pos.entry_idx = t
            continue  # confirmation consumes the bar

        # --- Detect new breakouts (only when flat + no pending) ---
        if pos.active:
            continue
        trig = _scan_breakout(zones, cl, t, cfg, bo_margin, fo_zlo, fo_zhi, fo_idx)
        if trig is None:
            continue
        if cfg.confirm_bars > 0:
            pend.dir, pend.zlo, pend.zhi, pend.strength = trig
            pend.count = 0
        else:
            _enter(trig, zones, cl[t], cfg, pos)
            if pos.active:
                pos.entry_idx = t

    # --- Close any open position at last close (EOD mark) ---
    if pos.active:
        t = n - 1
        raw = (cl[t] - pos.entry_price) * pos.dir
        comm = _commission(cfg, pos.entry_price)
        trades.append(Trade(
            entry_date=pd.Timestamp(dates[pos.entry_idx]), entry_price=pos.entry_price,
            exit_date=pd.Timestamp(dates[t]), exit_price=cl[t],
            direction=pos.dir, sl=pos.sl, tp=(None if math.isnan(pos.tp) else pos.tp),
            exit_reason="EOD", bars_held=t - pos.entry_idx,
            raw_pnl=raw, commission=comm, net_pnl=raw - comm))
    return trades
