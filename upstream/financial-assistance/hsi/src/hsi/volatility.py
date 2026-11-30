"""Volatility regime factor for HSI options.

Computes a VHSI proxy from the option chain's implied volatilities:
  - Weighted average IV across strikes (ATM-weighted)
  - IV skew (PUT IV vs CALL IV at same delta)
  - IV term structure (front-month vs back-month)
  - IV percentile vs historical (event-driven spike detection)

Returns a VolSignal with a directional probability (0-1):
  - High vol (>25% IV) → fear, contrarian BULLISH (buy fear)
  - Low vol (<15% IV) → complacency, BEARISH
  - Rising vol → trend following (bearish for calls)
  - Falling vol → trend following (bullish for calls)
  - Extreme PUT skew (>5%) → panic, contrarian BULLISH
  - Event-elevated IV (>80th percentile) → REDUCE contrarian signal
    (don't buy into fear that will evaporate post-event — IV crush risk)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)

# ── IV history tracking for percentile computation ────────────────────
# Located inside hsi/data/processed/ — co-located with the rest of the HSI
# project state. (Previously this was at parents[3] which is the FINANCIAL-ASSISTANCE
# repo root, not hsi/. The mismatch caused the file to be written to a
# different location than the config and the spike detection to silently
# fail with < 10 readings.)
_IV_HISTORY_FILE = Path(__file__).resolve().parents[2] / "data" / "processed" / "iv_history.jsonl"
_IV_HISTORY_MAX = 120  # keep ~4 months of daily readings
_MIN_HISTORY_FOR_PERCENTILE = 5  # min readings to compute a meaningful percentile


def _load_iv_history() -> list[float]:
    """Load historical IV readings from JSONL file, normalized to decimal form.

    Some legacy entries were stored as percentages (>1) and some as decimals (<1).
    All entries are normalized to decimal form (0-1 scale) at load time.
    """
    if not _IV_HISTORY_FILE.exists():
        return []
    values = []
    try:
        with open(_IV_HISTORY_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    v = float(entry.get("iv", entry.get("avg_iv", 0)))
                    # Normalize: if > 1, treat as percentage and convert
                    if v > 1.0:
                        v = v / 100.0
                    if 0 < v <= 5.0:  # sanity bound: skip garbage
                        values.append(v)
                except (json.JSONDecodeError, ValueError, KeyError):
                    continue
    except Exception:
        return []
    return values[-_IV_HISTORY_MAX:]  # keep most recent


def _save_iv_reading(avg_iv: float) -> None:
    """Append current IV reading to history (always in decimal form)."""
    _IV_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Defensive: convert to decimal if caller passed a percentage by mistake
    iv_decimal = avg_iv / 100.0 if avg_iv > 1.0 else avg_iv
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "iv": round(iv_decimal, 6),
    }
    try:
        with open(_IV_HISTORY_FILE, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        log.warning("iv_history_write_failed", err=str(e))


def iv_percentile(current_iv: float) -> tuple[float, float]:
    """Return (percentile of current IV in history, median IV).

    percentile: 0-1 where 0.80 means current IV exceeds 80% of historical readings.
    """
    history = _load_iv_history()
    if len(history) < _MIN_HISTORY_FOR_PERCENTILE:
        return 0.50, current_iv  # not enough data, assume median

    median = float(np.median(history))
    percentile = float(np.mean([1.0 if v <= current_iv else 0.0 for v in history]))
    return percentile, median


def detect_event_iv_spike(
    current_iv: float,
    percentile_threshold: float = 0.80,
    spike_ratio: float = 1.3,
) -> tuple[bool, str]:
    """Detect if current IV is elevated by an event.

    Returns (is_spike, reason).
    Event-driven IV spikes mean: don't buy options (IV crush risk post-event).
    """
    pct, median = iv_percentile(current_iv)

    if pct >= percentile_threshold and current_iv > median * spike_ratio:
        return True, (
            f"Event-driven IV spike: current={current_iv:.1%} "
            f"median={median:.1%} percentile={pct:.0%}. "
            f"IV crush risk — avoid buying options."
        )

    if pct >= 0.90:
        return True, (
            f"Extreme IV: current={current_iv:.1%} "
            f"vs median={median:.1%} (p{pct:.0f}). "
            f"Likely event-driven. Reduce position."
        )

    return False, ""


@dataclass
class VolSignal:
    avg_iv: float          # weighted average ATM IV (0-1)
    put_iv: float          # avg IV for PUTs at ~40 delta
    call_iv: float         # avg IV for CALLs at ~40 delta
    iv_skew: float         # put_iv - call_iv (>0 = puts more expensive = fear)
    iv_percentile: float   # 0-1 where current IV sits in history
    iv_median: float       # median historical IV
    iv_spike: bool         # is current IV event-elevated?
    iv_spike_reason: str   # explanation if spike detected
    direction: str         # "BULL" | "BEAR" | "NEUTRAL"
    confidence: float      # 0-1 confidence in direction
    prob_up: float         # 0-1 probability of HSI going up
    # Whether real chain data backed this signal. When False, prob_up is a
    # placeholder (0.5) and callers MUST exclude the signal from the decision
    # blend (pass None) rather than let a fake-neutral dilute real signals.
    # The HSI paper chain frequently returns no implied_vol/greeks (illiquid
    # sim market); without this flag, vol silently contributed weight 0.17 of
    # pure noise to every decision.
    data_ok: bool = True


def _normalize_iv(v: float) -> float:
    """Normalize IV to decimal form (0-1 scale).

    Futu returns IV in PERCENT form (e.g. 25.5 for 25.5%). All internal logic
    uses decimal form (0.255 for 25.5%). Auto-detect: if v > 1.0, treat as
    percentage and divide by 100.
    """
    if v is None or v <= 0:
        return 0.0
    if v > 1.0:
        return v / 100.0
    return v


def _atm_iv(chain: pd.DataFrame) -> float:
    """Weighted average IV of near-ATM options, in decimal form (0-1 scale)."""
    if "implied_vol" not in chain.columns or "strike_price" not in chain.columns:
        return 0.0
    df = chain[chain["implied_vol"].notna() & (chain["implied_vol"] > 0)].copy()
    if df.empty:
        return 0.0
    # Normalize to decimal
    df["implied_vol"] = df["implied_vol"].apply(_normalize_iv)
    df = df[df["implied_vol"] > 0]
    if df.empty:
        return 0.0
    if "last_price" in df.columns:
        df = df[df["last_price"] > 0]
    if df.empty:
        return float(df["implied_vol"].median())
    vol_col = "opt_volume" if "opt_volume" in df.columns else None
    if vol_col and df[vol_col].sum() > 0:
        w = df[vol_col].fillna(0).values
        return float(np.average(df["implied_vol"].values, weights=w))
    return float(df["implied_vol"].median())


def _delta_iv(
    chain: pd.DataFrame, option_type: str, target_delta: float
) -> float:
    """Average IV for options near a target delta (e.g. CALL at 0.40 delta),
    in decimal form (0-1 scale)."""
    if "implied_vol" not in chain.columns or "delta" not in chain.columns:
        return 0.0
    if "option_type" not in chain.columns:
        return 0.0
    df = chain[
        (chain["option_type"] == option_type)
        & chain["implied_vol"].notna()
        & (chain["implied_vol"] > 0)
        & chain["delta"].notna()
    ].copy()
    if df.empty:
        return 0.0
    df["implied_vol"] = df["implied_vol"].apply(_normalize_iv)
    df = df[df["implied_vol"] > 0]
    if df.empty:
        return 0.0
    df["delta_err"] = (df["delta"].abs() - abs(target_delta)).abs()
    closest = df.nsmallest(min(10, len(df)), "delta_err")
    vol_col = "opt_volume" if "opt_volume" in closest.columns else None
    if vol_col and closest[vol_col].sum() > 0:
        w = closest[vol_col].fillna(0).values
        return float(np.average(closest["implied_vol"].values, weights=w))
    return float(closest["implied_vol"].median())


def analyze(chain: pd.DataFrame, prev_iv: float | None = None) -> VolSignal:
    """Compute volatility regime signal from the option chain.

    chain: DataFrame from hsi_option_chain_with_greeks() with delta, implied_vol, etc.
    prev_iv: previous run's avg_iv for trend analysis (optional).

    Returns a VolSignal with prob_up in [0.05, 0.95] (clamped — saturation to 1.0/0.0
    is not a probability, it is a binary flag and breaks downstream blending).
    Confidence is reported separately from prob_up.
    """
    avg = _atm_iv(chain)
    put_iv = _delta_iv(chain, "PUT", -0.40)
    call_iv = _delta_iv(chain, "CALL", 0.40)
    skew = put_iv - call_iv

    # IV percentile and event spike detection
    iv_pct, iv_med = iv_percentile(avg)
    is_spike, spike_reason = detect_event_iv_spike(avg)

    # Direction logic
    prob_up = 0.50
    confidence = 0.0
    direction = "NEUTRAL"

    if avg <= 0:
        return VolSignal(
            avg_iv=avg, put_iv=put_iv, call_iv=call_iv, iv_skew=skew,
            iv_percentile=iv_pct, iv_median=iv_med,
            iv_spike=is_spike, iv_spike_reason=spike_reason,
            direction="NEUTRAL", confidence=0.0, prob_up=0.50,
            data_ok=False,  # no IV in chain → signal is unavailable, not neutral
        )

    # 1. Level: high IV = fear = contrarian bull
    #    BUT: if IV is event-elevated, reduce contrarian signal
    #    (risk of IV crush post-event erases option value)
    spike_discount = 0.30 if is_spike else 1.0  # reduce contrarian signal by 70% during spikes

    if avg > 0.30:
        prob_up += (avg - 0.30) * 1.5 * spike_discount
        confidence += 0.25 * spike_discount
    elif avg > 0.25:
        prob_up += (avg - 0.25) * 1.0 * spike_discount
        confidence += 0.15 * spike_discount
    elif avg < 0.12:
        prob_up -= (0.12 - avg) * 1.5
        confidence += 0.15
    elif avg < 0.15:
        prob_up -= (0.15 - avg) * 1.0
        confidence += 0.10

    # 2. Skew: high put skew = panic = contrarian bull
    #    Same event-spike discount applies.
    #    DAMPENED: was `* 5.0` which saturated prob to 1.0 instantly on any
    #    meaningful skew. Now `* 1.5` and capped at 0.10 contribution.
    if skew > 0.05:
        prob_up += min(0.10, (skew - 0.05) * 1.5) * spike_discount
        confidence += 0.20 * spike_discount
    elif skew > 0.02:
        prob_up += min(0.05, (skew - 0.02) * 1.0) * spike_discount
        confidence += 0.10 * spike_discount

    # 3. Trend: rising IV = bearish for calls
    if prev_iv is not None and prev_iv > 0:
        iv_change = (avg - prev_iv) / prev_iv
        if iv_change > 0.10:
            prob_up -= 0.10
            confidence += 0.10
        elif iv_change < -0.10:
            prob_up += 0.10
            confidence += 0.10

    # 4. Event spike: if extreme, pull toward neutral
    if is_spike and iv_pct >= 0.95:
        # Very extreme IV — pull strongly toward neutral
        prob_up = 0.50 + (prob_up - 0.50) * 0.3
        confidence *= 0.5

    # CLAMP: prob_up must stay in (0.05, 0.95). Saturated values are not
    # probabilities and break downstream blending (a factor returning 1.0
    # dominates any weighted average). Use `confidence` to express certainty
    # instead.
    prob_up = max(0.05, min(0.95, prob_up))
    confidence = min(max(confidence, 0.0), 1.0)

    if prob_up > 0.55:
        direction = "BULL"
    elif prob_up < 0.45:
        direction = "BEAR"

    # Save IV reading to history for percentile tracking
    _save_iv_reading(avg)

    return VolSignal(
        avg_iv=round(avg, 4),
        put_iv=round(put_iv, 4),
        call_iv=round(call_iv, 4),
        iv_skew=round(skew, 4),
        iv_percentile=round(iv_pct, 2),
        iv_median=round(iv_med, 4),
        iv_spike=is_spike,
        iv_spike_reason=spike_reason,
        direction=direction,
        confidence=round(confidence, 2),
        prob_up=round(prob_up, 4),
        data_ok=True,
    )


# ── self-test ──
if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from hsi.client import FutuClient
    from hsi.config import load_settings

    cfg = load_settings()
    env = cfg["env"]
    client = FutuClient(
        host=env["futu_host"], port=env["futu_port"],
        trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
    )
    if not client.ping():
        print("OpenD unreachable"); sys.exit(2)
    exps = client.hsi_option_expiries()
    from datetime import date
    from hsi.strategy import pick_target_expiries
    target = pick_target_expiries(exps, today=date.today(), dte_min=14, dte_max=35)
    if target:
        chain = client.hsi_option_chain_with_greeks(start=target[0], end=target[0])
        sig = analyze(chain)
        print(f"Volatility: AVG_IV={sig.avg_iv:.2%}  PUT_IV={sig.put_iv:.2%}  "
              f"CALL_IV={sig.call_iv:.2%}  SKEW={sig.iv_skew:+.2%}")
        print(f"IV percentile: {sig.iv_percentile:.0%}  median={sig.iv_median:.2%}")
        print(f"IV spike: {sig.iv_spike}  {sig.iv_spike_reason}")
        print(f"Direction: {sig.direction}  P(up)={sig.prob_up:.4f}  conf={sig.confidence:.2f}")
    client.close()
