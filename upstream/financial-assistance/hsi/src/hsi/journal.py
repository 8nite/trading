"""Shared journal helpers — variant tagging + skip records.

The attribution spine (Phase 1). Every trade/monitor/skip/close row carries a
`variant` tag (the active strategy config version) so deep-analysis can later
attribute P&L to the exact lever mix that produced it. Skip rows capture the
opportunities the system considered but declined, making opportunity cost
measurable per gate.
"""
from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)


def get_variant(cfg: dict | None) -> str:
    """Active strategy variant string.

    Variant attribution rule (v07y):
      - 'v07y' iff any v07y combine flag is active (combine.mode == 'relative'
        OR combine.smoothing.enabled == True).
      - Otherwise, defaults to cfg['strategy']['variant'] (e.g. 'v07x').
    """
    s = (cfg or {}).get("strategy") or {}
    combine = s.get("combine") or {}
    mode = combine.get("mode", "weighted")
    smoothing = combine.get("smoothing") or {}
    smoothing_enabled = bool(smoothing.get("enabled", False))

    if mode == "relative" or smoothing_enabled:
        return "v07y"

    return str(s.get("variant", "v07x"))


def get_combine_mode(cfg: dict | None) -> str:
    """Active combine mode string ('weighted' | 'relative')."""
    s = (cfg or {}).get("strategy") or {}
    combine = s.get("combine") or {}
    return str(combine.get("mode", "weighted"))


def get_combine_smoothing(cfg: dict | None) -> tuple[bool, int]:
    """Active smoothing config (enabled: bool, span: int)."""
    s = (cfg or {}).get("strategy") or {}
    combine = s.get("combine") or {}
    smoothing = combine.get("smoothing") or {}
    return bool(smoothing.get("enabled", False)), int(smoothing.get("span", 3))


def get_last_decision_prob(
    journal_dir: Path,
    strategy_id: str = "s1_control",
    today: date | None = None,
) -> float | None:
    """Find the most recent final_prob from kind='decision' journal rows."""
    if journal_dir is None or not journal_dir.exists():
        return None
    paths = sorted(journal_dir.glob("trades-*.jsonl"), reverse=True)
    for p in paths:
        try:
            lines = p.read_text().splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("kind") == "decision" and r.get("strategy_id", "s1_control") == strategy_id:
                fp = r.get("final_prob")
                if fp is not None:
                    try:
                        return float(fp)
                    except (ValueError, TypeError):
                        pass
    return None


def get_strategy_id(cfg: dict | None, default: str = "s1_control") -> str:
    """Active sleeve id (cfg['strategy']['strategy_id']), default 's1_control'.

    Sleeves (2026-08-17 multi-strategy paper lab, see [[hsi-multi-strategy-plan-
    2026-08-17]]): each parallel strategy writes its own strategy_id on every
    journal row so per-sleeve P&L attribution is possible.
    """
    return str(((cfg or {}).get("strategy") or {}).get("strategy_id", default))


def hkt_today() -> date:
    """Trading date in Asia/Hong_Kong.

    Journal files are bucketed by HKT date. The host runs in EDT, so
    date.today() at 09:00 HKT (21:00 EDT the day before) writes morning runs
    into the previous date's file. Derive the date from HKT instead.
    """
    return pd.Timestamp.now(tz="Asia/Hong_Kong").date()


# Canonical reason codes for skip rows. Keep stable strings — analyze_attribution
# groups P&L / opportunity-cost by these.
# New codes: CATEGORY_BAR — edge >= floor but blocked by category rule;
# OUTSIDE_VIEW_VETO — deliberate extreme-disagreement decline;
# WIDE_SPREAD_VETO — spread/depth veto.
SKIP_NO_EDGE = "NO_EDGE"                  # final prob inside the no-trade band
SKIP_NO_LIQUID = "NO_LIQUID_OPTION"       # signal fired but no liquid option in chain
SKIP_CONVICTION = "CONVICTION_LOW"        # edge present but below conviction gate
SKIP_TIME_WINDOW = "TIME_WINDOW"          # outside permitted HKT trading windows
SKIP_EVENT_BLOCK = "EVENT_BLOCK"          # economic calendar blackout
SKIP_MIROFISH_BLOCK = "MIROFISH_BLOCK"    # valid rehearsal shrinks entry below one contract
SKIP_EXPIRY_SAFETY = "EXPIRY_SAFETY"      # too close to expiry / friday cutoff
SKIP_EXPIRY_CONC = "EXPIRY_CONC"          # same-direction position already in expiry
SKIP_MAX_POS = "MAX_POS"                  # max open positions reached
SKIP_DAILY_LOSS = "DAILY_LOSS"            # daily loss limit hit
SKIP_IDEMPOTENCY = "IDEMPOTENCY"          # same code already submitted today
SKIP_COOLDOWN = "COOLDOWN"                # consecutive same-direction losses (Phase 2 breaker)
SKIP_REENTRY_COOLDOWN = "REENTRY_COOLDOWN" # architecture A3 per-direction re-entry cooldown
SKIP_CATEGORY_BAR = "CATEGORY_BAR"         # edge >= floor but blocked by category rule
SKIP_OUTSIDE_VETO = "OUTSIDE_VIEW_VETO"    # deliberate extreme-disagreement decline
SKIP_WIDE_SPREAD_VETO = "WIDE_SPREAD_VETO" # spread/depth veto
SKIP_OTHER = "OTHER"

SKIP_TAXONOMY = frozenset({
    SKIP_NO_EDGE, SKIP_NO_LIQUID, SKIP_CONVICTION, SKIP_TIME_WINDOW,
    SKIP_EVENT_BLOCK, SKIP_EXPIRY_SAFETY, SKIP_EXPIRY_CONC, SKIP_MAX_POS,
    SKIP_DAILY_LOSS, SKIP_IDEMPOTENCY, SKIP_COOLDOWN, SKIP_REENTRY_COOLDOWN,
    SKIP_CATEGORY_BAR, SKIP_OUTSIDE_VETO, SKIP_WIDE_SPREAD_VETO, SKIP_MIROFISH_BLOCK, SKIP_OTHER,
})

# Canonical reason codes for position monitor rows.
REASON_HOLD = "HOLD"
REASON_STOP_LOSS = "STOP_LOSS"
REASON_TAKE_PROFIT = "TAKE_PROFIT"
REASON_TRAILING_STOP = "TRAILING_STOP"
REASON_GIVEBACK_CLOSE = "GIVEBACK_CLOSE"
REASON_DTE_URGENCY = "DTE_URGENCY"
REASON_TIME_EXIT = "TIME_EXIT"
REASON_MIN_HOLD_BLOCK = "MIN_HOLD_BLOCK"
REASON_NOISE_BAND_BLOCK = "NOISE_BAND_BLOCK"
REASON_BYPASS_LOSS = "BYPASS_LOSS"
REASON_BYPASS_GAIN = "BYPASS_GAIN"
REASON_NO_QUOTE = "NO_QUOTE"
REASON_SESSION_CLOSED = "SESSION_CLOSED"
REASON_SPREAD_WIDE = "SPREAD_WIDE"


def journal_skip(
    journal_dir: Path,
    *,
    variant: str,
    strategy_id: str = "s1_control",
    reason_code: str,
    direction: str | None = None,
    code: str | None = None,
    qty: int | None = None,
    confidence: float | None = None,
    final_prob: float | None = None,
    combine_mode: str = "weighted",
    smoothing_enabled: bool = False,
    smoothing_span: int = 3,
    detail: str | None = None,
    mirofish: dict | None = None,
    today: date | None = None,
) -> None:
    """Append a kind='skip' row to trades-{today}.jsonl.

    Skip rows are intentionally lightweight and carry NO order_id, so the P&L
    matchers in pnl.py (which key on order_id) ignore them automatically. They
    exist purely for attribution: counting how often each gate declines a
    trade and (via final_prob/confidence) the quality of what was declined.

    reason_code must be in SKIP_TAXONOMY; unknown codes map to OTHER with a
    logged warning (never crash). No schema break: reason_code stays a string.
    """
    if reason_code not in SKIP_TAXONOMY:
        logger.warning("unknown skip reason_code=%r mapped to OTHER", reason_code)
        reason_code = SKIP_OTHER
    journal_dir.mkdir(parents=True, exist_ok=True)
    today = today or hkt_today()
    log_path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    row = {
        "date": today.isoformat(),
        "ts": pd.Timestamp.now(tz="UTC").isoformat(),
        "kind": "skip",
        "variant": variant,
        "strategy_id": strategy_id,
        "combine_mode": combine_mode,
        "smoothing_enabled": smoothing_enabled,
        "smoothing_span": smoothing_span,
        "reason_code": reason_code,
        "direction": direction,
        "code": code,
        "qty": qty,
        "confidence": round(confidence, 4) if confidence is not None else None,
        "final_prob": round(final_prob, 4) if final_prob is not None else None,
        "detail": detail,
        "mirofish": mirofish,
    }
    with log_path.open("a") as f:
        f.write(json.dumps(row) + "\n")


def journal_decision(
    journal_dir: Path,
    *,
    variant: str,
    strategy_id: str = "s1_control",
    decision,
    combine_mode: str | None = None,
    smoothing_enabled: bool | None = None,
    smoothing_span: int | None = None,
    iv_percentile: float | None = None,
    today: date | None = None,
) -> None:
    """Append a kind='decision' row to trades-{today}.jsonl — one per signal run.

    Captures the full 9-signal blend (per-signal probabilities + weights) plus
    gates so the dashboard can explain *why* a run resolved to HOLD/CALL/PUT and
    what was pinning the final probability to neutral. Intentionally carries no
    order_id, so P&L matchers (which key on order_id) ignore it. Unlike skip
    rows (which record only the gate that declined a trade), this row records
    the decision engine's internal state for EVERY run, including pure HOLDs.

    `decision` is the Decision dataclass from hsi.decision.
    """
    journal_dir.mkdir(parents=True, exist_ok=True)
    today = today or hkt_today()
    log_path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    signals = {
        "model": round(decision.model_prob, 4),
        "ta": round(decision.ta_prob, 4),
        "macro": round(decision.macro_prob, 4),
        "fundamental": round(decision.fundamental_prob, 4),
        "volatility": round(decision.vol_prob, 4),
        "flow": round(decision.flow_prob, 4),
        "news": round(decision.news_prob, 4),
        "intermarket": round(decision.intermarket_prob, 4),
        "intraday": round(decision.intraday_prob, 4),
        "futures": round(getattr(decision, "futures_prob", 0.5), 4),
        "econ_events": round(decision.econ_event_prob, 4),
    }
    c_mode = combine_mode if combine_mode is not None else getattr(decision, "combine_mode", "weighted")
    s_enabled = smoothing_enabled if smoothing_enabled is not None else getattr(decision, "smoothing_enabled", False)
    s_span = smoothing_span if smoothing_span is not None else getattr(decision, "smoothing_span", 3)
    raw_p = getattr(decision, "raw_prob", decision.final_prob)

    row = {
        "date": today.isoformat(),
        "ts": pd.Timestamp.now(tz="UTC").isoformat(),
        "kind": "decision",
        "variant": variant,
        "strategy_id": strategy_id,
        "combine_mode": c_mode,
        "smoothing_enabled": s_enabled,
        "smoothing_span": s_span,
        "raw_prob": round(raw_p, 4),
        "final_prob": round(decision.final_prob, 4),
        "direction": decision.direction,
        "confidence": round(decision.confidence, 4),
        "agreement": decision.agreement,
        "trade_blocked": decision.trade_blocked,
        "block_reason": decision.block_reason,
        "size_multiplier": round(decision.size_multiplier, 4),
        "mirofish": getattr(decision, "mirofish", None) or None,
        "signals": signals,
        "weights": {k: round(v, 4) for k, v in (decision.weights or {}).items()},
        "iv_percentile": round(iv_percentile, 4) if iv_percentile is not None else None,
    }
    with log_path.open("a") as f:
        f.write(json.dumps(row) + "\n")
