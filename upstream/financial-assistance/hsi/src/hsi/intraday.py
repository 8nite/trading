"""Intraday session-momentum signal for HSI (10th decision factor).

Research basis (2026-08-14 digest, memory/profitability-research-round2):
- Gao, Han, Li, Zhou (JFE 2018) "Market Intraday Momentum": the first
  half-hour return predicts the last half-hour return on equity indexes;
  stronger on high-vol / high-volume days. HK's 09:30 open is the
  information-rich session (overnight US + China news, 12:00 lunch break).
- Signal horizon is hours; our options live days (DTE 4-11), so this is a
  TIMING/confirmation input with modest weight — it nudges the blend toward
  what price is actually doing today, complementing the mostly daily-bar
  factors (model/TA/fundamental are end-of-day).

Construction:
- Fetch today's 5-minute bars (Futu returns HKT time_key).
- session_ret = latest close / day open - 1 (09:30 onward, lunch excluded).
- ret30 = 09:30-10:00 first-30-minute return (the Gao et al. predictor);
  contributes half-weight once formed (after 10:00 HKT).
- Normalize by the previous session's high-low range so a 0.4% move means
  the same thing in calm and wild tapes.
- prob_up = 0.5 + 0.30 * tanh(combined / (0.5 * prev_range)), clamped
  [0.30, 0.70] — bounded by design: a 10th factor must not be able to
  single-handedly push the blend out of the no-trade band.

data_ok=False (bars unavailable / pre-open / <5 bars) → callers pass None
so the decision engine drops the weight (same contract as volatility/flow).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from .logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class IntradaySignal:
    prob_up: float          # 0-1, clamped [0.30, 0.70]
    session_ret: float      # day-open → latest close
    ret30: float | None     # 09:30-10:00 HKT first-30-min return (None pre-10:00)
    bars_today: int
    data_ok: bool


def session_momentum(bars_5m: pd.DataFrame) -> IntradaySignal:
    """Compute the session-momentum prob from Futu 5-minute bars.

    bars_5m: DataFrame from client.hsi_history(ktype="K_5M") with at least
    'time_key' (str, HKT), 'open', 'close', 'high', 'low' columns.
    """
    not_ok = IntradaySignal(0.50, 0.0, None, 0, False)
    if bars_5m is None or bars_5m.empty or "time_key" not in bars_5m.columns:
        return not_ok

    df = bars_5m.copy()
    # Sessions are HKT dates per Futu. The LAST bar's date = current/latest
    # session — immune to host-clock tz confusion (host runs ET).
    df["date"] = df["time_key"].astype(str).str.slice(0, 10)
    df["hhmm"] = df["time_key"].astype(str).str.slice(11, 16)
    last_date = df["date"].iloc[-1]
    today = df[df["date"] == last_date]
    prev = df[df["date"] < last_date]

    if len(today) < 5 or prev.empty:
        return not_ok

    # Trading day = morning + afternoon (lunch 12:00-13:00 has no bars).
    # Drop any pre-open auction prints (09:00-09:29).
    today = today[today["hhmm"] >= "09:30"]
    if len(today) < 5:
        return not_ok

    day_open = float(today["open"].iloc[0])
    last_close = float(today["close"].iloc[-1])
    if day_open <= 0:
        return not_ok
    session_ret = last_close / day_open - 1.0

    # First 30 minutes: 09:30 <= t < 10:00
    f30 = today[today["hhmm"] < "10:00"]
    ret30: float | None = None
    if len(f30) >= 4 and f30["hhmm"].iloc[0] <= "09:35":
        o30, c30 = float(f30["open"].iloc[0]), float(f30["close"].iloc[-1])
        if o30 > 0:
            ret30 = c30 / o30 - 1.0

    # Scale: previous session's high-low range as a FRACTION of price (robust,
    # no rolling state) — must match session_ret's dimensionless units.
    prev_day = prev[prev["date"] == prev["date"].iloc[-1]]
    prev_range = float(prev_day["high"].max() - prev_day["low"].min())
    prev_close = float(prev_day["close"].iloc[-1])
    if prev_range <= 0 or prev_close <= 0:
        return not_ok
    range_frac = prev_range / prev_close

    # Combine: session-so-far is the main term; once the Gao et al. window
    # (first 30 min) has formed it contributes half again.
    combined = session_ret + (0.5 * ret30 if ret30 is not None else 0.0)
    x = combined / (0.5 * range_frac)
    prob = 0.50 + 0.30 * math.tanh(x)
    prob = max(0.30, min(0.70, prob))

    log.info(
        "intraday_momentum",
        session_ret=round(session_ret, 5),
        ret30=None if ret30 is None else round(ret30, 5),
        range_frac=round(range_frac, 5),
        bars=len(today),
        prob_up=round(prob, 3),
    )
    return IntradaySignal(
        prob_up=round(prob, 4),
        session_ret=round(session_ret, 5),
        ret30=None if ret30 is None else round(ret30, 5),
        bars_today=int(len(today)),
        data_ok=True,
    )
