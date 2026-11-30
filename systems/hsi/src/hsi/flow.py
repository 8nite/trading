"""Flow factors for HSI options: put/call ratio + short selling proxy.

Uses data we already fetch from the option chain:
  - Put/Call volume ratio
  - Put/Call open interest ratio

High PCR → too many puts → contrarian BULLISH
Low PCR  → too many calls → contrarian BEARISH
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class FlowSignal:
    pc_volume_ratio: float    # put_volume / call_volume
    pc_oi_ratio: float        # put_open_interest / call_open_interest
    direction: str
    confidence: float
    prob_up: float             # 0-1 probability HSI up
    # Whether real volume/OI backed this signal. When False, prob_up is a
    # placeholder (0.5) and callers MUST exclude the signal from the blend
    # (pass None). The HSI paper chain often returns opt_volume=0 / OI=0 for
    # every strike; without this flag, flow silently contributed weight 0.10
    # of pure noise to every decision.
    data_ok: bool = True


def analyze(chain: pd.DataFrame) -> FlowSignal:
    """Compute flow signal from put/call ratios.

    Uses volume and open interest from the option chain.
    """
    if "option_type" not in chain.columns:
        return FlowSignal(
            pc_volume_ratio=1.0, pc_oi_ratio=1.0,
            direction="NEUTRAL", confidence=0.0, prob_up=0.50,
            data_ok=False,
        )

    calls = chain[chain["option_type"] == "CALL"]
    puts = chain[chain["option_type"] == "PUT"]

    # Volume ratio
    call_vol = 0.0
    put_vol = 0.0
    if "opt_volume" in chain.columns:
        call_vol = float(calls["opt_volume"].fillna(0).sum())
        put_vol = float(puts["opt_volume"].fillna(0).sum())
    pc_vol = put_vol / call_vol if call_vol > 0 else 1.0

    # Open interest ratio
    call_oi = 0.0
    put_oi = 0.0
    if "open_interest" in chain.columns:
        call_oi = float(calls["open_interest"].fillna(0).sum())
        put_oi = float(puts["open_interest"].fillna(0).sum())
    pc_oi = put_oi / call_oi if call_oi > 0 else 1.0

    # Data-quality gate: if there is no volume AND no open interest anywhere
    # in the chain, the ratios are meaningless (1.0/1.0 defaults). Mark the
    # signal unavailable so the decision engine drops its weight instead of
    # blending in a fake-neutral 0.5.
    data_ok = (call_vol + put_vol + call_oi + put_oi) > 0

    # Direction logic: contrarian
    prob_up = 0.50
    confidence = 0.0

    if pc_vol > 0 and pc_oi > 0:
        # Blend volume and OI ratios (volume weighted more)
        blended = pc_vol * 0.6 + pc_oi * 0.4

        if blended > 1.6:
            prob_up = 0.62  # extreme puts → contrarian bull
            confidence = 0.30
        elif blended > 1.2:
            prob_up = 0.57
            confidence = 0.20
        elif blended < 0.6:
            prob_up = 0.38  # extreme calls → contrarian bear
            confidence = 0.25
        elif blended < 0.8:
            prob_up = 0.44
            confidence = 0.15

    direction = "NEUTRAL"
    if prob_up > 0.55:
        direction = "BULL"
    elif prob_up < 0.45:
        direction = "BEAR"

    return FlowSignal(
        pc_volume_ratio=round(pc_vol, 3),
        pc_oi_ratio=round(pc_oi, 3),
        direction=direction,
        confidence=round(confidence, 2),
        prob_up=round(prob_up, 4),
        data_ok=data_ok,
    )
