"""Decision engine: combine signals into a final CALL/PUT/HOLD.

Signals (sum to 1.10):
  - model:        Multi-horizon HistGradientBoosting P(up), DTE-aligned (weight 0.14)
  - ta:           10-indicator technical analysis (weight 0.10)
  - macro:        Bonds/VIX/DXY/SPY momentum + curve analysis (weight 0.18)
  - fundamental:  Dividend-yield + Fed-model z-score (weight 0.12)
  - volatility:   VHSI proxy from option chain IVs, IV-spike-aware (weight 0.10)
  - flow:         Put/Call ratio contrarian (weight 0.06)
  - news:         RSS+VADER+ZH lexicon sentiment (weight 0.08)
  - intermarket:  DXY, HSCEI, USDCNH (weight 0.06)
  - intraday:     Session momentum from 5m bars (weight 0.10)
  - futures:      Overnight gap + basis + 1h futures momentum (weight 0.16)

Economic events act as gating (trade_blocked & size_multiplier).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

try:
    from .logging_setup import get_logger
except ImportError:
    from hsi.logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class Decision:
    # Inputs (raw probabilities)
    model_prob: float
    ta_prob: float
    vol_prob: float = 0.50
    flow_prob: float = 0.50
    news_prob: float = 0.50
    intermarket_prob: float = 0.50
    econ_event_prob: float = 0.50  # 0.50 = neutral (econ events now gate-only)
    macro_prob: float = 0.50       # added so the journal/dashboards can attribute weight
    fundamental_prob: float = 0.50  # (previously only inside the rationale string)
    intraday_prob: float = 0.50     # session momentum (5m bars); 0.50 = unavailable
    futures_prob: float = 0.50      # overnight gap + basis + futures momentum (0.50 = unavailable)
    # Combine & smoothing configuration (v07y)
    raw_prob: float = 0.50
    final_prob: float = 0.50
    combine_mode: str = "weighted"
    smoothing_enabled: bool = False
    smoothing_span: int = 3
    direction: str = "HOLD"    # "CALL" | "PUT" | "HOLD"
    confidence: float = 0.0
    agreement: str = "no_signal"
    # Trade gating
    trade_blocked: bool = False       # hard block from events or MiroFish
    block_reason: str = ""
    size_multiplier: float = 1.0      # 1.0=full, 0.5=half, 0.0=blocked
    # Provenance
    weights: dict[str, float] = field(default_factory=dict)
    rationale: str = ""
    mirofish: dict = field(default_factory=dict)


def apply_mirofish_gate(
    decision: Decision,
    gate,
    *,
    max_contracts: int,
    quantity_one_entry: bool = False,
) -> Decision:
    """Apply a validated gate to a new entry without changing its direction.

    Larger sleeves keep fractional sizing.  A whole-contract result of zero is
    a hard block, including the quantity-one learning-budget path.
    """
    attribution = gate.as_dict()
    attribution["blocked"] = False
    max_contracts = max(1, int(max_contracts))
    attribution.update(max_contracts=max_contracts, quantity_one_entry=bool(quantity_one_entry))
    if gate.applied and gate.factor < 1.0 and (
        decision.direction in ("CALL", "PUT") or quantity_one_entry
    ):
        factor = max(0.0, min(1.0, float(gate.factor)))
        decision.size_multiplier = max(0.0, min(1.0, decision.size_multiplier * factor))
        projected = math.floor((1 if quantity_one_entry else max_contracts) * factor)
        attribution["projected_contracts"] = projected
        if projected < 1:
            attribution["blocked"] = True
            if not decision.trade_blocked:
                decision.trade_blocked = True
                decision.block_reason = "MIROFISH_BLOCK"
    decision.mirofish = attribution
    return decision


# ── Normalizers ────────────────────────────────────────────────────────
def news_to_prob(sentiment: float, k: float = 4.0) -> float:
    return 1.0 / (1.0 + math.exp(-k * sentiment))


def ta_to_prob(overall: float, k: float = 3.0) -> float:
    return 1.0 / (1.0 + math.exp(-k * overall))


def _cap_model(p: float, cap: float = 0.65) -> float:
    """Cap model probability to avoid overconfidence drowning out other signals."""
    if p > cap:
        return cap + (p - cap) * 0.1
    return p


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def expanding_logit_biases(history: list[dict], min_hist: int = 10) -> dict[str, float]:
    """Per-signal expanding mean of logits over prior days (point-in-time).

    Signals with < min_hist observations get no bias (no centering) — cold
    start reproduces the plain log-odds combine.
    """
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for probs in history:
        for k, v in probs.items():
            if isinstance(v, (int, float)) and v is not None:
                sums[k] = sums.get(k, 0.0) + _logit(float(v))
                counts[k] = counts.get(k, 0) + 1
    return {k: sums[k] / counts[k] for k in sums if counts[k] >= min_hist}


# ── Main ───────────────────────────────────────────────────────────────
def decide(
    model_prob: float,
    *,
    ta_overall: float | None = None,
    vol_prob: float | None = None,
    flow_prob: float | None = None,
    news_sentiment: float | None = None,
    intermarket_prob: float | None = None,
    macro_prob: float | None = None,
    fundamental_prob: float | None = None,
    intraday_prob: float | None = None,
    futures_prob: float | None = None,
    # Economic events (now used solely for hard gating & size scaling)
    trade_blocked: bool = False,
    block_reason: str = "",
    size_multiplier: float = 1.0,
    num_upcoming_events: int = 0,
    has_critical_event: bool = False,
    has_high_event: bool = False,
    # Config
    weights: dict[str, float] | None = None,
    call_threshold: float = 0.53,
    put_threshold: float = 0.47,
    model_cap: float = 0.65,
    # Combine & smoothing configuration (v07y)
    combine_mode: str = "weighted",  # "weighted" | "relative" | "logodds_debias"
    smoothing_enabled: bool = False,
    smoothing_span: int = 3,
    prev_prob: float | None = None,
    combine_biases: dict[str, float] | None = None,  # logodds_debias only: per-signal logit offsets
    # Veto: if model is extreme AND 3+ non-model factors all disagree, force HOLD
    model_veto_threshold: float = 0.35,  # |model - 0.5| > 0.35 (i.e. P>0.85 or P<0.15) triggers veto check
    veto_disagreement: float = 0.10,     # non-model factor must disagree by this much
) -> Decision:
    """Combine signals into a final decision. Missing signals gracefully degrade.

    Economic events act as hard/soft gating (trade_blocked and size_multiplier),
    not as an uncertainty drag inside the weighted average.
    """
    # Default weights (sum to 1.10)
    # Macro is the strongest standalone signal (Sharpe 0.54-0.75 across horizons).
    # Futures provides the leading overnight gap + basis timing.
    w = {
        "model": 0.14,
        "ta": 0.10,
        "macro": 0.18,
        "fundamental": 0.12,
        "volatility": 0.10,
        "flow": 0.06,
        "news": 0.08,
        "intermarket": 0.06,
        "intraday": 0.10,
        "futures": 0.16,
    }
    if weights:
        w.update(weights)

    # Build probability map
    probs: dict[str, float | None] = {
        "model": _cap_model(model_prob, model_cap),
        "ta": ta_to_prob(ta_overall) if ta_overall is not None else None,
        "volatility": vol_prob if vol_prob is not None else None,
        "flow": flow_prob if flow_prob is not None else None,
        "news": news_to_prob(news_sentiment) if news_sentiment is not None else None,
        "intermarket": intermarket_prob if intermarket_prob is not None else None,
        "macro": macro_prob if macro_prob is not None else None,
        "fundamental": fundamental_prob if fundamental_prob is not None else None,
        "intraday": intraday_prob if intraday_prob is not None else None,
        "futures": futures_prob if futures_prob is not None else None,
    }

    # Weighted average with redistribution
    active_w = sum(w[k] for k, v in probs.items() if v is not None and k in w)
    if active_w == 0:
        active_w = 1.0

    weighted_sum = 0.0
    for k, v in probs.items():
        if v is not None and k in w:
            weighted_sum += w[k] * v
    weighted_avg = weighted_sum / active_w

    if combine_mode == "relative":
        # Relative-score combine mode per architecture A2:
        # Conflicting signals cancel via 2*p_up/(p_up+p_down)-1 shape instead of
        # weighted-average false confidence, with a guard when p_up+p_down ~ 0.
        p_up = 0.0
        p_down = 0.0
        for k, v in probs.items():
            if v is not None and k in w:
                wk = w[k] / active_w
                if v > 0.5:
                    p_up += wk * (v - 0.5)
                elif v < 0.5:
                    p_down += wk * (0.5 - v)

        total_activity = p_up + p_down
        if total_activity < 1e-6:
            raw_prob = weighted_avg
        else:
            cancellation = (p_up - p_down) / total_activity
            raw_prob = 0.5 + (weighted_avg - 0.5) * abs(cancellation)
    elif combine_mode == "logodds_debias":
        # Log-odds combine with per-signal structural-offset removal
        # (2026-12-13 A/B candidate; live callers do not pass biases yet).
        # Biases are expanding trailing logit means — see
        # expanding_logit_biases(). Missing bias = 0 (no centering).
        acc = 0.0
        for k, v in probs.items():
            if v is not None and k in w:
                acc += w[k] * (_logit(v) - (combine_biases or {}).get(k, 0.0))
        raw_prob = 1.0 / (1.0 + math.exp(-acc / active_w))
    else:
        raw_prob = weighted_avg

    # EWM smoothing of the blend score before threshold comparison
    if smoothing_enabled:
        alpha = 2.0 / (float(smoothing_span) + 1.0)
        if prev_prob is not None and not math.isnan(prev_prob):
            final = alpha * raw_prob + (1.0 - alpha) * float(prev_prob)
        else:
            final = raw_prob
    else:
        final = raw_prob

    # Agreement: count signals pushing same direction
    votes_up = 0
    votes_down = 0
    total = 0
    for k, v in probs.items():
        if v is None:
            continue
        total += 1
        if v > 0.52:
            votes_up += 1
        elif v < 0.48:
            votes_down += 1
    signals_for = max(votes_up, votes_down)
    if total == 0:
        agreement = "no_signal"
    elif signals_for == total:
        agreement = "strong"
    elif signals_for >= total * 0.75:
        agreement = "majority"
    elif signals_for >= total * 0.5:
        agreement = "weak"
    else:
        agreement = "split"

    # Direction
    if final > call_threshold:
        direction = "CALL"
    elif final < put_threshold:
        direction = "PUT"
    else:
        direction = "HOLD"

    # ── 3-veto rule ─────────────────────────────────────────────────────
    if direction in ("CALL", "PUT"):
        model_extreme = abs(model_prob - 0.5) > model_veto_threshold
        if model_extreme:
            opposing = 0
            agreeing = 0
            opposite_of = (
                "bearish" if direction == "CALL" else "bullish"
            )
            for name, p in [
                ("ta", probs.get("ta")),
                ("macro", probs.get("macro")),
                ("fundamental", probs.get("fundamental")),
                ("news", probs.get("news")),
                ("intermarket", probs.get("intermarket")),
                ("flow", probs.get("flow")),
                ("volatility", probs.get("volatility")),
                ("intraday", probs.get("intraday")),
                ("futures", probs.get("futures")),
            ]:
                if p is None:
                    continue
                if direction == "CALL":
                    # Model says up; factor disagrees if p < 0.5 - veto_disagreement
                    if p < 0.5 - veto_disagreement:
                        opposing += 1
                    elif p > 0.5 + veto_disagreement:
                        agreeing += 1
                else:  # direction == "PUT"
                    # Model says down; factor disagrees if p > 0.5 + veto_disagreement
                    if p > 0.5 + veto_disagreement:
                        opposing += 1
                    elif p < 0.5 - veto_disagreement:
                        agreeing += 1
            if opposing >= 3 and agreeing == 0:
                veto_reason = (
                    f"3-veto: model={model_prob:.2f} extreme but {opposing} of non-model "
                    f"factors {opposite_of} (no agreement)"
                )
                log.warning("decision_vetoed", reason=veto_reason,
                            direction=direction, opposing=opposing, agreeing=agreeing)
                direction = "HOLD"
                block_reason = veto_reason

    # If trade is blocked by events, force HOLD regardless
    if trade_blocked:
        direction = "HOLD"
        block_reason = block_reason or "Economic event blackout"

    # Confidence
    base_conf = abs(final - 0.5) * 2
    agreement_bonus = signals_for / total if total > 0 else 0.5
    confidence = base_conf * (0.5 + 0.5 * agreement_bonus)

    # Rationale
    bits = []
    for k in ["model", "ta", "macro", "fundamental", "volatility", "flow", "news", "intermarket", "intraday", "futures"]:
        v = probs.get(k)
        if v is not None:
            bits.append(f"{k}={v:.2f}")
        else:
            bits.append(f"{k}=n/a")
    if combine_mode != "weighted":
        bits.append(f"mode={combine_mode}")
    if smoothing_enabled:
        bits.append(f"ewm={final:.3f}(raw={raw_prob:.3f},span={smoothing_span})")
    else:
        bits.append(f"final={final:.3f}")
    bits.append(f"→{direction} ({agreement})")
    if trade_blocked:
        bits.append(f"BLOCKED: {block_reason}")
    elif "3-veto" in block_reason:
        bits.append(f"VETO: {block_reason}")
    rationale = " | ".join(bits)

    log.info(
        "decision_made",
        model=round(probs.get("model", 0), 3),
        ta=round(probs.get("ta", 0), 3) if probs.get("ta") else None,
        macro=round(probs.get("macro", 0), 3) if probs.get("macro") else None,
        fundamental=round(probs.get("fundamental", 0), 3) if probs.get("fundamental") else None,
        volatility=round(probs.get("volatility", 0), 3) if probs.get("volatility") else None,
        flow=round(probs.get("flow", 0), 3) if probs.get("flow") else None,
        news=round(probs.get("news", 0), 3) if probs.get("news") else None,
        intermarket=round(probs.get("intermarket", 0), 3) if probs.get("intermarket") else None,
        intraday=round(probs.get("intraday", 0), 3) if probs.get("intraday") else None,
        futures=round(probs.get("futures", 0), 3) if probs.get("futures") else None,
        raw=round(raw_prob, 3),
        final=round(final, 3),
        combine_mode=combine_mode,
        smoothing_enabled=smoothing_enabled,
        direction=direction,
        agreement=agreement,
        trade_blocked=trade_blocked,
    )
    def _or(v):
        return 0.5 if v is None else v
    return Decision(
        model_prob=_or(probs["model"]),
        ta_prob=_or(probs.get("ta")),
        vol_prob=_or(probs.get("volatility")),
        flow_prob=_or(probs.get("flow")),
        news_prob=_or(probs.get("news")),
        intermarket_prob=_or(probs.get("intermarket")),
        econ_event_prob=0.50,
        macro_prob=_or(probs.get("macro")),
        fundamental_prob=_or(probs.get("fundamental")),
        intraday_prob=_or(probs.get("intraday")),
        futures_prob=_or(probs.get("futures")),
        raw_prob=raw_prob,
        final_prob=final,
        combine_mode=combine_mode,
        smoothing_enabled=smoothing_enabled,
        smoothing_span=smoothing_span,
        direction=direction,
        confidence=min(max(confidence, 0.0), 1.0),
        agreement=agreement,
        trade_blocked=trade_blocked,
        block_reason=block_reason,
        size_multiplier=size_multiplier,
        weights=w,
        rationale=rationale,
    )
