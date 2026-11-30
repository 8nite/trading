"""Second-stage risk debate + hard-constraint enforcer — architecture C4.

After the persona debate (architecture C3 / debate.py) produces a candidate
trade, this module runs a 3-way aggressive/conservative/neutral debate
(1 round, count-terminated, no LLM judge) that attacks the *concrete*
proposal. The output is a typed TraderProposal (action/entry/stop/sizing)
with nullish coercion on edge inputs.

A deterministic post-pass then enforces hard constraints the LLM cannot
exceed (per-name cap, max positions, min size, daily loss limit), with
auto-reduce where feasible (not hard reject). Closes-before-opens ordering
is applied to the final trade plan.

Evidence gating runs *before* any LLM call: if the deterministic snapshot
inputs mismatch the fetched data, the decision job aborts to the documented
fallback WITH ZERO LLM SPEND.

Feature flag: FM_RISK_DEBATE (default OFF = zero behavior change).
Rollback: FM_RISK_DEBATE=off (or unset).

Clean-room from research/03 TradingAgents T1-T8 + quant-mind Q1 patterns.
No code copied from any external repo.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from ai.llm_io import is_nullish, nullish_coerce, run_structured

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Feature flag
# ---------------------------------------------------------------------------

FM_RISK_DEBATE = os.getenv("FM_RISK_DEBATE", "").lower() in ("1", "true", "yes", "on")

# ---------------------------------------------------------------------------
# Risk configuration (read from .env with documented defaults)
# ---------------------------------------------------------------------------


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def get_risk_config() -> dict:
    """Read risk caps from environment. Called at run time so env changes
    take effect without restart."""
    return {
        "max_position_pct": _env_float("MAX_POSITION_PCT", 8.0) / 100.0,  # 8% → 0.08
        "risk_per_trade": _env_float("RISK_PER_TRADE", 0.05),
        "daily_loss_limit": _env_float("DAILY_LOSS_LIMIT", 0.05),
        "max_portfolio_heat": _env_float("MAX_PORTFOLIO_HEAT", 0.18),
        "max_positions": int(os.getenv("MAX_OPEN_POSITIONS", "10")),
        "min_size_pct": _env_float("MIN_POSITION_PCT", 1.0) / 100.0,  # 1% → 0.01
    }


# ---------------------------------------------------------------------------
# Typed proposal objects
# ---------------------------------------------------------------------------

VALID_ACTIONS = frozenset({"BUY", "SELL", "CLOSE", "HOLD"})


@dataclass
class TraderProposal:
    """Typed output from a single risk-debate persona.

    The LLM proposes; the deterministic post-pass disposes. Fields arriving
    as nullish (N/A, None, "-", missing) are coerced to typed defaults.
    """
    action: str = "HOLD"
    ticker: str = ""
    entry: Optional[float] = None
    stop: Optional[float] = None
    sizing: Optional[float] = None  # fraction of portfolio (e.g. 0.05 = 5%)
    confidence: float = 0.5
    reasoning: str = ""

    def is_valid(self) -> bool:
        """Check structural validity (post-coercion)."""
        if self.action not in VALID_ACTIONS:
            return False
        if self.action == "HOLD":
            return True  # HOLD needs no entry/stop/sizing
        if self.entry is not None and (isinstance(self.entry, (int, float)) is False or self.entry != self.entry):
            return False  # NaN check
        if self.sizing is not None and self.sizing < 0:
            return False
        return True


@dataclass
class RiskDebateResult:
    """Result of the 3-way risk debate + post-pass."""
    proposals: dict[str, TraderProposal] = field(default_factory=dict)
    final_proposal: Optional[TraderProposal] = None
    post_pass: Optional["PostPassResult"] = None
    round_count: int = 1  # always 1 (count-terminated, no re-loop)
    aborted: bool = False
    abort_reason: str = ""
    llm_calls_made: int = 0
    actions: list["TradeAction"] = field(default_factory=list)


@dataclass
class TradeAction:
    """A single action in the final ordered trade plan."""
    action: str  # BUY, SELL, CLOSE
    ticker: str
    quantity: float = 0.0
    price: Optional[float] = None
    reason: str = ""


@dataclass
class PostPassResult:
    """Output of the deterministic constraint enforcer."""
    actions: list[TradeAction] = field(default_factory=list)
    clamps: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    drops: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    daily_loss_block: bool = False


# ---------------------------------------------------------------------------
# Schema for the risk-debate LLM call
# ---------------------------------------------------------------------------

RISK_DEBATE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "aggressive": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["BUY", "SELL", "CLOSE", "HOLD"], "optional": True},
                "entry": {"type": "number", "optional": True},
                "stop": {"type": "number", "optional": True},
                "sizing": {"type": "number", "optional": True},
                "confidence": {"type": "number", "optional": True},
                "reasoning": {"type": "string", "optional": True},
            },
        },
        "conservative": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["BUY", "SELL", "CLOSE", "HOLD"], "optional": True},
                "entry": {"type": "number", "optional": True},
                "stop": {"type": "number", "optional": True},
                "sizing": {"type": "number", "optional": True},
                "confidence": {"type": "number", "optional": True},
                "reasoning": {"type": "string", "optional": True},
            },
        },
        "neutral": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["BUY", "SELL", "CLOSE", "HOLD"], "optional": True},
                "entry": {"type": "number", "optional": True},
                "stop": {"type": "number", "optional": True},
                "sizing": {"type": "number", "optional": True},
                "confidence": {"type": "number", "optional": True},
                "reasoning": {"type": "string", "optional": True},
            },
        },
    },
    "required": ["aggressive", "conservative", "neutral"],
}

# Abort / skip codes
SNAPSHOT_MISMATCH = "SNAPSHOT_MISMATCH"
LLM_UNAVAILABLE = "LLM_UNAVAILABLE"


# ---------------------------------------------------------------------------
# Nullish coercion for TraderProposal
# ---------------------------------------------------------------------------

def coerce_proposal(raw: dict, ticker: str = "") -> TraderProposal:
    """Coerce a raw LLM-produced dict into a typed TraderProposal.

    Nullish values (N/A, None, "-", missing) become typed defaults:
    - action → "HOLD" (safest default)
    - entry/stop/sizing → None (optional; post-pass treats None as "not specified")
    - confidence → 0.5
    - reasoning → ""
    """
    if not isinstance(raw, dict):
        return TraderProposal(action="HOLD", ticker=ticker)

    action = str(nullish_coerce(raw.get("action"), "HOLD")).upper().strip()
    if action not in VALID_ACTIONS:
        action = "HOLD"

    def _coerce_float(val, default=None):
        if is_nullish(val):
            return default
        try:
            f = float(val)
            if f != f:  # NaN
                return default
            return f
        except (TypeError, ValueError):
            return default

    # confidence: explicit `is None` check — `or 0.5` would coerce a valid
    # confidence of 0.0 to 0.5 (0.0 is falsy under `or` semantics).
    _confidence = _coerce_float(raw.get("confidence"))
    if _confidence is None:
        _confidence = 0.5

    return TraderProposal(
        action=action,
        ticker=ticker,
        entry=_coerce_float(raw.get("entry")),
        stop=_coerce_float(raw.get("stop")),
        sizing=_coerce_float(raw.get("sizing")),
        confidence=_confidence,
        reasoning=str(nullish_coerce(raw.get("reasoning"), "") or ""),
    )


# ---------------------------------------------------------------------------
# Evidence gating (design principle 5)
# ---------------------------------------------------------------------------

def verify_snapshot(snapshot: dict, fetched_data: dict, tolerance: float = 1e-6) -> tuple[bool, str]:
    """Verify that deterministic snapshot inputs match the fetched data.

    Before any LLM call in the risk debate, this function checks that the
    snapshot (pre-fetched deterministic inputs) matches the actual fetched
    data. On mismatch, the caller MUST abort with zero LLM spend.

    Args:
        snapshot: Pre-fetched deterministic inputs (prices, scores, etc.)
        fetched_data: Freshly fetched data to compare against.
        tolerance: Float comparison tolerance.

    Returns:
        (matches, reason) — if matches is False, reason explains the mismatch.
    """
    if snapshot is None and fetched_data is None:
        return True, ""

    # Check that snapshot keys exist in fetched_data
    for key, snap_val in (snapshot or {}).items():
        fetched_val = (fetched_data or {}).get(key)
        if fetched_val is None and snap_val is not None:
            return False, f"snapshot key '{key}' present but missing in fetched_data"
        if snap_val is None and fetched_val is not None:
            return False, f"snapshot key '{key}' is None but fetched_data has a value"
        if snap_val is None and fetched_val is None:
            continue
        # Numeric comparison
        if isinstance(snap_val, (int, float)) and isinstance(fetched_val, (int, float)):
            if abs(snap_val - fetched_val) > tolerance:
                return False, (
                    f"snapshot key '{key}': {snap_val} != fetched {fetched_val} "
                    f"(delta {abs(snap_val - fetched_val):.6f} > tolerance {tolerance})"
                )
        elif isinstance(snap_val, str) and isinstance(fetched_val, str):
            if snap_val != fetched_val:
                return False, f"snapshot key '{key}': '{snap_val}' != fetched '{fetched_val}'"
        elif snap_val != fetched_val:
            return False, f"snapshot key '{key}': {snap_val} != fetched {fetched_val}"

    return True, ""


# ---------------------------------------------------------------------------
# 3-way risk debate (1 round, count-terminated, no LLM judge)
# ---------------------------------------------------------------------------

PERSONAS = ["aggressive", "conservative", "neutral"]


def _build_risk_debate_prompt(candidate: dict, portfolio_state: dict, risk_config: dict) -> str:
    """Build the LLM prompt for the 3-way risk debate."""
    ticker = candidate.get("ticker", "")
    action = candidate.get("action", "BUY")
    entry = candidate.get("entry_price", candidate.get("entry", "N/A"))
    score = candidate.get("final_score", candidate.get("score", 0))
    atr = candidate.get("atr", 0)

    open_positions = portfolio_state.get("open_positions", [])
    n_open = len(open_positions)
    daily_pnl_pct = portfolio_state.get("daily_pnl_pct", 0.0)

    return f"""You are a risk committee evaluating a CONCRETE trade proposal.
Three personas debate the proposal in ONE round. No judge, no re-loop.

=== CANDIDATE TRADE ===
Ticker: {ticker}
Proposed Action: {action}
Entry Price: {entry}
Signal Score: {score:.2f}
ATR: {atr}

=== PORTFOLIO STATE ===
Open Positions: {n_open}
Max Positions Allowed: {risk_config['max_positions']}
Daily P&L: {daily_pnl_pct:+.2%}
Daily Loss Limit: {risk_config['daily_loss_limit']:.2%}
Per-Name Cap: {risk_config['max_position_pct']:.2%}
Min Size: {risk_config['min_size_pct']:.2%}

=== THREE PERSONAS ===

1. AGGRESSIVE: Maximize upside. Argue for full size, tighter stops, earlier entry. Challenge the conservative view.
2. CONSERVATIVE: Minimize risk. Argue for smaller size, wider stops, or HOLD. Challenge the aggressive view.
3. NEUTRAL: Balanced assessment. Weigh both sides, propose a measured position.

Each persona responds with: action, entry, stop, sizing (fraction of portfolio), confidence (0-1), reasoning (one sentence).

=== OUTPUT FORMAT (exact JSON, no other text) ===
{{
  "aggressive": {{"action": "BUY|SELL|CLOSE|HOLD", "entry": 150.0, "stop": 145.0, "sizing": 0.05, "confidence": 0.7, "reasoning": "one sentence"}},
  "conservative": {{"action": "BUY|SELL|CLOSE|HOLD", "entry": 148.0, "stop": 140.0, "sizing": 0.02, "confidence": 0.4, "reasoning": "one sentence"}},
  "neutral": {{"action": "BUY|SELL|CLOSE|HOLD", "entry": 149.0, "stop": 142.0, "sizing": 0.03, "confidence": 0.5, "reasoning": "one sentence"}}
}}"""


def _synthesize_final(proposals: dict[str, TraderProposal]) -> TraderProposal:
    """Synthesize the three persona proposals into a final proposal.

    No LLM judge — deterministic synthesis:
    - If all three agree on action → use that action.
    - If two agree → use the majority action.
    - If all three differ → use the neutral proposal (safest middle).
    - Sizing: median of the three (robust to outliers).
    - Entry/stop: from the neutral proposal (middle ground).
    - Confidence: mean of the three.
    """
    actions = [p.action for p in proposals.values()]

    # Majority vote
    from collections import Counter
    action_counts = Counter(actions)
    most_common = action_counts.most_common(1)[0]

    if most_common[1] >= 2:
        final_action = most_common[0]
    else:
        # All differ → use neutral
        final_action = proposals["neutral"].action

    # Median sizing
    sizings = [p.sizing for p in proposals.values() if p.sizing is not None]
    if sizings:
        sizings_sorted = sorted(sizings)
        mid = len(sizings_sorted) // 2
        final_sizing = sizings_sorted[mid]
    else:
        final_sizing = None

    # Entry/stop from neutral
    neutral = proposals["neutral"]

    # Mean confidence
    confs = [p.confidence for p in proposals.values()]
    final_conf = sum(confs) / len(confs) if confs else 0.5

    return TraderProposal(
        action=final_action,
        ticker=neutral.ticker,
        entry=neutral.entry,
        stop=neutral.stop,
        sizing=final_sizing,
        confidence=round(final_conf, 3),
        reasoning="Synthesized from 3-way risk debate (majority action, median sizing, neutral entry/stop)",
    )


def run_risk_debate(
    candidate: dict,
    snapshot: dict,
    fetched_data: dict,
    portfolio_state: Optional[dict] = None,
    risk_config: Optional[dict] = None,
    use_llm: bool = True,
    _llm_caller=None,
) -> RiskDebateResult:
    """Run the 3-way risk debate with evidence gating.

    Args:
        candidate: The candidate trade from the persona debate (ticker, action, entry_price, etc.)
        snapshot: Pre-fetched deterministic inputs for evidence gating.
        fetched_data: Freshly fetched data to verify snapshot against.
        portfolio_state: Current portfolio state (open_positions, daily_pnl_pct, etc.)
        risk_config: Risk configuration dict (from get_risk_config() if None).
        use_llm: If True, call the LLM via the structured-output ladder.
        _llm_caller: Optional mock caller for testing.

    Returns:
        RiskDebateResult with proposals, final proposal, and post-pass result.

    Evidence gating: if snapshot mismatches fetched_data, aborts with zero
    LLM spend (aborted=True, llm_calls_made=0).
    """
    rc = risk_config or get_risk_config()
    ps = portfolio_state or {"open_positions": [], "daily_pnl_pct": 0.0}
    ticker = candidate.get("ticker", "")

    # ── Evidence gating: verify snapshot BEFORE any LLM call ──
    matches, mismatch_reason = verify_snapshot(snapshot, fetched_data)
    if not matches:
        log.warning(f"[risk-debate] {ticker}: evidence gating FAILED — {mismatch_reason}. Aborting with zero LLM spend.")
        return RiskDebateResult(
            aborted=True,
            abort_reason=f"{SNAPSHOT_MISMATCH}: {mismatch_reason}",
            llm_calls_made=0,
        )

    result = RiskDebateResult(round_count=1)

    if use_llm:
        prompt = _build_risk_debate_prompt(candidate, ps, rc)
        sys_prompt = (
            "You are a risk committee. Respond with ONLY valid JSON — "
            "no explanation, no markdown, just the JSON object exactly as specified."
        )
        try:
            data = run_structured(
                prompt=prompt,
                schema=RISK_DEBATE_SCHEMA,
                system_prompt=sys_prompt,
                agent="risk_debate",
                timeout=60,
                _llm_caller=_llm_caller,
            )
            result.llm_calls_made = 1
        except Exception as e:
            log.warning(f"[risk-debate] {ticker}: LLM ladder call failed: {e}")
            data = None

        if data:
            for persona in PERSONAS:
                raw = data.get(persona, {})
                result.proposals[persona] = coerce_proposal(raw, ticker=ticker)
        else:
            # LLM unavailable → deterministic fallback proposals
            log.info(f"[risk-debate] {ticker}: LLM unavailable — using deterministic fallback proposals")
            result.proposals = _fallback_proposals(candidate, ticker, rc)
    else:
        # Rule-based path (no LLM)
        result.proposals = _fallback_proposals(candidate, ticker, rc)

    # Synthesize final proposal (deterministic, no LLM judge)
    if all(p in result.proposals for p in PERSONAS):
        result.final_proposal = _synthesize_final(result.proposals)
    else:
        # Incomplete proposals → HOLD
        result.final_proposal = TraderProposal(action="HOLD", ticker=ticker)

    # Run deterministic post-pass
    result.post_pass = enforce_constraints(result.final_proposal, ps, rc)
    result.actions = result.post_pass.actions

    return result


def _fallback_proposals(candidate: dict, ticker: str, rc: dict) -> dict[str, TraderProposal]:
    """Deterministic fallback proposals when LLM is unavailable.

    Aggressive: full cap sizing, tight stop (1 ATR)
    Conservative: half cap sizing, wide stop (3 ATR)
    Neutral: 60% cap sizing, medium stop (2 ATR)
    """
    action = candidate.get("action", "BUY").upper()
    if action not in VALID_ACTIONS:
        action = "HOLD"

    entry = candidate.get("entry_price", candidate.get("entry"))
    atr = candidate.get("atr", 0) or 0

    if entry is None or is_nullish(entry):
        entry = None
        stop_agg = stop_con = stop_neu = None
    else:
        entry = float(entry)
        stop_agg = entry - atr  # tight
        stop_con = entry - 3 * atr  # wide
        stop_neu = entry - 2 * atr  # medium

    cap = rc["max_position_pct"]

    return {
        "aggressive": TraderProposal(
            action=action, ticker=ticker, entry=entry, stop=stop_agg,
            sizing=cap, confidence=0.7,
            reasoning="Full size at cap, tight stop",
        ),
        "conservative": TraderProposal(
            action=action, ticker=ticker, entry=entry, stop=stop_con,
            sizing=cap * 0.5, confidence=0.4,
            reasoning="Half size, wide stop for safety",
        ),
        "neutral": TraderProposal(
            action=action, ticker=ticker, entry=entry, stop=stop_neu,
            sizing=cap * 0.6, confidence=0.5,
            reasoning="Moderate size, medium stop",
        ),
    }


# ---------------------------------------------------------------------------
# Deterministic post-pass — hard constraint enforcer
# ---------------------------------------------------------------------------

def enforce_constraints(
    proposal: TraderProposal,
    portfolio_state: dict,
    risk_config: dict,
) -> PostPassResult:
    """Enforce hard constraints on the final proposal.

    The LLM proposes; this code disposes. All constraints are enforced
    deterministically with auto-reduce where feasible (not hard reject).

    Constraints:
    1. Per-name cap: sizing clamped to max_position_pct
    2. Max positions: if at max open positions, new entry auto-reduced or dropped
    3. Min size: if below min_size_pct, auto-raised to min or rejected
    4. Daily loss limit: if realized daily P&L at/beyond daily_loss_limit, block new entries
    5. Closes-before-opens: all CLOSE actions ordered before BUY/SELL

    Args:
        proposal: The synthesized final TraderProposal.
        portfolio_state: {open_positions: [...], daily_pnl_pct: float}
        risk_config: Risk configuration dict.

    Returns:
        PostPassResult with ordered actions, clamps, blocks, and reasons.
    """
    result = PostPassResult()
    action = proposal.action
    ticker = proposal.ticker
    sizing = proposal.sizing
    entry = proposal.entry
    stop = proposal.stop

    open_positions = portfolio_state.get("open_positions", [])
    n_open = len(open_positions)
    daily_pnl_pct = portfolio_state.get("daily_pnl_pct", 0.0)
    daily_loss_limit = risk_config["daily_loss_limit"]
    max_positions = risk_config["max_positions"]
    max_cap = risk_config["max_position_pct"]
    min_size = risk_config["min_size_pct"]

    # ── HOLD: no action ──
    if action == "HOLD":
        result.reasons.append(f"{ticker}: HOLD — no action")
        return result

    # ── CLOSE: always allowed (even during daily loss limit) ──
    if action == "CLOSE":
        result.actions.append(TradeAction(
            action="CLOSE", ticker=ticker, price=entry, reason="Risk debate: close position",
        ))
        result.reasons.append(f"{ticker}: CLOSE — allowed (closes always pass)")
        return result

    # ── Daily loss limit: block new entries at/beyond limit ──
    if daily_pnl_pct <= -daily_loss_limit:
        result.daily_loss_block = True
        result.blocks.append(f"{ticker}: new entry blocked — daily P&L {daily_pnl_pct:+.2%} at/beyond daily loss limit {-daily_loss_limit:.2%}")
        result.reasons.append(f"{ticker}: BLOCKED by daily loss limit (closes still allowed)")
        return result

    # ── Max positions: auto-reduce or drop ──
    is_new_entry = action in ("BUY", "SELL")
    already_held = any(p.get("ticker") == ticker for p in open_positions if isinstance(p, dict))

    if is_new_entry and not already_held and n_open >= max_positions:
        # At max positions — drop the new entry with a reason
        result.drops.append(f"{ticker}: new entry dropped — at max positions ({n_open}/{max_positions})")
        result.reasons.append(f"{ticker}: DROPPED — portfolio at max positions ({n_open}/{max_positions})")
        return result

    # ── Default sizing to risk_per_trade BEFORE cap/min checks ──
    # The per-name cap and min-size checks must also apply to the defaulted
    # value; running them before the None→risk_per_trade default would let an
    # oversized risk_per_trade bypass the cap (the cap check was gated on
    # `sizing is not None` and skipped the defaulted value).
    if sizing is None:
        sizing = risk_config["risk_per_trade"]
        result.reasons.append(f"{ticker}: sizing defaulted to risk_per_trade {sizing:.4f}")

    # ── Per-name cap: clamp sizing to max_position_pct ──
    if sizing is not None:
        if sizing > max_cap:
            result.clamps.append(f"{ticker}: sizing clamped {sizing:.4f} → {max_cap:.4f} (per-name cap)")
            result.reasons.append(f"{ticker}: CLAMPED sizing {sizing:.4f} → {max_cap:.4f}")
            sizing = max_cap
        elif sizing != sizing:  # NaN
            result.clamps.append(f"{ticker}: sizing was NaN → clamped to 0")
            sizing = 0.0

    # ── Min size: auto-raise to min or reject ──
    if sizing is not None and 0 < sizing < min_size:
        # Auto-raise to min (feasible for small adjustments)
        result.clamps.append(f"{ticker}: sizing raised {sizing:.4f} → {min_size:.4f} (min size)")
        result.reasons.append(f"{ticker}: RAISED to min size {sizing:.4f} → {min_size:.4f}")
        sizing = min_size
    elif sizing is not None and sizing <= 0:
        # Zero or negative → reject
        result.drops.append(f"{ticker}: rejected — sizing {sizing} <= 0")
        result.reasons.append(f"{ticker}: REJECTED — non-positive sizing")
        return result

    # ── Build the action ──
    result.actions.append(TradeAction(
        action=action, ticker=ticker, quantity=sizing, price=entry, reason=f"Risk debate: {action} {ticker}",
    ))
    result.reasons.append(f"{ticker}: {action} sizing={sizing:.4f} entry={entry} stop={stop}")

    return result


def order_closes_before_opens(actions: list[TradeAction]) -> list[TradeAction]:
    """Reorder actions so all CLOSE operations come before BUY/SELL.

    This frees risk budget/capacity before new exposure is added.

    Args:
        actions: List of TradeActions in any order.

    Returns:
        Reordered list with closes first, then opens. Within each group,
        original relative order is preserved (stable sort).
    """
    closes = [a for a in actions if a.action == "CLOSE"]
    opens = [a for a in actions if a.action in ("BUY", "SELL")]
    others = [a for a in actions if a.action not in ("BUY", "SELL", "CLOSE")]
    return closes + opens + others


def enforce_constraints_ordered(
    proposal: TraderProposal,
    portfolio_state: dict,
    risk_config: dict,
) -> PostPassResult:
    """Enforce constraints AND apply closes-before-opens ordering.

    Convenience wrapper for single-proposal use (the typical path from
    the risk debate). For multi-proposal plans, call enforce_constraints
    per proposal then order_closes_before_opens on the combined actions.
    """
    result = enforce_constraints(proposal, portfolio_state, risk_config)
    result.actions = order_closes_before_opens(result.actions)
    return result


# ---------------------------------------------------------------------------
# Multi-proposal plan (for daily plans with multiple tickers)
# ---------------------------------------------------------------------------

def enforce_plan(
    proposals: list[TraderProposal],
    portfolio_state: dict,
    risk_config: Optional[dict] = None,
) -> PostPassResult:
    """Enforce constraints across a multi-ticker daily plan.

    Applies per-proposal constraints, then orders all closes before all opens.
    """
    rc = risk_config or get_risk_config()
    all_actions: list[TradeAction] = []
    all_clamps: list[str] = []
    all_blocks: list[str] = []
    all_drops: list[str] = []
    all_reasons: list[str] = []
    daily_loss_block = False

    for proposal in proposals:
        sub = enforce_constraints(proposal, portfolio_state, rc)
        all_actions.extend(sub.actions)
        all_clamps.extend(sub.clamps)
        all_blocks.extend(sub.blocks)
        all_drops.extend(sub.drops)
        all_reasons.extend(sub.reasons)
        if sub.daily_loss_block:
            daily_loss_block = True

    # Closes-before-opens ordering
    ordered = order_closes_before_opens(all_actions)

    return PostPassResult(
        actions=ordered,
        clamps=all_clamps,
        blocks=all_blocks,
        drops=all_drops,
        reasons=all_reasons,
        daily_loss_block=daily_loss_block,
    )
