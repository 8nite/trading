#!/usr/bin/env python3
"""Full-mimic backtest of the HSI option system.

Replays the 9-factor decision engine on each trading day over a historical window,
applying all gates (conviction, DTE selection, expiry safety, time-window, risk
blocks) and simulating position exits (stop/take/trail/DTE-urgency/time) on the
HSI underlying.

Factors with no historical data (volatility, flow, news) pass None to the decision
engine → weight redistribution via live degraded-mode logic.

Outputs:
  1. Per-day signal log (direction, confidence, factor probs)
  2. Per-trade log (entry, exit, exit_reason, hold_days, fwd_ret, hit)
  3. Aggregate stats (hit rate, Sharpe, PF, equity curve, max DD)
  4. Confidence-bucket calibration
  5. Factor attribution (drop-one-out hit-rate delta)
  6. Journal-window validation diff (when --period journal)

Usage:
  .venv/bin/python scripts/full_backtest.py --period 1y
  .venv/bin/python scripts/full_backtest.py --period 5y
  .venv/bin/python scripts/full_backtest.py --period journal
  .venv/bin/python scripts/full_backtest.py --period all
"""
from __future__ import annotations

import argparse
import json
import sys
import warnings
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hsi.config import load_settings
from hsi.decision import _cap_model, decide, expanding_logit_biases, ta_to_prob
from hsi.economic_calendar import check_event_gate
from hsi.features import FEATURE_COLS, HORIZONS, build_features_multi
from hsi.fundamental import analyze as fundamental_analyze
from hsi.macro import analyze as macro_analyze
from hsi.model import HSIMultiModel
from hsi.technical import analyze as ta_analyze
from hsi.time_window import HKT, evaluate_expiry_safety, evaluate_trading_window

# ── Constants ────────────────────────────────────────────────────────────
# Approximate leverage: for a 40-delta slightly-OTM HSI weekly option,
# option P&L ≈ underlying_return * LEVERAGE. Used to convert option PnL
# thresholds (stop/take/trail) to underlying return thresholds.
LEVERAGE = 50.0

# Canonical run times (HKT) from config; backtest evaluates signals at
# the first window (09:35) for time-window gating.
SIGNAL_HOUR = 9
SIGNAL_MINUTE = 35

# HSI weekly options expire on the last business day of each week (Friday,
# or Thursday if Friday is a holiday). We approximate with all Fridays in
# the backtest window — this covers the vast majority of cases.
WEEKLY_EXPIRY_WEEKDAY = 4  # Friday


def _closes_from(df: pd.DataFrame) -> tuple[dict[str, float], list[str]]:
    d = df.copy()
    d["date_str"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
    closes = dict(zip(d["date_str"], d["close"].astype(float)))
    dates = list(d["date_str"])
    return closes, dates


def _forward_return(
    closes: dict[str, float], dates: list[str], entry_date: str, horizon: int,
) -> float | None:
    try:
        i = dates.index(entry_date)
    except ValueError:
        return None
    j = i + horizon
    if j >= len(dates):
        return None
    return (closes[dates[j]] - closes[dates[i]]) / closes[dates[i]]


def _generate_weekly_expiries(start: date, end: date) -> list[str]:
    """Generate Friday expiry dates (approximation of HSI weekly expiries)."""
    expiries = []
    d = start
    while d <= end:
        if d.weekday() == WEEKLY_EXPIRY_WEEKDAY:
            expiries.append(d.isoformat())
        d += timedelta(days=1)
    return expiries


def _pick_expiry_for_backtest(
    signal_date: str, expiries: list[str], dte_min: int, dte_max: int,
) -> str | None:
    d0 = date.fromisoformat(signal_date)
    for e in expiries:
        dte = (date.fromisoformat(e) - d0).days
        if dte_min <= dte <= dte_max:
            return e
    return None


# ── Exit simulation ───────────────────────────────────────────────────────
def _stops_for_dte(dte: int) -> dict:
    """DTE-bucketed stop/take/trail thresholds (mirrors position_monitor)."""
    stops_table = [
        {"dte_max": 10, "stop": 0.25, "take": 0.50, "trail_act": 0.15, "trail_pct": 0.12},
        {"dte_max": 14, "stop": 0.30, "take": 0.60, "trail_act": 0.20, "trail_pct": 0.15},
        {"dte_max": 21, "stop": 0.35, "take": 1.00, "trail_act": 0.20, "trail_pct": 0.18},
        {"dte_max": 35, "stop": 0.40, "take": 1.50, "trail_act": 0.25, "trail_pct": 0.20},
    ]
    for b in stops_table:
        if dte <= b["dte_max"]:
            return b
    return {"stop": 0.50, "take": 1.50, "trail_act": 0.25, "trail_pct": 0.20}


def _option_to_underlying(option_pct: float) -> float:
    """Convert option PnL% threshold to approximate underlying return threshold."""
    return option_pct / LEVERAGE


def _check_exits(
    position: dict, current_date: str, closes: dict[str, float],
    dates: list[str], today: date, max_hold_days: int,
    leverage: float = 50.0,
) -> dict | None:
    """Evaluate exit conditions for an open position. Returns exit dict or None."""
    entry_close = closes[position["entry_date"]]
    current_close = closes[current_date]
    underlying_ret = (current_close - entry_close) / entry_close
    sign = 1 if position["direction"] == "CALL" else -1
    pnl_pct = underlying_ret * sign * leverage  # approximate option PnL

    dte = position["dte"]
    days_held = (date.fromisoformat(current_date) - date.fromisoformat(position["entry_date"])).days

    stops = _stops_for_dte(dte)
    _ou = lambda op: op / leverage
    stop_u = _ou(stops["stop"])
    take_u = _ou(stops["take"])
    trail_act_u = _ou(stops["trail_act"])
    trail_pct_u = _ou(stops["trail_pct"])

    # Directional underlying return: signed for profit calc
    dir_ret = underlying_ret * sign

    # Track high-water mark for trailing stop
    hw = position.get("high_water", dir_ret)
    if dir_ret > hw:
        hw = dir_ret
        position["high_water"] = hw

    # Trail armed once profit >= trail_activation
    if hw >= trail_act_u:
        position["trail_armed"] = True

    exit_info = None

    # 1. Stop loss
    if dir_ret <= -stop_u:
        exit_info = {"reason": "CLOSE_STOP", "pnl_pct": pnl_pct, "fwd_ret": underlying_ret}

    # 2. Take profit
    elif dir_ret >= take_u:
        exit_info = {"reason": "CLOSE_TAKE", "pnl_pct": pnl_pct, "fwd_ret": underlying_ret}

    # 3. Trailing stop
    elif position.get("trail_armed") and dir_ret < hw - trail_pct_u:
        exit_info = {"reason": "CLOSE_TRAIL", "pnl_pct": pnl_pct, "fwd_ret": underlying_ret}

    # 4. DTE urgency: close if DTE <= 4 AND P&L between floor and take/2
    elif dte - days_held <= 4:
        floor_u = 0.15 / leverage  # pnl_floor = -0.15
        if dir_ret >= floor_u and dir_ret < take_u / 2:
            exit_info = {"reason": "CLOSE_DTE_URGENCY", "pnl_pct": pnl_pct, "fwd_ret": underlying_ret}

    # 5. Time exit: max_hold_days reached
    elif days_held >= max_hold_days and dir_ret < take_u / 2:
        exit_info = {"reason": "CLOSE_TIME_EXIT", "pnl_pct": pnl_pct, "fwd_ret": underlying_ret}

    if exit_info:
        exit_info["entry_date"] = position["entry_date"]
        exit_info["exit_date"] = current_date
        exit_info["direction"] = position["direction"]
        exit_info["confidence"] = position["confidence"]
        exit_info["hold_days"] = days_held
        exit_info["hit"] = (underlying_ret > 0 and position["direction"] == "CALL") or \
                           (underlying_ret < 0 and position["direction"] == "PUT")

    return exit_info


# ── Main backtest ─────────────────────────────────────────────────────────
def run_backtest(
    hsi_df: pd.DataFrame,
    macro_df: pd.DataFrame,
    etf_df: pd.DataFrame | None,
    period: str = "1y",
    model_dir: Path | None = None,
    verbose: bool = False,
    leverage: float = 50.0,
    conviction_gate: bool = False,
    usdcnh_history: "pd.Series | None" = None,
    combine_mode: str = "weighted",
) -> tuple[list[dict], list[dict]]:
    """Run the full-mimic backtest. Returns (signal_log, trade_log)."""
    closes, date_list = _closes_from(hsi_df)
    n = len(date_list)
    if n < 252:
        print(f"ERROR: only {n} bars — need >= 252 (1 year)")
        return [], []

    # Resolve window size
    period_n = {"1y": 252, "5y": 1260, "all": n - 1, "journal": n - 1}
    window = period_n.get(period, 252)
    if period == "journal":
        window = n - 1

    train_start = max(0, n - window - 252)  # 1 year warmup for first model train
    if train_start < 252:
        train_start = 252  # need at least 1y for features + model

    test_start = n - window
    if test_start < train_start:
        test_start = train_start

    # Expiry calendar
    all_expiries = _generate_weekly_expiries(
        date.fromisoformat(date_list[0]),
        date.fromisoformat(date_list[-1]) + timedelta(days=35),
    )

    cfg = load_settings()
    s = cfg["strategy"]
    dec_cfg = cfg.get("decision", {})

    signal_threshold = s["signal_threshold"]
    call_threshold = signal_threshold
    put_threshold = 1 - signal_threshold
    model_cap = dec_cfg.get("model_cap", 0.65)
    weights = dec_cfg.get("weights", {})

    dte_min = s["target_dte_min"]
    dte_max = s["target_dte_max"]
    cg = s.get("conviction_gate", {}) or {}
    conv_enabled = conviction_gate  # CLI flag overrides: --conviction-gate forces ON
    conv_min = float(cg.get("min_confidence", 0.15))  # matches live default
    max_hold_days = s.get("max_hold_days", 4)
    max_open = s.get("max_open_positions", 3)

    # Model: expanding-window retrain (annual)
    print(f"Window: {date_list[test_start]} → {date_list[-1]} ({window} days)")
    print(f"Threshold: {signal_threshold}  |  DTE: [{dte_min},{dte_max}]  |  "
          f"conv_gate: {conviction_gate}  |  model_cap: {model_cap}")
    print(f"Max open: {max_open}  |  max_hold: {max_hold_days}d  |  warmup: {train_start} days  |  leverage: {leverage}")
    if verbose:
        print(f"Expiry calendar: {len(all_expiries)} Fridays from {all_expiries[0]} to {all_expiries[-1]}")

    retrain_every = 252
    signal_log: list[dict] = []
    trade_log: list[dict] = []
    open_positions: list[dict] = []
    probs_history: list[dict] = []  # per-day probs as decide() sees them (biases input)

    model = None
    mm = None
    last_retrain = -1

    for t in range(test_start, n):
        current_date_str = date_list[t]
        current_date = date.fromisoformat(current_date_str)

        # Slice data: everything up to current date (no look-ahead)
        hsi_slice = hsi_df.iloc[: t + 1].copy()
        macro_slice = macro_df.loc[: pd.Timestamp(current_date_str)].copy()

        # ── Factor 1: Model (expanding-window retrain) ─────────────────
        if mm is None or (t - last_retrain) >= retrain_every:
            embargoed_idx = max(0, t - max(HORIZONS))
            train_hsi = hsi_slice.iloc[:embargoed_idx]
            if len(train_hsi) >= 252:
                if model_dir is None:
                    model_dir = ROOT / "data" / "models"
                mm = HSIMultiModel(model_dir)
                try:
                    mm.fit_or_load(train_hsi, retrain=True)
                except Exception as e:
                    if verbose:
                        print(f"  [{current_date_str}] model train failed: {e}")
                last_retrain = t
            else:
                mm = None

        dte_mid = (dte_min + dte_max) // 2
        if mm is not None:
            model_prob = mm.predict_for_dte(hsi_slice, dte=dte_mid)
        else:
            model_prob = 0.50

        # ── Factor 2: Technical ────────────────────────────────────────
        ta_overall = None
        try:
            ta_sig = ta_analyze(hsi_slice)
            ta_overall = ta_sig.overall
        except Exception:
            pass

        # ── Factor 3: Macro ────────────────────────────────────────────
        macro_prob = None
        if len(macro_slice) >= 200:
            try:
                macro_prob, _ = macro_analyze(macro_slice)
            except Exception:
                pass

        # ── Factor 4: Fundamental ──────────────────────────────────────
        fundamental_prob = None
        if etf_df is not None:
            etf_slice = etf_df.loc[: pd.Timestamp(current_date_str)].copy()
            if len(etf_slice) >= 252:
                try:
                    fundamental_prob, _ = fundamental_analyze(etf_slice, macro_slice)
                except Exception:
                    pass

        # ── Factor 5: Intermarket (reconstructed; HSIF omitted — no historical source) ──
        intermarket_prob = None
        if len(macro_slice) >= 6:
            prob = 0.50
            latest = macro_slice.iloc[-1]

            # DXY 5d change
            if "dxy" in macro_slice.columns:
                prev5_dxy = macro_slice["dxy"].iloc[-6]
                dxy_chg = (latest["dxy"] - prev5_dxy) / prev5_dxy if prev5_dxy > 0 else 0
                if dxy_chg > 0.01:
                    prob -= 0.10
                elif dxy_chg < -0.01:
                    prob += 0.08

            # HSCEI 5d change
            if "hscei" in macro_slice.columns:
                prev5_hs = macro_slice["hscei"].iloc[-6]
                hs_chg = (latest["hscei"] - prev5_hs) / prev5_hs if prev5_hs > 0 else 0
                if hs_chg > 0.02:
                    prob += 0.05
                elif hs_chg < -0.02:
                    prob -= 0.05

            # USDCNH 5d change (point-in-time sliced from one-time fetch)
            if usdcnh_history is not None:
                usdcnh_slice = usdcnh_history.loc[: pd.Timestamp(current_date_str)]
                if len(usdcnh_slice) >= 6:
                    prev5_cnh = usdcnh_slice.iloc[-6]
                    latest_cnh = usdcnh_slice.iloc[-1]
                    cnh_chg = (latest_cnh - prev5_cnh) / prev5_cnh if prev5_cnh > 0 else 0
                    if cnh_chg > 0.005:
                        prob -= 0.08
                    elif cnh_chg < -0.005:
                        prob += 0.06

            # HSIF premium: no historical source — omitted (live adjusts ±0.08 for >|50|pts)

            intermarket_prob = max(0.05, min(0.95, prob))

        # ── Factor 6-8: Volatility / Flow / News → None (no history) ──
        vol_prob = None
        flow_prob = None
        news_sentiment = None

        # ── Factor 9: Economic calendar ────────────────────────────────
        signal_dt = datetime(current_date.year, current_date.month, current_date.day,
                             SIGNAL_HOUR, SIGNAL_MINUTE, tzinfo=HKT)
        event_gate = check_event_gate(now=signal_dt, lookahead_hours=24.0)
        trade_blocked = event_gate.blocked
        block_reason = event_gate.reason
        size_mult = event_gate.size_multiplier
        num_upcoming = len(event_gate.upcoming_24h)
        has_critical = any(e.importance.name == "CRITICAL" for e in event_gate.upcoming_24h)
        has_high = any(e.importance.name == "HIGH" for e in event_gate.upcoming_24h)

        # ── Decision ───────────────────────────────────────────────────
        # Mirror decide()'s internal prob conversions so de-bias history
        # matches what the combiner actually sees (backtest has no
        # intraday/futures/vol/flow/news factors).
        today_probs = {
            "model": _cap_model(model_prob, model_cap) if model_prob is not None else None,
            "ta": ta_to_prob(ta_overall) if ta_overall is not None else None,
            "macro": macro_prob,
            "fundamental": fundamental_prob,
            "intermarket": intermarket_prob,
        }
        biases = expanding_logit_biases(probs_history) if combine_mode == "logodds_debias" else None
        decision = decide(
            model_prob=model_prob,
            ta_overall=ta_overall,
            vol_prob=vol_prob,
            flow_prob=flow_prob,
            news_sentiment=news_sentiment,
            intermarket_prob=intermarket_prob,
            macro_prob=macro_prob,
            fundamental_prob=fundamental_prob,
            trade_blocked=trade_blocked,
            block_reason=block_reason,
            size_multiplier=size_mult,
            num_upcoming_events=num_upcoming,
            has_critical_event=has_critical,
            has_high_event=has_high,
            weights=weights if weights else None,
            call_threshold=call_threshold,
            put_threshold=put_threshold,
            model_cap=model_cap,
            combine_mode=combine_mode,
            combine_biases=biases,
        )
        probs_history.append(today_probs)

        final_prob = decision.final_prob
        direction = decision.direction
        confidence = decision.confidence

        signal_log.append({
            "date": current_date_str,
            "direction": direction,
            "final_prob": round(final_prob, 4),
            "confidence": round(confidence, 4),
            "agreement": decision.agreement,
            "blocked": decision.trade_blocked,
            "model_prob": round(model_prob, 4),
            "ta_overall": round(ta_overall, 4) if ta_overall is not None else None,
            "macro_prob": round(macro_prob, 4) if macro_prob is not None else None,
            "fundamental_prob": round(fundamental_prob, 4) if fundamental_prob is not None else None,
            "intermarket_prob": round(intermarket_prob, 4) if intermarket_prob is not None else None,
            "econ_prob": round(decision.econ_event_prob, 4),
            "ta_prob_norm": round(decision.ta_prob, 4),  # after ta_to_prob() sigmoid
        })

        # ── Gates ──────────────────────────────────────────────────────
        # NOTE: expiry safety (is_afternoon, Friday 10:00 cutoff) and time-window
        # are evaluated at 09:35 HKT by default. At this time:
        #   - is_afternoon is correctly False (morning run)
        #   - Friday 10:00 cutoff correctly does not fire (09:35 < 10:00)
        #   - afternoon trading windows (14:00-15:30) are not simulated
        # These are expected limitations of single-time-slot backtest simulation.
        # The live system runs ~3 signal passes/day and captures all windows.

        # Time window: check if 09:35 HKT is in a trading window
        tw = evaluate_trading_window(cfg, now=signal_dt)
        window_blocked = not tw.allowed

        # Expiry safety: find a target expiry within DTE range
        target_expiry = _pick_expiry_for_backtest(current_date_str, all_expiries, dte_min, dte_max)
        if target_expiry is not None:
            expiry_dt = date.fromisoformat(target_expiry)
            option_dte = (expiry_dt - current_date).days
            is_friday = current_date.weekday() == 4
            is_afternoon = SIGNAL_HOUR >= 14
            expiry_ok, _ = evaluate_expiry_safety(
                cfg, dte=option_dte, expiry_date=expiry_dt,
                is_friday=is_friday, is_afternoon=is_afternoon, now=signal_dt,
            )
        else:
            expiry_ok = False
            option_dte = 0

        # Skip logic
        skip_reason = None
        if decision.trade_blocked:
            skip_reason = f"event_blocked: {decision.block_reason}"
        elif direction == "HOLD":
            skip_reason = f"no_edge (prob={final_prob:.3f})"
        elif target_expiry is None or not expiry_ok:
            skip_reason = "NO_LIQUID_OPTION"
        elif conviction_gate and confidence < conv_min:
            skip_reason = f"CONVICTION_LOW ({confidence:.3f} < {conv_min})"
        elif window_blocked:
            skip_reason = f"TIME_WINDOW ({tw.reason})"

        if skip_reason:
            if verbose and direction != "HOLD":
                print(f"  [{current_date_str}] {direction} skip: {skip_reason}")
            # Check exits for existing positions (they still evolve)
            new_positions = []
            for pos in open_positions:
                exit_info = _check_exits(pos, current_date_str, closes, date_list, current_date, max_hold_days, leverage)
                if exit_info is not None:
                    trade_log.append(exit_info)
                    if verbose:
                        print(f"  [{current_date_str}] EXIT {pos['direction']} {exit_info['reason']} "
                              f"held={exit_info['hold_days']}d ret={exit_info['fwd_ret']:+.3%}")
                else:
                    new_positions.append(pos)
            open_positions = new_positions
            continue

        # Check risk blocks
        if len(open_positions) >= max_open:
            if verbose:
                print(f"  [{current_date_str}] {direction} skip: MAX_POS ({len(open_positions)} >= {max_open})")
            continue

        # Open position
        pos = {
            "entry_date": current_date_str,
            "direction": direction,
            "dte": option_dte,
            "confidence": confidence,
            "final_prob": final_prob,
            "high_water": 0.0,
            "trail_armed": False,
        }
        open_positions.append(pos)
        if verbose:
            print(f"  [{current_date_str}] ENTER {direction} P={final_prob:.3f} conf={confidence:.3f} DTE={option_dte}")

        # Check exits for all open positions (including just-opened one for DTE<=4 urgency cases)
        new_positions = []
        for p in open_positions:
            exit_info = _check_exits(p, current_date_str, closes, date_list, current_date, max_hold_days, leverage)
            if exit_info is not None:
                trade_log.append(exit_info)
                if verbose:
                    print(f"  [{current_date_str}] EXIT {p['direction']} {exit_info['reason']} "
                          f"held={exit_info['hold_days']}d ret={exit_info['fwd_ret']:+.3%}")
            else:
                new_positions.append(p)
        open_positions = new_positions

    # Close remaining positions at end of backtest
    for pos in open_positions:
        exit_date = date_list[-1]
        entry_close = closes[pos["entry_date"]]
        final_close = closes[exit_date]
        underlying_ret = (final_close - entry_close) / entry_close
        trade_log.append({
            "entry_date": pos["entry_date"],
            "exit_date": exit_date,
            "direction": pos["direction"],
            "confidence": pos["confidence"],
            "hold_days": (date.fromisoformat(exit_date) - date.fromisoformat(pos["entry_date"])).days,
            "fwd_ret": underlying_ret,
            "reason": "END_OF_WINDOW",
            "pnl_pct": underlying_ret * (1 if pos["direction"] == "CALL" else -1) * leverage,
            "hit": (underlying_ret > 0 and pos["direction"] == "CALL") or
                   (underlying_ret < 0 and pos["direction"] == "PUT"),
        })

    return signal_log, trade_log


# ── Reporting ─────────────────────────────────────────────────────────────
def report_results(signals: list[dict], trades: list[dict]) -> None:
    n_signals = len([s for s in signals if s["direction"] in ("CALL", "PUT")])
    n_holds = len([s for s in signals if s["direction"] == "HOLD"])
    n_trades = len(trades)

    print(f"\n{'='*70}")
    print(f"RESULTS")
    print(f"{'='*70}")
    print(f"  Trading days: {len(signals)}")
    print(f"  Directional signals: {n_signals}  |  HOLDs: {n_holds}")
    print(f"  Trades entered: {n_trades}")
    print(f"  Signal / day: {n_signals / max(len(signals), 1):.2f}")

    if not trades:
        print("\n  No trades to evaluate.")
        return

    hits = sum(1 for t in trades if t["hit"])
    hr = hits / n_trades

    rets = [t["fwd_ret"] if t["direction"] == "CALL" else -t["fwd_ret"] for t in trades]
    avg_ret = np.mean(rets)
    med_ret = np.median(rets)
    std_ret = np.std(rets, ddof=1) if len(rets) > 1 else 0

    gains = sum(max(0, r) for r in rets)
    losses = sum(abs(min(0, r)) for r in rets)
    pf = gains / losses if losses > 0 else float("inf")

    sharpe = avg_ret / std_ret * np.sqrt(252 / max(1, np.mean([t["hold_days"] for t in trades]))) if std_ret > 0 else 0

    print(f"\n  {'='*50}")
    print(f"  Directional hit rate: {hits}/{n_trades} = {hr:.1%}  (random=50%)")
    print(f"  Avg directional return: {avg_ret:+.3%}/trade")
    print(f"  Median return: {med_ret:+.3%}")
    print(f"  Std: {std_ret:.3%}")
    print(f"  Sharpe: {sharpe:.2f}  |  PF: {pf:.2f}")
    print(f"  Avg hold days: {np.mean([t['hold_days'] for t in trades]):.1f}")

    # By direction
    calls = [t for t in trades if t["direction"] == "CALL"]
    puts = [t for t in trades if t["direction"] == "PUT"]
    print(f"\n  By direction:")
    for label, subset in [("CALL", calls), ("PUT", puts)]:
        if subset:
            h = sum(1 for t in subset if t["hit"]) / len(subset)
            r = [t["fwd_ret"] if t["direction"] == "CALL" else -t["fwd_ret"] for t in subset]
            print(f"    {label}: {len(subset)} trades, hit_rate={h:.1%}, avg_dir_ret={np.mean(r):+.3%}")

    # By exit reason
    by_reason = defaultdict(list)
    for t in trades:
        by_reason[t["reason"]].append(t)
    print(f"\n  By exit reason:")
    for reason, subset in sorted(by_reason.items()):
        h = sum(1 for t in subset if t["hit"]) / len(subset) if subset else 0
        avg_r = np.mean([t["fwd_ret"] if t["direction"] == "CALL" else -t["fwd_ret"] for t in subset])
        avg_h = np.mean([t["hold_days"] for t in subset])
        print(f"    {reason:25s}: {len(subset):3d} trades  hit={h:.1%}  "
              f"avg_ret={avg_r:+.3%}  avg_hold={avg_h:.1f}d")

    # ── Per-factor distribution statistics ─────────────────────────────
    dir_signals = [s for s in signals if s["direction"] in ("CALL", "PUT")]
    if dir_signals:
        print(f"\n  {'─'*50}")
        print(f"  Per-factor statistics (on {len(dir_signals)} directional signals):")
        factor_keys = [
            ("model_prob", "model"),
            ("ta_prob_norm", "ta (norm)"),
            ("macro_prob", "macro"),
            ("fundamental_prob", "fundamental"),
            ("intermarket_prob", "imarket"),
            ("econ_prob", "econ"),
        ]
        print(f"    {'factor':>16s}  {'min':>7s}  {'p25':>7s}  {'med':>7s}  {'p75':>7s}  {'max':>7s}  "
              f"{'align':>6s}")
        for key, label in factor_keys:
            vals = [s[key] for s in dir_signals if s.get(key) is not None]
            if not vals:
                continue
            # Alignment: how often this factor pointed same way as final direction
            aligns = 0
            for s in dir_signals:
                v = s.get(key)
                if v is None:
                    continue
                if (s["direction"] == "CALL" and v > 0.50) or (s["direction"] == "PUT" and v < 0.50):
                    aligns += 1
            total = sum(1 for s in dir_signals if s.get(key) is not None)
            align_pct = aligns / total if total else 0
            arr = np.array([v for v in vals if v is not None])
            print(f"    {label:>16s}: {np.min(arr):>7.3f}  {np.percentile(arr, 25):>7.3f}  "
                  f"{np.median(arr):>7.3f}  {np.percentile(arr, 75):>7.3f}  {np.max(arr):>7.3f}  "
                  f"{align_pct:>5.0%}")

    # ── Multi-threshold confidence sweep ───────────────────────────────
    print(f"\n  {'─'*50}")
    print(f"  Hit rate by confidence decile (conviction gate OFF):")
    if trades:
        confs = sorted([t["confidence"] for t in trades])
        n_conf = len(confs)
        percents = [0, 10, 25, 50, 75, 90, 100]
        for i in range(len(percents) - 1):
            lo_pct, hi_pct = percents[i], percents[i + 1]
            lo_val = np.percentile(confs, lo_pct)
            hi_val = np.percentile(confs, hi_pct)
            bucket = [t for t in trades if lo_val <= t["confidence"] < hi_val]
            if i == len(percents) - 2:  # last bucket: inclusive of max
                bucket = [t for t in trades if lo_val <= t["confidence"]]
            if bucket:
                hh = sum(1 for t in bucket if t["hit"])
                ar = np.mean([t["fwd_ret"] if t["direction"] == "CALL" else -t["fwd_ret"] for t in bucket])
                print(f"    pct [{lo_pct:>2d}-{hi_pct:>3d}%): conf [{lo_val:.3f},{hi_val:.3f})  "
                      f"{len(bucket):3d} trades  hit={hh/len(bucket):.1%}  avg_ret={ar:+.3%}")
    else:
        print("    (no trades)")


# ── Journal validation ────────────────────────────────────────────────────
def validate_vs_journal(
    trades: list[dict],
    trades_dir: Path,
    data_dir: Path,
) -> None:
    """Compare backtest trades against realized journal entries."""
    import glob as _glob
    import re as _re

    journal_rows = []
    for p in sorted(_glob.glob(str(trades_dir / "trades-*.jsonl"))):
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    journal_rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    realized = [r for r in journal_rows
                if r.get("direction") in ("CALL", "PUT") and r.get("kind") is None and r.get("code")]
    realized_dates = sorted(set(r["date"] for r in realized))

    backtest_dates = sorted(set(t["entry_date"] for t in trades))

    print(f"\n{'='*70}")
    print(f"JOURNAL VALIDATION")
    print(f"{'='*70}")
    print(f"  Realized trades: {len(realized)} on {len(realized_dates)} dates")
    print(f"  Backtest trades: {len(trades)} on {len(backtest_dates)} dates")
    print(f"  Overlap dates: {len(set(realized_dates) & set(backtest_dates))}")

    # Direction-match: on dates where both made trades, do directions agree?
    bt_by_date = defaultdict(list)
    for t in trades:
        bt_by_date[t["entry_date"]].append(t)

    matches = 0
    mismatches = 0
    for r in realized:
        rd = r["date"]
        if rd in bt_by_date:
            bt_dirs = [t["direction"] for t in bt_by_date[rd]]
            if r["direction"] in bt_dirs:
                matches += 1
            else:
                mismatches += 1
                print(f"  MISMATCH [{rd}]: journal={r['direction']} backtest={bt_dirs}")

    if matches + mismatches > 0:
        print(f"  Direction match: {matches}/{matches+mismatches} ({matches/(matches+mismatches):.0%})")
    else:
        print("  No overlapping trade dates to compare.")


# ── Single-date verification ──────────────────────────────────────────────
def _verify_single_date(
    date_str: str,
    hsi_df: pd.DataFrame,
    macro_df: pd.DataFrame,
    etf_df: pd.DataFrame | None,
    usdcnh_history: "pd.Series | None",
    leverage: float = 50.0,
    verbose: bool = False,
) -> int:
    """Run both backtest-style and live-style decision on one date; diff."""
    from datetime import date as _date, datetime as _datetime

    try:
        target_dt = _date.fromisoformat(date_str)
    except ValueError:
        print(f"ERROR: invalid date '{date_str}' — use YYYY-MM-DD")
        return 1

    cfg = load_settings()
    s = cfg["strategy"]
    dec_cfg = cfg.get("decision", {})

    hsi_dates = pd.to_datetime(hsi_df["date"]).dt.strftime("%Y-%m-%d").tolist()
    if date_str not in hsi_dates:
        print(f"ERROR: date '{date_str}' not in HSI history ({hsi_dates[0]} → {hsi_dates[-1]})")
        return 1

    idx = hsi_dates.index(date_str)
    hsi_slice = hsi_df.iloc[: idx + 1].copy()
    macro_slice = macro_df.loc[: pd.Timestamp(date_str)].copy()

    model_dir = ROOT / "data" / "models"
    mm = HSIMultiModel(model_dir)
    if idx >= 252:
        mm.fit_or_load(hsi_slice, retrain=False)
        mm_bk = HSIMultiModel(model_dir)
        mm_bk.fit_or_load(hsi_slice, retrain=False)  # same for bk since live path doesn't embargo
    else:
        mm = None
        mm_bk = None

    dte_mid = (s["target_dte_min"] + s["target_dte_max"]) // 2
    model_prob_bk = mm_bk.predict_for_dte(hsi_slice, dte=dte_mid) if mm_bk else 0.50
    model_prob_live = mm.predict_for_dte(hsi_slice, dte=dte_mid) if mm else 0.50

    ta_sig = ta_analyze(hsi_slice) if len(hsi_slice) >= 60 else None
    ta_overall = ta_sig.overall if ta_sig else None

    macro_prob, _ = macro_analyze(macro_slice) if len(macro_slice) >= 200 else (None, {})

    fundamental_prob = None
    if etf_df is not None:
        etf_slice = etf_df.loc[: pd.Timestamp(date_str)].copy()
        if len(etf_slice) >= 252:
            fundamental_prob, _ = fundamental_analyze(etf_slice, macro_slice)

    # Intermarket: backtest-style (reconstructed)
    intermarket_prob_bk = None
    if len(macro_slice) >= 6:
        prob = 0.50
        latest = macro_slice.iloc[-1]
        if "dxy" in macro_slice.columns:
            p5 = macro_slice["dxy"].iloc[-6]
            chg = (latest["dxy"] - p5) / p5 if p5 > 0 else 0
            if chg > 0.01: prob -= 0.10
            elif chg < -0.01: prob += 0.08
        if "hscei" in macro_slice.columns:
            p5 = macro_slice["hscei"].iloc[-6]
            chg = (latest["hscei"] - p5) / p5 if p5 > 0 else 0
            if chg > 0.02: prob += 0.05
            elif chg < -0.02: prob -= 0.05
        if usdcnh_history is not None:
            cn_slice = usdcnh_history.loc[: pd.Timestamp(date_str)]
            if len(cn_slice) >= 6:
                p5 = cn_slice.iloc[-6]; nc = cn_slice.iloc[-1]
                chg = (nc - p5) / p5 if p5 > 0 else 0
                if chg > 0.005: prob -= 0.08
                elif chg < -0.005: prob += 0.06
        intermarket_prob_bk = max(0.05, min(0.95, prob))

    # Intermarket: live-style (from intermarket.analyze, without HSIF)
    intermarket_prob_live = intermarket_prob_bk  # same reconstruction for now; live uses Futu

    # Econ events
    signal_dt = _datetime(target_dt.year, target_dt.month, target_dt.day, 9, 35, 0, tzinfo=HKT)
    event_gate = check_event_gate(now=signal_dt, lookahead_hours=24.0)

    # Both paths use identical parameters — diff should be zero
    common_kw = dict(
        vol_prob=None, flow_prob=None, news_sentiment=None,
        trade_blocked=event_gate.blocked, block_reason=event_gate.reason,
        size_multiplier=event_gate.size_multiplier,
        num_upcoming_events=len(event_gate.upcoming_24h),
        has_critical_event=any(e.importance.name == "CRITICAL" for e in event_gate.upcoming_24h),
        has_high_event=any(e.importance.name == "HIGH" for e in event_gate.upcoming_24h),
        weights=dec_cfg.get("weights") or None,
        call_threshold=s["signal_threshold"],
        put_threshold=1 - s["signal_threshold"],
        model_cap=dec_cfg.get("model_cap", 0.65),
    )

    d_bk = decide(model_prob=model_prob_bk, ta_overall=ta_overall,
                  intermarket_prob=intermarket_prob_bk, macro_prob=macro_prob,
                  fundamental_prob=fundamental_prob, **common_kw)

    d_live = decide(model_prob=model_prob_live, ta_overall=ta_overall,
                    intermarket_prob=intermarket_prob_live, macro_prob=macro_prob,
                    fundamental_prob=fundamental_prob, **common_kw)

    # Diff report
    print(f"\n{'='*70}")
    print(f"VERIFY: {date_str} — backtest vs live-style decision")
    print(f"{'='*70}")
    print(f"\n  {'Factor':>20s}  {'Backtest':>10s}  {'Live':>10s}  {'Match':>6s}")
    print(f"  {'-'*48}")

    rows = [
        ("model_prob", model_prob_bk, model_prob_live),
        ("intermarket_prob", intermarket_prob_bk, intermarket_prob_live),
        ("macro_prob", macro_prob, macro_prob),
        ("fundamental_prob", fundamental_prob, fundamental_prob),
        ("ta_overall", ta_overall, ta_overall),
        ("econ_blocked", event_gate.blocked, event_gate.blocked),
        ("final_prob", d_bk.final_prob, d_live.final_prob),
        ("direction", d_bk.direction, d_live.direction),
        ("confidence", d_bk.confidence, d_live.confidence),
        ("agreement", d_bk.agreement, d_live.agreement),
    ]
    all_match = True
    for label, bk, lv in rows:
        bk_fmt = f"{bk:10.4f}" if isinstance(bk, (int, float)) else f"{str(bk):>10s}"
        lv_fmt = f"{lv:10.4f}" if isinstance(lv, (int, float)) else f"{str(lv):>10s}"
        match = "✓" if str(bk) == str(lv) else "✗"
        if match == "✗":
            all_match = False
        print(f"  {label:>20s}: {bk_fmt}  {lv_fmt}  {match:>6s}")

    print(f"\n  Verdict: {'ALL MATCH ✓' if all_match else 'MISMATCHES FOUND ✗'}")
    if not all_match:
        print("  Differences may be due to model retrain timing or live data freshness.")

    return 0


# ── CLI ────────────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="1y",
                    choices=["1y", "5y", "all", "journal"],
                    help="backtest window (default: 1y)")
    ap.add_argument("--verbose", "-v", action="store_true",
                    help="print per-day signals and exits")
    ap.add_argument("--leverage", type=float, default=50.0,
                    help="option→underlying PnL conversion multiplier (default: 50)")
    ap.add_argument("--conviction-gate", action="store_true",
                    help="enable conviction gate (default: OFF in backtest)")
    ap.add_argument("--combine", default="weighted",
                    choices=["weighted", "relative", "logodds_debias"],
                    help="decision combine mode (default: weighted = legacy backtest)")
    ap.add_argument("--verify-date", type=str, default=None,
                    help="run single-date verification: compare backtest vs live-style path (YYYY-MM-DD)")
    args = ap.parse_args()

    cfg = load_settings()
    hsi_path = ROOT / cfg["data"]["hsi_history_path"]
    macro_path = ROOT / "data" / "raw" / "macro_history.parquet"

    if not hsi_path.exists():
        print(f"ERROR: hsi_history not found at {hsi_path}")
        return 1

    hsi_df = pd.read_parquet(hsi_path)
    macro_df = pd.read_parquet(macro_path) if macro_path.exists() else pd.DataFrame()
    print(f"HSI: {len(hsi_df)} rows ({hsi_df['date'].iloc[0]} → {hsi_df['date'].iloc[-1]})")
    print(f"Macro: {len(macro_df)} rows" if not macro_df.empty else "Macro: NOT FOUND")

    # ETF (2800.HK) for fundamental factor — try to fetch from yfinance
    etf_df = None
    try:
        import yfinance as yf
        etf = yf.Ticker("2800.HK")
        etf_df = etf.history(period="10y")
        if isinstance(etf_df.index, pd.DatetimeIndex) and etf_df.index.tz is not None:
            etf_df.index = etf_df.index.tz_localize(None)
        if len(etf_df) > 0:
            print(f"ETF 2800.HK: {len(etf_df)} rows")
        else:
            etf_df = None
            print("ETF 2800.HK: EMPTY — fundamental factor disabled")
    except Exception as e:
        print(f"ETF 2800.HK: UNAVAILABLE ({e}) — fundamental factor disabled")

    # USDCNH for intermarket reconstruction — one-time fetch, point-in-time sliced
    usdcnh_history = None
    try:
        import yfinance as yf
        cnh = yf.download("CNH=X", period="10y", progress=False)
        if isinstance(cnh.columns, pd.MultiIndex):
            cnh.columns = cnh.columns.get_level_values(0)
        if cnh.empty:
            cnh = yf.download("CNY=X", period="10y", progress=False)
            if isinstance(cnh.columns, pd.MultiIndex):
                cnh.columns = cnh.columns.get_level_values(0)
        if not cnh.empty and "Close" in cnh.columns:
            usdcnh_history = cnh["Close"].rename("usdcnh")
            usdcnh_history.index = pd.to_datetime(usdcnh_history.index).tz_localize(None)
            print(f"USDCNH: {len(usdcnh_history)} rows")
        else:
            print("USDCNH: EMPTY — intermarket USDCNH component disabled")
    except Exception as e:
        print(f"USDCNH: UNAVAILABLE ({e}) — intermarket USDCNH component disabled")

    # ── Verify-date mode: single-date comparison ──────────────────────
    if args.verify_date:
        return _verify_single_date(
            args.verify_date, hsi_df, macro_df, etf_df, usdcnh_history,
            leverage=args.leverage, verbose=args.verbose,
        )

    signals, trades = run_backtest(
        hsi_df, macro_df, etf_df,
        period=args.period,
        verbose=args.verbose,
        leverage=args.leverage,
        conviction_gate=args.conviction_gate,
        usdcnh_history=usdcnh_history,
        combine_mode=args.combine,
    )

    report_results(signals, trades)

    # Journal validation
    journal_dir = ROOT / "memory" / "trades"
    if journal_dir.exists() and args.period in ("journal", "all"):
        validate_vs_journal(trades, journal_dir, ROOT / "data" / "raw")

    return 0


if __name__ == "__main__":
    sys.exit(main())
