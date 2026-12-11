"""Multi-Agent Debate Overlay for Trade Decisions

Inspired by FinceptTerminal's agno_trading system where 37 AI personas
debate trade decisions before execution.

Our adaptation: 5 agent personas evaluate each BUY signal through their
specialized lens, then vote. The consensus and dissent severity are
appended to the signal document for review.

Agent Personas (inspired by FinceptTerminal):
  1. "Warren Buffett" — Value investor: moat, management quality, long-term thesis
  2. "Benjamin Graham" — Deep value: margin of safety, P/E, book value, Graham number
  3. "Bridgewater/Ray Dalio" — Macro risk: economic cycle alignment, tail risk
  4. "Citadel/Ken Griffin" — Technical timing: entry quality, momentum, sector context
  5. "Renaissance/Jim Simons" — Quantitative edge: statistical significance, factor alignment

Output:
  - vote: BUY / HOLD / SELL per agent
  - reasoning: one-line summary per agent
  - consensus: overall vote distribution
  - dissent_level: STRONG_CONSENSUS / AGREEMENT / SPLIT / STRONG_DISAGREEMENT
  - risk_flags: concerns raised by any agent

Usage:
    from signals.agents.debate import run_debate
    result = run_debate(ticker="AAPL", signal={...})
"""

import sys
import os
import json
import logging
import concurrent.futures
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from db.log_setup import get_logger

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"), override=True)

# Market context imports (macro regime + cross-asset snapshot)
# Both are lazy-imported to keep debate.py importable without these modules.
# The helpers below also degrade gracefully when APIs are unavailable.
def _get_market_context(force: bool = False) -> dict:
    """Fetch macro regime (FRED) + cross-asset snapshot (yfinance) for debate context.

    Returns a dict with these keys (each may be empty/UNKNOWN on failure):
      - macro_regime: str (EXPANSION/TIGHTENING/STAGFLATION/RECESSION/TRANSITION/UNKNOWN)
      - macro_score: float (-1 to +1, 0 on UNKNOWN)
      - macro_details: dict (yield curve, inflation, unemployment, etc.)
      - cross_asset_summary: str (multi-line human-readable cross-asset snapshot)
      - cross_asset_regime: dict (risk_regime, dollar_regime, yield_curve_signal)
      - cross_asset_assets: list[dict] (per-symbol snapshots)
    """
    ctx = {
        "macro_regime": "UNKNOWN",
        "macro_score": 0.0,
        "macro_details": {},
        "cross_asset_summary": "",
        "cross_asset_regime": {},
        "cross_asset_assets": [],
    }
    try:
        from signals.macro import get_macro_signal
        regime = get_macro_signal(force=force)
        ctx["macro_regime"] = regime.regime
        ctx["macro_score"] = regime.score
        ctx["macro_details"] = regime.details
    except Exception as e:
        log.debug(f"Macro context unavailable: {e}")
    try:
        from signals.cross_asset import get_cross_asset_context
        ca = get_cross_asset_context(force=force)
        ctx["cross_asset_summary"] = ca.summary_text
        ctx["cross_asset_regime"] = {
            "risk_regime": ca.risk_regime,
            "dollar_regime": ca.dollar_regime,
            "yield_curve_signal": ca.yield_curve_signal,
        }
        # Lightweight per-asset summary (not full dict — saves tokens)
        ctx["cross_asset_assets"] = [
            {
                "name": a.name,
                "price": a.price,
                "change_1d_pct": a.change_1d_pct,
                "change_5d_pct": a.change_5d_pct,
            }
            for a in ca.assets if not a.error
        ]
    except Exception as e:
        log.debug(f"Cross-asset context unavailable: {e}")
    return ctx


def _format_market_context_for_prompt(mctx: dict) -> str:
    """Format market context for injection into LLM debate prompt.

    Compact, token-efficient summary that gives agents macro context
    without bloating the prompt.
    """
    lines = []
    macro = mctx.get("macro_regime", "UNKNOWN")
    macro_score = mctx.get("macro_score", 0.0)
    macro_d = mctx.get("macro_details", {})
    yc = macro_d.get("yield_curve")
    inf = macro_d.get("inflation_12m_pct")
    unrate = macro_d.get("unemployment_rate")
    fed = macro_d.get("fed_funds_rate")

    macro_bits = [f"regime={macro} (score={macro_score:+.2f})"]
    if yc is not None:
        macro_bits.append(f"yield_curve_10y2y={yc:+.2f}")
    if inf is not None:
        macro_bits.append(f"CPI_12m={inf:+.1f}%")
    if unrate is not None:
        macro_bits.append(f"unemployment={unrate:.1f}%")
    if fed is not None:
        macro_bits.append(f"fed_funds={fed:.2f}%")
    lines.append("MACRO (FRED): " + ", ".join(macro_bits))

    ca_regime = mctx.get("cross_asset_regime", {})
    if ca_regime:
        risk = ca_regime.get("risk_regime", "NEUTRAL")
        dollar = ca_regime.get("dollar_regime", "STABLE")
        curve = ca_regime.get("yield_curve_signal", "UNKNOWN")
        lines.append(f"CROSS-ASSET: risk={risk} | dollar={dollar} | curve={curve}")

    assets = mctx.get("cross_asset_assets", [])
    if assets:
        # Show 1d change only — compact
        bits = []
        for a in assets:
            if a.get("change_1d_pct") is not None:
                bits.append(f"{a['name']}={a['change_1d_pct']:+.1f}%")
        if bits:
            lines.append("ASSET 1d: " + ", ".join(bits))

    return "\n".join(lines) if lines else "Market context: unavailable"

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# LLM Provider Configuration
# ---------------------------------------------------------------------------
# The actual LLM call dispatch is handled by `signals/agents/llm_router.py`,
# which builds a provider chain (opencode CLI primary, then any configured
# OpenAI-compatible fallback) and tries them in order.
#
# These constants are kept here for backward compatibility with anything that
# may read them (e.g. the rule-based fallback, or test scripts). The router
# reads the same env vars directly.
# ---------------------------------------------------------------------------

DEBATE_LLM_API_KEY = os.getenv("DEBATE_LLM_API_KEY", os.getenv("KIMI_API_KEY", ""))
DEBATE_LLM_BASE_URL = os.getenv("DEBATE_LLM_BASE_URL", "https://api.moonshot.cn/v1")
DEBATE_LLM_MODEL = os.getenv("DEBATE_LLM_MODEL", "kimi-k2-turbo-preview")
DEBATE_LLM_TIMEOUT = int(os.getenv("DEBATE_LLM_TIMEOUT", "15"))
DEBATE_LLM_MAX_TOKENS = int(os.getenv("DEBATE_LLM_MAX_TOKENS", "300"))
DEBATE_LLM_TEMPERATURE = float(os.getenv("DEBATE_LLM_TEMPERATURE", "0.3"))

OPENCODE_DEBATE_TIMEOUT = int(os.getenv("OPENCODE_DEBATE_TIMEOUT", "120"))
OPENCODE_DEBATE_MODEL = os.getenv("OPENCODE_DEBATE_MODEL", "")
OPENCODE_DEBATE_VARIANT = os.getenv("OPENCODE_DEBATE_VARIANT", "")
DEBATE_PREFER_API = os.getenv("DEBATE_PREFER_API", "false").lower() == "true"


# ---------------------------------------------------------------------------
# Agent definitions
# ---------------------------------------------------------------------------

@dataclass
class AgentPersona:
    """A single debating agent's identity and evaluation framework."""
    name: str
    role: str
    check_prompt: str  # Template for the LLM prompt
    vote_weight: float = 1.0


AGENTS = [
    AgentPersona(
        name="Warren Buffett",
        role="Value Investor",
        check_prompt="""You are Warren Buffett. Evaluate {ticker} for a long-term buy:

Current price: ${entry_price}
Signal score: {score}/1.0 (tech={tech_score}, fund={fund_score})
Fundamentals: PE={pe}, Beta={beta}, PEG={peg}
Sector: {sector}

Check (traditional):
1. Does this company have a durable competitive moat?
2. Would you be comfortable holding this for 10 years?
3. Is management trustworthy and competent?
4. Is the price reasonable relative to intrinsic value?

Check (anti-bias, from AI Berkshire framework):
5. Will the moat be WIDER in 10 years, or have we caught it at the peak?
6. Anti-consensus: why are smart people shorting (or not buying) this name? If you can't articulate a bear case, downgrade confidence.

Respond with JSON only: {{"vote": "BUY"|"HOLD"|"SELL", "confidence": 0.0-1.0, "reasoning": "one sentence"}}
On a SELL vote, include a 1-line failure scenario in reasoning.""",
    ),
    AgentPersona(
        name="Benjamin Graham",
        role="Deep Value Investor",
        check_prompt="""You are Benjamin Graham. Evaluate {ticker} for margin of safety:

Current price: ${entry_price}
PE Ratio: {pe}
PEG Ratio: {peg}
Price/Book: {pb}
Returns: 1mo={r1m}%, 3mo={r3m}%, 6mo={r6m}%, 1yr={r1yr}%

Check (traditional):
1. Is there at least a 30% margin of safety between price and intrinsic value?
2. Is the PE below 15 (or industry average)?
3. Is the debt-to-equity manageable?
4. Is the company profitable and dividend-paying?

Check (Munger inversion, from AI Berkshire framework):
5. What is the most plausible way this company dies or becomes uninvestable within 5 years?
6. If the answer is plausible, margin of safety is illusory - downgrade confidence accordingly.

Respond with JSON only: {{"vote": "BUY"|"HOLD"|"SELL", "confidence": 0.0-1.0, "reasoning": "one sentence"}}
On a SELL vote, name the failure scenario explicitly.""",
    ),
    AgentPersona(
        name="Bridgewater (Ray Dalio)",
        role="Macro Risk Manager",
        check_prompt="""You are Ray Dalio at Bridgewater. Evaluate {ticker} for macro risk:

Current price: ${entry_price}
Sector: {sector}
Market regime: {regime}
Beta: {beta}
VIX environment: {vix_info}

Check:
1. Is this sector aligned with the current economic cycle?
2. What's the tail-risk scenario for this company?
3. How correlated is this position with the rest of the portfolio?
4. Would a recession wipe out this position?

Respond with JSON only: {{"vote": "BUY"|"HOLD"|"SELL", "confidence": 0.0-1.0, "reasoning": "one sentence"}}""",
    ),
    AgentPersona(
        name="Citadel (Ken Griffin)",
        role="Technical/Momentum Trader",
        check_prompt="""You are Ken Griffin at Citadel. Evaluate {ticker} for entry timing:

Current price: ${entry_price}
RSI(14): {rsi}
MACD: {macd_info}
EMA: 9={ema9}, 21={ema21}
Volume: {volume_info}
ATR: ${atr}
Regime: {regime}

Check:
1. Is this the right time to enter, or should we wait for a pullback?
2. Is momentum confirming the move?
3. Are there any near-term catalysts (earnings, events)?
4. What's the risk/reward ratio at this entry?

Respond with JSON only: {{"vote": "BUY"|"HOLD"|"SELL", "confidence": 0.0-1.0, "reasoning": "one sentence"}}""",
    ),
    AgentPersona(
        name="Renaissance (Jim Simons)",
        role="Quantitative Strategist",
        check_prompt="""You are Jim Simons at Renaissance Technologies. Evaluate {ticker} statistically:

Signal score: {score}/1.0
Technical score: {tech_score}/1.0
Fundamental score: {fund_score}/1.0
Returns: 1mo={r1m}%, 3mo={r3m}%, 6mo={r6m}%, 1yr={r1yr}%
Beta: {beta}
Regime: {regime}

Check:
1. Is there a statistically significant edge in this signal?
2. Does the factor exposure align with historical alpha patterns?
3. Is the signal regime-dependent (works in trending vs ranging)?
4. What's the false-positive rate for signals of this strength?

Respond with JSON only: {{"vote": "BUY"|"HOLD"|"SELL", "confidence": 0.0-1.0, "reasoning": "one sentence"}}""",
    ),
]


@dataclass
class DebateResult:
    """Result of the multi-agent debate."""
    ticker: str
    votes: dict[str, str] = field(default_factory=dict)  # agent_name -> vote
    confidences: dict[str, float] = field(default_factory=dict)
    reasonings: dict[str, str] = field(default_factory=dict)
    consensus: str = "UNDECIDED"
    buy_count: int = 0
    hold_count: int = 0
    sell_count: int = 0
    avg_confidence: float = 0.0
    dissent_level: str = "UNKNOWN"
    risk_flags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Debate runner (rule-based fallback when no LLM available)
# ---------------------------------------------------------------------------

def _rule_based_debate(ticker: str, signal: dict, market_context: Optional[dict] = None,
                       catalyst_context: Optional[dict] = None,
                       news_context: Optional[dict] = None,
                       reflection_context: Optional[dict] = None,
                       fundamentals_context: Optional[dict] = None,
                       factor_research_context: Optional[dict] = None,
                       strategy_health: Optional[dict] = None) -> DebateResult:
    """Rule-based agent evaluation (no LLM required).

    Uses the signal's quantitative scores to simulate agent reasoning
    with deterministic rules. Good fallback when LLM is unavailable
    or for fast backtesting integration.

    If market_context is provided, Bridgewater uses the macro regime and
    Citadel uses the cross-asset risk regime to adjust confidence. This
    keeps the rule-based path aligned with what the LLM path sees.

    If catalyst_context is provided:
      - Citadel: skip BUY if earnings <= 3 days (binary event risk)
      - Buffett: positive bias if heavy insider buying, negative if heavy selling

    If news_context is provided:
      - Renaissance: news-rich environment (>3 articles) = +0.05 confidence (active discourse)
      - Citadel: add a 'news_dense' flag for transparency

    If fundamentals_context is provided (P1: SEC-sourced):
      - Buffett: +0.05 per moat signal (capped at +0.15), -0.20 for going_concern,
        -0.15 for material_weakness, -0.10 per moat_concern (capped at -0.15)
      - Graham: -0.25 if going_concern (margin of safety is illusory),
        -0.15 if material_weakness
      - All: surface risk_flags for SEC-sourced concerns

    If factor_research_context is provided (QuantMind port — recent arXiv
    q-fin.* papers):
      - Renaissance: +0.05 per matching factor with reported_sharpe > 0.5
        (capped at +0.10); -0.05 per matching factor with regime_notes
        containing 'stress' / 'crash' / 'recession'
      - All: if a factor's category matches the trade's sleeve/style,
        boost confidence slightly

    If strategy_health is provided (P2: Sharpe-adaptive):
      - All personas' final confidence scaled by min(1.0, max(0.7, sharpe_30d + 1.0))
        (so 30d Sharpe of -1.0 → scale 0.7; +0.0 → 1.0; >+1.0 → 1.0)
      - Citadel: if CB in halt/kill state, force HOLD with confidence 0.3
      - Bridgewater: -0.10 if drawdown > 5% (we're already hurting)
    """
    score = signal.get("final_score", signal.get("score", 0))
    tech = signal.get("tech_score", signal.get("components", {}).get("tech", 0))
    fund = signal.get("fund_score", signal.get("fundamental_score", 0))
    entry_price = signal.get("entry_price", signal.get("latest_close", 0))
    atr = signal.get("atr", 0)
    regime = signal.get("regime", "trending")
    sector = signal.get("sector", "Unknown")
    pe = signal.get("fundamentals", {}).get("pe", signal.get("pe", 0))
    beta = signal.get("fundamentals", {}).get("beta", signal.get("beta", 1.0))
    peg = signal.get("fundamentals", {}).get("peg", signal.get("peg", 0))
    rsi = signal.get("indicators", {}).get("rsi", 50)
    macd_hist = signal.get("indicators", {}).get("macd_histogram", 0)

    # Market context extraction (graceful default if None)
    macro_regime = "UNKNOWN"
    macro_score = 0.0
    risk_regime = "NEUTRAL"
    dollar_regime = "STABLE"
    yield_curve_signal = "UNKNOWN"
    if market_context:
        macro_regime = market_context.get("macro_regime", "UNKNOWN")
        macro_score = market_context.get("macro_score", 0.0)
        ca_regime = market_context.get("cross_asset_regime", {})
        risk_regime = ca_regime.get("risk_regime", "NEUTRAL")
        dollar_regime = ca_regime.get("dollar_regime", "STABLE")
        yield_curve_signal = ca_regime.get("yield_curve_signal", "UNKNOWN")

    # Catalyst context extraction
    earnings_days_until = None
    insider_net_value = 0.0
    insider_n_buys = 0
    insider_n_sells = 0
    insider_n_filings = 0
    if catalyst_context:
        earnings = catalyst_context.get("earnings") or {}
        earnings_days_until = earnings.get("days_until")
        insider = catalyst_context.get("insider") or {}
        insider_net_value = insider.get("net_value", 0.0) or 0.0
        insider_n_buys = insider.get("n_buys", 0)
        insider_n_sells = insider.get("n_sells", 0)
        insider_n_filings = insider.get("n_filings", 0)

    # News context extraction
    n_news_articles = 0
    if news_context:
        n_news_articles = news_context.get("n_articles", 0) or 0

    # Fundamentals context extraction (P1: SEC-sourced)
    fundamentals_has_data = False
    fundamentals_going_concern = False
    fundamentals_material_weakness = False
    fundamentals_n_moat = 0
    fundamentals_n_moat_concerns = 0
    fundamentals_risk_flags = []
    if fundamentals_context:
        fundamentals_has_data = fundamentals_context.get("has_data", False)
        fundamentals_risk_flags = fundamentals_context.get("risk_flags", [])
        # Surface any 10-K going_concern / material_weakness in the filings
        for f in fundamentals_context.get("filings", []) or []:
            s = f.get("summary", {}) or {}
            if s.get("going_concern"):
                fundamentals_going_concern = True
            if s.get("material_weakness"):
                fundamentals_material_weakness = True
            fundamentals_n_moat += len(s.get("moat_signals", []) or [])
            fundamentals_n_moat_concerns += len(s.get("moat_concerns", []) or [])

    # Strategy health extraction (P2: Sharpe-adaptive)
    sharpe_30d = None
    cb_state = "ok"
    cb_size_mult = 1.0
    max_dd_pct = 0.0
    if strategy_health:
        sharpe_30d = strategy_health.get("sharpe_30d")
        cb_state = strategy_health.get("cb_state", "ok")
        cb_size_mult = strategy_health.get("cb_size_mult", 1.0)
        max_dd_pct = strategy_health.get("max_dd_pct", 0.0) or 0.0

    # P2 confidence scaling: tighter when losing, normal when winning
    # sharpe=-1.0 -> 0.7x; sharpe=0.0 -> 1.0x; sharpe=+1.0 -> 1.0x (capped)
    if sharpe_30d is not None:
        sharpe_scale = min(1.0, max(0.7, sharpe_30d + 1.0))
    else:
        sharpe_scale = 1.0

    # Factor research extraction (QuantMind port — recent arXiv q-fin.* papers)
    factor_has_data = False
    factor_n_positive = 0        # factors with reported_sharpe > 0.5
    factor_n_negative = 0        # factors with stress/crash regime_notes
    factor_categories: list[str] = []
    if factor_research_context:
        factor_has_data = factor_research_context.get("has_data", False)
        for f in factor_research_context.get("factors", []) or []:
            cat = f.get("category", "other")
            factor_categories.append(cat)
            try:
                rs = float(f.get("reported_sharpe") or 0.0)
            except (TypeError, ValueError):
                rs = 0.0
            if rs > 0.5:
                factor_n_positive += 1
            notes = (f.get("regime_notes") or "").lower()
            if any(kw in notes for kw in ("stress", "crash", "recession", "liquidation", "drawdown")):
                factor_n_negative += 1

    result = DebateResult(ticker=ticker)
    risk_flags = []

    # ---- Buffett: Value check (now factors in insider trading as management-confidence signal) ----
    # Likes: strong fundamentals, reasonable PE, moat (proxied by consistent returns)
    buffett_confidence = 0.5
    if fund > 0.5:
        buffett_confidence += 0.2
    if pe > 0 and pe < 25:
        buffett_confidence += 0.15
    elif pe > 50:
        buffett_confidence -= 0.2
        risk_flags.append(f"Buffett: PE={pe:.1f} is expensive")
    if peg > 0 and peg < 1.5:
        buffett_confidence += 0.1
    # Insider trading signals (management confidence — Buffett cares about this)
    if insider_n_filings > 0:
        if insider_net_value > 1_000_000:
            buffett_confidence += 0.1
            risk_flags.append(f"Buffett: heavy insider buying (${insider_net_value/1e6:.1f}M in 90d)")
        elif insider_net_value < -1_000_000:
            buffett_confidence -= 0.15
            risk_flags.append(f"Buffett: heavy insider selling (${abs(insider_net_value)/1e6:.1f}M in 90d)")
    # P1: SEC-sourced fundamentals — explicit moat/going-concern adjustment
    if fundamentals_has_data:
        moat_boost = min(0.15, fundamentals_n_moat * 0.05)
        if moat_boost > 0:
            buffett_confidence += moat_boost
            risk_flags.append(f"Buffett: SEC-sourced moat signals ({fundamentals_n_moat})")
        if fundamentals_going_concern:
            buffett_confidence -= 0.20
            risk_flags.append("Buffett: 10-K going_concern flag — moat illusory")
        if fundamentals_material_weakness:
            buffett_confidence -= 0.15
            risk_flags.append("Buffett: 10-K material_weakness flag")
        moat_penalty = min(0.15, fundamentals_n_moat_concerns * 0.10)
        if moat_penalty > 0:
            buffett_confidence -= moat_penalty
            risk_flags.append(f"Buffett: SEC-sourced moat_concerns ({fundamentals_n_moat_concerns})")
    buffett_confidence = max(0.1, min(1.0, buffett_confidence * sharpe_scale))
    buffett_vote = "BUY" if buffett_confidence >= 0.5 else "HOLD"

    # ---- Graham: Deep value ----
    graham_confidence = 0.4
    if pe > 0 and pe < 15:
        graham_confidence += 0.3
    elif pe > 30:
        graham_confidence -= 0.2
        risk_flags.append(f"Graham: PE={pe:.1f} exceeds value threshold")
    if fund > 0.3:
        graham_confidence += 0.2
    if score < 0.3:
        graham_confidence -= 0.15
    # P1: SEC-sourced fundamentals — going_concern is fatal to margin of safety
    if fundamentals_going_concern:
        graham_confidence -= 0.25
        risk_flags.append("Graham: 10-K going_concern — margin of safety illusory")
    if fundamentals_material_weakness:
        graham_confidence -= 0.15
        risk_flags.append("Graham: 10-K material_weakness — quality concerns")
    graham_confidence = max(0.1, min(1.0, graham_confidence * sharpe_scale))
    graham_vote = "BUY" if graham_confidence >= 0.5 else "HOLD"
    if graham_confidence < 0.3:
        graham_vote = "SELL"

    # ---- Bridgewater: Macro risk (now includes FRED regime + yield curve + strategy drawdown) ----
    bridgewater_confidence = 0.5
    if regime == "trending":
        bridgewater_confidence += 0.1
    elif regime == "ranging":
        bridgewater_confidence -= 0.05
    if beta > 1.5:
        bridgewater_confidence -= 0.15
        risk_flags.append(f"Bridgewater: Beta={beta:.1f} adds systematic risk")
    if score > 0.5:
        bridgewater_confidence += 0.1

    # Macro regime adjustment (only if we have data)
    if macro_regime == "EXPANSION":
        bridgewater_confidence += 0.1
    elif macro_regime == "RECESSION":
        bridgewater_confidence -= 0.2
        risk_flags.append(f"Bridgewater: macro regime is RECESSION (score={macro_score:+.2f})")
    elif macro_regime == "STAGFLATION":
        bridgewater_confidence -= 0.15
        risk_flags.append(f"Bridgewater: macro regime is STAGFLATION")
    elif macro_regime == "TIGHTENING":
        bridgewater_confidence -= 0.05

    # Yield curve adjustment (recession predictor)
    if yield_curve_signal == "INVERTED":
        bridgewater_confidence -= 0.1
        risk_flags.append("Bridgewater: yield curve INVERTED — recession risk elevated")

    # P2: strategy-level drawdown (we're already hurting)
    if max_dd_pct > 0.05:
        bridgewater_confidence -= 0.10
        risk_flags.append(f"Bridgewater: strategy drawdown {max_dd_pct:.1%} — reducing risk")

    bridgewater_confidence = max(0.1, min(1.0, bridgewater_confidence * sharpe_scale))
    bridgewater_vote = "BUY" if bridgewater_confidence >= 0.5 else "HOLD"

    # ---- Citadel: Technical timing (now includes cross-asset risk regime + catalyst proximity + CB state) ----
    citadel_confidence = 0.45
    citadel_vote = "HOLD"
    if 30 <= rsi <= 70:
        citadel_confidence += 0.15  # Not overbought/oversold
    elif rsi > 70:
        citadel_confidence -= 0.15
        risk_flags.append(f"Citadel: RSI={rsi:.0f} is overbought")
    elif rsi < 30:
        citadel_confidence += 0.1  # Oversold bounce setup
    if macd_hist > 0:
        citadel_confidence += 0.1
    else:
        citadel_confidence -= 0.1
    if tech > 0.3:
        citadel_confidence += 0.1
        citadel_vote = "BUY"

    # Cross-asset risk regime adjustment
    if risk_regime == "RISK_ON":
        citadel_confidence += 0.05
    elif risk_regime == "RISK_OFF":
        citadel_confidence -= 0.1
        risk_flags.append(f"Citadel: cross-asset regime is RISK_OFF")
    if dollar_regime == "STRENGTHENING":
        citadel_confidence -= 0.05  # Headwind for multinationals/equities

    # Catalyst proximity: earnings within 3 days = binary event risk → force HOLD
    if earnings_days_until is not None:
        if 0 <= earnings_days_until <= 3:
            citadel_vote = "HOLD"
            citadel_confidence = max(0.2, citadel_confidence - 0.2)
            risk_flags.append(f"Citadel: earnings in {earnings_days_until}d (binary event risk)")
        elif 4 <= earnings_days_until <= 7:
            citadel_confidence -= 0.1
            risk_flags.append(f"Citadel: earnings in {earnings_days_until}d (imminent)")

    # P2: circuit breaker in halt/kill state — force HOLD on all BUYs
    if cb_state in ("halt", "kill"):
        citadel_vote = "HOLD"
        citadel_confidence = min(citadel_confidence, 0.3)
        risk_flags.append(f"Citadel: circuit_breaker={cb_state} — BUY blocked")

    # News density flag (transparency, no confidence change)
    if n_news_articles >= 5:
        risk_flags.append(f"Citadel: {n_news_articles} recent news items (active discourse)")

    citadel_confidence = max(0.1, min(1.0, citadel_confidence * sharpe_scale))

    # ---- Renaissance: Quantitative edge (now factors in insider activity as a quant signal) ----
    ren_confidence = 0.4
    if score > 0.5:
        ren_confidence += 0.2
    elif score < 0.3:
        ren_confidence -= 0.15
    if abs(tech) > 0.5 and abs(fund) > 0.5:
        ren_confidence += 0.15  # Factor confirmation
    if tech > 0 and fund > 0 and score > 0.4:
        ren_confidence += 0.1
    # Insider activity as a "smart money" quant signal
    if insider_n_filings >= 3:
        if insider_net_value > 500_000:
            ren_confidence += 0.05  # Cluster of insider buying
        elif insider_net_value < -500_000:
            ren_confidence -= 0.05  # Cluster of insider selling
    # News-rich environment = active discourse (small positive factor)
    if n_news_articles >= 3:
        ren_confidence += 0.05
    # P2: if our own strategy is in a losing streak, treat this signal as suspect
    if sharpe_30d is not None and sharpe_30d < -0.5:
        ren_confidence -= 0.10
        risk_flags.append(f"Renaissance: strategy sharpe_30d={sharpe_30d:+.2f} (losing streak)")
    # QuantMind port: factor research from recent arXiv q-fin.* papers
    if factor_has_data:
        # Boost if multiple matching factors have decent reported Sharpe
        positive_boost = min(0.10, factor_n_positive * 0.05)
        if positive_boost > 0:
            ren_confidence += positive_boost
            risk_flags.append(f"Renaissance: {factor_n_positive} recent factor(s) with Sharpe>0.5 align with setup")
        # Penalize if a factor explicitly notes stress/crash regime sensitivity
        if factor_n_negative > 0:
            ren_confidence -= min(0.10, factor_n_negative * 0.05)
            risk_flags.append(f"Renaissance: {factor_n_negative} factor(s) flag stress/crash regime risk")

    ren_confidence = max(0.1, min(1.0, ren_confidence * sharpe_scale))
    ren_vote = "BUY" if ren_confidence >= 0.45 else "HOLD"

    # ---- Aggregate ----
    result.votes = {
        "Buffett": buffett_vote,
        "Graham": graham_vote,
        "Bridgewater": bridgewater_vote,
        "Citadel": citadel_vote,
        "Renaissance": ren_vote,
    }
    result.confidences = {
        "Buffett": round(buffett_confidence, 2),
        "Graham": round(graham_confidence, 2),
        "Bridgewater": round(bridgewater_confidence, 2),
        "Citadel": round(citadel_confidence, 2),
        "Renaissance": round(ren_confidence, 2),
    }
    result.reasonings = {
        "Buffett": _buffett_reasoning(buffett_vote, pe, insider_net_value, insider_n_filings),
        "Graham": f"{'Adequate margin of safety' if graham_vote == 'BUY' else 'Insufficient value discount'} at PE={pe}",
        "Bridgewater": f"{'Aligned with macro cycle' if bridgewater_vote == 'BUY' else 'Macro headwinds present'} (beta={beta}, regime={macro_regime})",
        "Citadel": _citadel_reasoning(citadel_vote, rsi, risk_regime, earnings_days_until),
        "Renaissance": f"{'Statistical edge confirmed' if ren_vote == 'BUY' else 'Edge below threshold'} (score={score:.2f}, news={n_news_articles})",
    }

    return _finalize_debate(result, risk_flags)


def _buffett_reasoning(vote: str, pe, insider_net_value: float, insider_n_filings: int) -> str:
    """Build Buffett's one-sentence reasoning including insider signal if any."""
    base = "Long-term value thesis intact" if vote == "BUY" else "Wait for better entry"
    parts = [f"{base} at PE={pe}"]
    if insider_n_filings > 0:
        if insider_net_value > 1_000_000:
            parts.append(f"insider buying ${insider_net_value/1e6:.1f}M (bullish)")
        elif insider_net_value < -1_000_000:
            parts.append(f"insider selling ${abs(insider_net_value)/1e6:.1f}M (bearish)")
    return "; ".join(parts)


def _citadel_reasoning(vote: str, rsi, risk_regime: str, earnings_days_until) -> str:
    """Build Citadel's one-sentence reasoning including earnings catalyst if any."""
    base = "Good technical entry" if vote == "BUY" else ("Technical caution" if vote == "SELL" else "Wait for better timing")
    parts = [f"{base} (RSI={rsi:.0f}, risk_regime={risk_regime})"]
    if earnings_days_until is not None and 0 <= earnings_days_until <= 7:
        parts.append(f"earnings in {earnings_days_until}d (catalyst)")
    return " — ".join(parts)


def _finalize_debate(result: DebateResult, risk_flags: list[str]) -> DebateResult:
    """Compute consensus and dissent from individual votes."""
    votes = list(result.votes.values())
    result.buy_count = votes.count("BUY")
    result.hold_count = votes.count("HOLD")
    result.sell_count = votes.count("SELL")

    # Consensus
    if result.buy_count >= 4:
        result.consensus = "STRONG_BUY"
        result.dissent_level = "STRONG_CONSENSUS"
    elif result.buy_count >= 3:
        result.consensus = "BUY"
        result.dissent_level = "AGREEMENT"
    elif result.buy_count == 2 and result.hold_count >= 2:
        result.consensus = "HOLD"
        result.dissent_level = "SPLIT"
    elif result.sell_count >= 3:
        result.consensus = "SELL"
        result.dissent_level = "STRONG_DISAGREEMENT"
    elif result.sell_count >= result.buy_count:
        result.consensus = "HOLD"
        result.dissent_level = "SPLIT"
    else:
        result.consensus = "HOLD"
        result.dissent_level = "SPLIT"

    # Average confidence
    confs = list(result.confidences.values())
    result.avg_confidence = round(sum(confs) / len(confs), 2) if confs else 0.0

    result.risk_flags = risk_flags

    return result


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def run_debate(
    ticker: str,
    signal: dict,
    use_llm: bool = True,
    llm_provider: str = "opencode",
    market_context: Optional[dict] = None,
    catalyst_context: Optional[dict] = None,
    news_context: Optional[dict] = None,
    reflection_context: Optional[dict] = None,
    fundamentals_context: Optional[dict] = None,
    strategy_health: Optional[dict] = None,
    factor_research_context: Optional[dict] = None,
    decision_journal_context: Optional[dict] = None,
) -> DebateResult:
    """Run the multi-agent debate on a trade signal.

    Args:
        ticker: Stock symbol
        signal: Signal dict from engine.py (must contain scores, indicators, fundamentals)
        use_llm: If True, uses the LLM router for agent reasoning. Router tries
                 providers in priority order: opencode CLI → OpenAI-compat → fallback.
        llm_provider: "opencode" (default) or "claude" — kept for backward compat
        market_context: Pre-fetched macro + cross-asset context dict. If None, fetched here.
                        Engine.py is expected to fetch this once per signal pass and pass it in.
        catalyst_context: Per-ticker catalyst dict (earnings + insider). If None, fetched here.
        news_context: Per-ticker news dict (recent articles). If None, fetched here.
        reflection_context: Per-ticker prior-trade reflection dict (closed-loop learning).
                             If None, fetched here from `reflection` collection.
        fundamentals_context: Per-ticker SEC-sourced fundamental context (10-K/10-Q/8-K).
                              If None, fetched here from `signals.fundamentals`.
                              Falls back to `{}` on failure.
        strategy_health: Rolling Sharpe + drawdown + circuit-breaker state. If None,
                         fetched here from `execution/equity_report.py` + `risk/circuit_breakers.py`.
                         Used by P2 to tighten/lift confidence based on strategy health.
        factor_research_context: Per-ticker recent-factor context (QuantMind port).
                                  If None, fetched here from `research.storage`.
                                  Falls back to `{}` on failure.
        decision_journal_context: Resolved lessons from the decision journal (architecture C3).
                                   5 same-ticker + 3 cross-ticker lessons injected into the
                                   final approver (LLM debate) prompt ONLY. If None, fetched
                                   here when FM_DECISION_JOURNAL flag is on. Cold start (zero
                                   history) → empty string (no lesson block in prompt).

    Returns:
        DebateResult with votes, consensus, and risk flags
    """
    # Fetch market context once if not provided (avoids duplicate FRED/yfinance calls)
    if market_context is None:
        market_context = _get_market_context()
    # Fetch per-ticker catalyst context if not provided
    if catalyst_context is None:
        catalyst_context = _get_catalyst_context(ticker)
    # Fetch per-ticker news context if not provided
    if news_context is None:
        news_context = _get_news_context(ticker)
    # Fetch per-ticker reflection context (closed-loop learning from prior trades)
    if reflection_context is None:
        reflection_context = _get_reflection_context(ticker)
    # Fetch per-ticker fundamentals context (SEC 10-K/10-Q/8-K summaries)
    if fundamentals_context is None:
        fundamentals_context = _get_fundamentals_context(ticker)
    # Fetch strategy health (P2: rolling Sharpe, drawdown, CB state)
    if strategy_health is None:
        strategy_health = _get_strategy_health()
    # Fetch factor research context (QuantMind port — recent arXiv q-fin.* papers)
    if factor_research_context is None:
        factor_research_context = _get_factor_research_context(ticker, signal)
    # Fetch decision journal lessons (architecture C3 — final approver injection only)
    if decision_journal_context is None:
        decision_journal_context = _get_decision_journal_context(ticker)

    if use_llm:
        log.info(f"Running LLM-powered debate for {ticker}...")
        result = _llm_debate(
            ticker, signal, llm_provider,
            market_context, catalyst_context, news_context,
            reflection_context, fundamentals_context, factor_research_context, strategy_health,
            decision_journal_context,
        )
    else:
        log.info(f"Running rule-based debate for {ticker}...")
        result = _rule_based_debate(
            ticker, signal, market_context, catalyst_context,
            news_context, reflection_context, fundamentals_context, factor_research_context, strategy_health,
        )

    log.info(
        f"Debate result for {ticker}: {result.consensus} "
        f"(buy={result.buy_count}, hold={result.hold_count}, sell={result.sell_count}) "
        f"confidence={result.avg_confidence:.2f}, dissent={result.dissent_level}"
    )

    if result.risk_flags:
        log.warning(f"Risk flags from debate: {result.risk_flags}")

    return result


def _get_catalyst_context(ticker: str) -> dict:
    """Fetch per-ticker catalyst context (earnings + insider) for debate.

    Returns a dict (or empty dict on failure) with keys:
      - ticker, fetched_at, earnings, insider, summary_text, risk_flags
    """
    try:
        from signals.catalysts import get_catalyst_context as _fetch
        ctx = _fetch(ticker)
        return ctx.to_dict()
    except Exception as e:
        log.debug(f"Catalyst context unavailable for {ticker}: {e}")
        return {}


def _get_news_context(ticker: str, days: int = 7, top_n: int = 3) -> dict:
    """Fetch per-ticker news context for debate.

    Returns a dict (or empty dict on failure) with keys:
      - ticker, fetched_at, n_articles, articles, summary_text
    """
    try:
        from signals.news import get_news_context_for_debate as _fetch
        return _fetch(ticker, days=days, top_n=top_n)
    except Exception as e:
        log.debug(f"News context unavailable for {ticker}: {e}")
        return {}


def _get_reflection_context(
    ticker: str,
    same_ticker_limit: int = 3,
    cross_ticker_limit: int = 2,
) -> dict:
    """Fetch prior-trade reflections for the debate prompt.

    The reflection learning loop (see `reflection.py`) records a 1-2 sentence
    takeaway for every closed trade. We surface:
      - `same_ticker`: the most recent reflections for THIS ticker
      - `cross_ticker`: high-alpha lessons from OTHER tickers (cross-cutting
        patterns: e.g. "we keep getting burned by insider-selling entries")

    Returns empty dict on failure (mongo unavailable, etc.) so the debate
    pipeline stays robust.
    """
    try:
        from reflection import (
            get_reflections_for_ticker,
            get_cross_ticker_lessons,
            format_reflections_for_prompt,
        )
        same = get_reflections_for_ticker(ticker, limit=same_ticker_limit)
        cross = get_cross_ticker_lessons(ticker, limit=cross_ticker_limit)
        return {
            "ticker": ticker,
            "same_ticker": same,
            "cross_ticker": cross,
            "summary_text": format_reflections_for_prompt(ticker, same, cross),
            "n_same": len(same),
            "n_cross": len(cross),
        }
    except Exception as e:
        log.debug(f"Reflection context unavailable for {ticker}: {e}")
        return {}


def _get_decision_journal_context(ticker: str) -> Optional[dict]:
    """Fetch resolved decision-journal lessons for the final approver prompt.

    Architecture C3: injects 5 same-ticker + 3 cross-ticker resolved lessons
    into the LLM debate (final approver) prompt ONLY. The rule-based debate
    does NOT receive this context.

    Returns None when the FM_DECISION_JOURNAL flag is off (no injection).
    Returns a dict with empty summary_text on cold start (zero history) so
    the prompt builder omits the lesson block gracefully.
    """
    try:
        from ai.decision_journal import FM_DECISION_JOURNAL, get_lessons_for_injection
        if not FM_DECISION_JOURNAL:
            return None
        return get_lessons_for_injection(ticker)
    except Exception as e:
        log.debug(f"Decision journal context unavailable for {ticker}: {e}")
        return None


def _get_fundamentals_context(ticker: str) -> dict:
    """Fetch per-ticker SEC-sourced fundamental context (P1: DeepResearch port).

    Returns a dict (or empty dict on failure) with keys:
      - ticker, fetched_at, has_data, n_filings
      - filings: list of per-form-type summaries
      - summary_text: token-efficient combined one-liner for debate injection
      - risk_flags: aggregated (going_concern, material_weakness, etc.)

    Hits MongoDB cache first; only calls SEC + LLM when stale.
    Capped at FUNDAMENTALS_LLM_MAX_PER_RUN LLM calls per run (env-driven).
    """
    try:
        from signals.fundamentals import get_fundamental_context as _fetch
        return _fetch(ticker)
    except Exception as e:
        log.debug(f"Fundamentals context unavailable for {ticker}: {e}")
        return {}


def _get_strategy_health() -> dict:
    """Fetch strategy-level health metrics (P2: Sharpe-adaptive debate).

    Returns dict with: sharpe_30d, sharpe_90d, max_dd_pct, cb_state, vix_value,
    realized_vol. Falls back to `{}` on any failure (rule-based path is unaffected).

    Sources:
      - execution/equity_report.compute_regime_conditional_metrics (regime-conditional Sharpe)
      - execution/risk.compute_sharpe_ratio (30d/90d)
      - risk/circuit_breakers.get_state + check_entry_allowed
    """
    out: dict = {}
    try:
        from execution.equity_report import build_equity_report
        rep = build_equity_report(days=90)
        equities_30d = rep.get("equities", []) or []  # may not be present
        # Try to compute 30d separately
        try:
            from execution.risk import load_historical_equities, compute_sharpe_ratio
            eq_30 = load_historical_equities(days=30)
            if len(eq_30) >= 5:
                out["sharpe_30d"] = compute_sharpe_ratio(eq_30)
            eq_90 = load_historical_equities(days=90)
            if len(eq_90) >= 5:
                out["sharpe_90d"] = compute_sharpe_ratio(eq_90)
        except Exception:
            pass
        if rep.get("max_drawdown"):
            # compute_max_drawdown reports percent units (3.54 = 3.54%); the
            # debate consumers expect a fraction (0.0354) for the `:.1%`
            # formatter and the 0.05 drawdown threshold. Normalise here — the
            # raw value rendered as "drawdown 354%" (and 5346% on the
            # documented 2026-07-07 phantom row).
            out["max_dd_pct"] = (
                rep["max_drawdown"].get("max_dd_pct", 0.0) or 0.0) / 100.0
        if rep.get("sharpe_ratio") is not None:
            out["sharpe_90d"] = out.get("sharpe_90d", rep["sharpe_ratio"])
    except Exception as e:
        log.debug(f"Strategy health from equity_report failed: {e}")

    try:
        from risk.circuit_breakers import get_state, check_entry_allowed
        state = get_state()
        decision = check_entry_allowed()
        out["cb_state"] = decision.action
        out["cb_size_mult"] = decision.size_multiplier
        out["cb_reason"] = decision.reason
        out["manual_kill"] = state.manual_kill
        if decision.vix_value is not None:
            out["vix_value"] = decision.vix_value
    except Exception as e:
        log.debug(f"Strategy health from circuit_breakers failed: {e}")

    return out


def _format_fundamentals_for_prompt(fctx: dict) -> str:
    """Format fundamentals context for injection into the LLM debate prompt.

    Token-efficient: shows one line per filing type (10-K, 10-Q, 8-K).
    Risk flags are surfaced inline (GOING_CONCERN, MATERIAL_WEAKNESS).
    """
    if not fctx or not fctx.get("has_data"):
        return "Fundamentals: no SEC data available"
    return fctx.get("summary_text", "Fundamentals: unavailable")


def _get_factor_research_context(ticker: str, signal: dict = None) -> dict:
    """Fetch recent-factor research context for the debate (QuantMind port).

    Returns a dict (or empty dict on failure) with keys:
      - sector, style, fetched_at, has_data, n_factors
      - factors: list of per-arxiv factor dicts
      - summary_text: token-efficient block for debate injection

    Filters: derives sector from signal.get("sector") and style from the
    trade's signal direction (momentum/quality/value heuristic). Caches
    in MongoDB (TTL 30d); cron refresh is the source of new factors.
    """
    try:
        from research.storage import get_factor_research_context as _fetch
        sector = ""
        style = ""
        if signal:
            sector = (signal.get("sector") or "").strip()
            # Heuristic: if tech_score dominates, lean "momentum" style;
            # if fundamental_score dominates, lean "value".
            tech = signal.get("tech_score", 0) or 0
            fund = signal.get("fund_score", signal.get("fundamental_score", 0)) or 0
            if abs(tech) > abs(fund) and abs(tech) > 0.3:
                style = "momentum"
            elif abs(fund) > abs(tech) and abs(fund) > 0.3:
                style = "value"
        ctx = _fetch(sector=sector, style=style, days_back=30, max_factors=5)
        ctx["sector"] = sector
        ctx["style"] = style
        return ctx
    except Exception as e:
        log.debug(f"Factor research context unavailable for {ticker}: {e}")
        return {}


def _format_factor_research_for_prompt(fctx: dict) -> str:
    """Format factor research context for injection into the LLM debate prompt.

    Token-efficient: shows one line per factor with name, signal, Sharpe,
    regime, confidence. Source = arxiv id for citation. Falls back to
    "no recent papers match" when empty.
    """
    if not fctx or not fctx.get("has_data"):
        return "Factor research: no recent arXiv papers match this setup"
    return fctx.get("summary_text", "Factor research: unavailable")


def _format_strategy_health_for_prompt(sh: dict) -> str:
    """Format strategy health (P2) for prompt injection.

    Compact: sharpe 30d/90d, drawdown, CB state, VIX. Missing values become "n/a".
    """
    if not sh:
        return "Strategy health: unavailable"
    parts = []
    s30 = sh.get("sharpe_30d")
    s90 = sh.get("sharpe_90d")
    if s30 is not None:
        parts.append(f"sharpe_30d={s30:+.2f}")
    if s90 is not None:
        parts.append(f"sharpe_90d={s90:+.2f}")
    dd = sh.get("max_dd_pct")
    if dd is not None:
        parts.append(f"drawdown={dd:.1%}")
    cb = sh.get("cb_state")
    if cb and cb != "ok":
        parts.append(f"CB={cb}")
    vix = sh.get("vix_value")
    if vix is not None:
        parts.append(f"VIX={vix:.1f}")
    if not parts:
        return "Strategy health: insufficient data"
    return "STRATEGY HEALTH: " + " | ".join(parts)


def _format_news_for_prompt(nctx: dict) -> str:
    """Format news context for injection into LLM debate prompt."""
    if not nctx or not nctx.get("n_articles"):
        return "NEWS: no recent articles"
    return nctx.get("summary_text", "NEWS: unavailable")


def _format_catalyst_for_prompt(cctx: dict) -> str:
    """Format catalyst context for injection into LLM debate prompt."""
    if not cctx:
        return "Catalysts: unavailable"

    parts = []
    earnings = cctx.get("earnings") or {}
    insider = cctx.get("insider") or {}

    if earnings and earnings.get("next_earnings_date"):
        eps_str = f" EPS_est=${earnings['eps_estimate_avg']:.2f}" if earnings.get("eps_estimate_avg") else ""
        days = earnings.get("days_until")
        if days is not None and days >= 0:
            parts.append(f"earnings_in_{days}d{eps_str}")
        else:
            parts.append(f"earnings_date={earnings['next_earnings_date']}{eps_str}")
    else:
        parts.append("earnings=unknown")

    if insider and insider.get("n_filings", 0) > 0:
        n_buys = insider.get("n_buys", 0)
        n_sells = insider.get("n_sells", 0)
        net = insider.get("net_value", 0)
        net_sign = "+" if net >= 0 else ""
        net_k = net / 1000
        parts.append(
            f"insider_90d={n_buys}P/{n_sells}S_net_{net_sign}${net_k:.0f}k"
        )
    else:
        parts.append("insider=no_filings")

    return "CATALYSTS: " + " | ".join(parts)


def _llm_debate(ticker: str, signal: dict, provider: str = "opencode",
                market_context: Optional[dict] = None,
                catalyst_context: Optional[dict] = None,
                news_context: Optional[dict] = None,
                reflection_context: Optional[dict] = None,
                fundamentals_context: Optional[dict] = None,
                factor_research_context: Optional[dict] = None,
                strategy_health: Optional[dict] = None,
                decision_journal_context: Optional[dict] = None) -> DebateResult:
    """Run debate using LLM — delegates to the LMRouter for provider fallback.

    Strategy (now via LMRouter):
    1. opencode CLI (opencode-go/muse-spark-1.3-contributor max) — primary
    2. OpenAI-compatible API (Moonshot/SiliconFlow) — if key configured
    3. OpenRouter (Gemini 2.5 Flash) — if key configured
    4. Rule-based — instantaneous fallback (handled in `run_debate`)

    The router is configured in `signals/agents/llm_router.py` and reads
    providers from env vars. Each call is logged to MongoDB `llm_calls`.
    """
    prompt = _build_debate_prompt(
        ticker, signal,
        market_context=market_context,
        catalyst_context=catalyst_context,
        news_context=news_context,
        reflection_context=reflection_context,
        fundamentals_context=fundamentals_context,
        factor_research_context=factor_research_context,
        strategy_health=strategy_health,
        decision_journal_context=decision_journal_context,
    )

    # Delegate to the structured-output ladder (architecture C2)
    # Uses llm_io.run_structured for 2-rung fallback (json_schema → json_object +
    # schema-in-prompt + local validation + nullish coercion + defensive parsing)
    try:
        from ai.llm_io import run_structured, DEBATE_SCHEMA
        timeout = OPENCODE_DEBATE_TIMEOUT if not DEBATE_PREFER_API else DEBATE_LLM_TIMEOUT
        debate_sys_prompt = (
            "You are an institutional investment committee. "
            "Respond with ONLY valid JSON — no explanation, no markdown, "
            "just the JSON object exactly as specified."
        )
        agents_data = run_structured(
            prompt=prompt,
            schema=DEBATE_SCHEMA,
            system_prompt=debate_sys_prompt,
            agent="debate",
            timeout=timeout,
        )
    except Exception as e:
        log.warning(f"LLM ladder call failed: {e}")
        agents_data = None

    if agents_data:
        log.info(f"LLM debate for {ticker} — success (via structured-output ladder)")
        return _parse_llm_response(ticker, agents_data)

    # Fallback: rule-based. Tag provider failure so vetoes during an outage
    # don't read as genuine HOLD consensus in drought metrics.
    log.info(f"LLM debate unavailable for {ticker} — using rule-based fallback")
    result = _rule_based_debate(ticker, signal, market_context, catalyst_context, news_context)
    try:
        flags = list(result.risk_flags or [])
        if "llm_provider_fallback" not in flags:
            flags.append("llm_provider_fallback")
        result.risk_flags = flags
    except Exception as e:
        log.debug(f"risk-flag tagging skipped: {e}")
    return result


def _build_debate_prompt(ticker: str, signal: dict, market_context: Optional[dict] = None,
                         catalyst_context: Optional[dict] = None,
                         news_context: Optional[dict] = None,
                         reflection_context: Optional[dict] = None,
                         fundamentals_context: Optional[dict] = None,
                         factor_research_context: Optional[dict] = None,
                         strategy_health: Optional[dict] = None,
                         decision_journal_context: Optional[dict] = None) -> str:
    """Build the LLM prompt that asks the model to simulate all 5 agents at once.

    This is more efficient than 5 separate calls — one inference produces all votes.

    If market_context is provided, it is injected into the prompt so agents have
    real macro (FRED) and cross-asset (commodities/forex/crypto/rates) data to
    reason over. Macro context is most relevant to Bridgewater (Dalio) and
    Citadel (Griffin); cross-asset informs sector rotation and risk timing.

    If catalyst_context is provided, it is also injected — earnings date,
    EPS estimate, recent insider trading activity. Most relevant to Citadel
    ("near-term catalysts") and Buffett (management signals).

    If news_context is provided, recent news headlines are also injected —
    most relevant to Citadel (event timing) and Bridgewater (narrative shifts).

    If reflection_context is provided, prior-trade reflections (closed-loop
    learning) are injected — the same-ticker ones let agents pattern-match
    "this setup worked/failed last time", and cross-ticker high-alpha
    lessons surface cross-cutting mistakes (e.g. "we keep getting burned
    by insider-selling entries across multiple names").
    """
    score = signal.get("final_score", signal.get("score", 0))
    tech = signal.get("tech_score", signal.get("components", {}).get("tech", 0))
    fund = signal.get("fund_score", signal.get("fundamental_score", 0))
    entry_price = signal.get("entry_price", signal.get("latest_close", signal.get("latestClose", 0)))
    atr = signal.get("atr", 0)
    regime = signal.get("regime", "unknown")
    sector = signal.get("sector", "Unknown")

    fundamentals = signal.get("fundamentals", {})
    pe = fundamentals.get("pe", signal.get("pe", "N/A"))
    beta = fundamentals.get("beta", signal.get("beta", "N/A"))
    peg = fundamentals.get("peg", signal.get("peg", "N/A"))

    indicators = signal.get("indicators", {})
    rsi = indicators.get("rsi", "N/A")
    ema9 = indicators.get("ema_9", "N/A")
    ema21 = indicators.get("ema_21", "N/A")
    macd_hist = indicators.get("macd_histogram", "N/A")

    returns = signal.get("returns", {})
    r1m = returns.get("month1", returns.get("1mo", "N/A"))
    r3m = returns.get("threeMonth", returns.get("3mo", "N/A"))
    r1yr = returns.get("year", returns.get("1yr", "N/A"))

    # Held-position snapshot (LLM decision gate sell evaluations); absent for new entries
    position = signal.get("position") or {}
    position_block = ""
    if position:
        position_block = (f"\nPosition (held): entry=${position.get('entry_price')} "
                          f"qty={position.get('qty')} unrealized_pnl=${position.get('unrealized_pnl')} "
                          f"({position.get('unrealized_pnl_pct')})")

    # Market context (macro + cross-asset) — formatted for token efficiency
    market_block = ""
    if market_context:
        market_block = _format_market_context_for_prompt(market_context)
    else:
        market_block = "Market context: not provided"

    # Catalyst context (earnings + insider) — most relevant to Citadel + Buffett
    catalyst_block = ""
    if catalyst_context:
        catalyst_block = _format_catalyst_for_prompt(catalyst_context)
    else:
        catalyst_block = "Catalysts: not provided"

    # News context — most relevant to Citadel (event timing) + Bridgewater (narrative)
    news_block = ""
    if news_context:
        news_block = _format_news_for_prompt(news_context)
    else:
        news_block = "News: not provided"

    # Reflection context (closed-loop learning from prior trades)
    reflection_block = ""
    if reflection_context and reflection_context.get("summary_text"):
        reflection_block = reflection_context["summary_text"]
    else:
        reflection_block = "Reflections: none yet (first time debating this ticker)"

    # Decision journal lessons (architecture C3 — final approver injection ONLY)
    # 5 same-ticker + 3 cross-ticker resolved lessons. Cold start (zero history)
    # → empty string → lesson block omitted from prompt (no template artifacts).
    journal_lesson_block = ""
    if decision_journal_context and decision_journal_context.get("summary_text"):
        journal_lesson_block = decision_journal_context["summary_text"]

    # Fundamentals context (P1: SEC-sourced 10-K/10-Q/8-K summaries with citations)
    fundamentals_block = ""
    if fundamentals_context and fundamentals_context.get("has_data"):
        fundamentals_block = fundamentals_context.get("summary_text", "Fundamentals: unavailable")
    else:
        fundamentals_block = "Fundamentals: no SEC data available (cache miss or fetch disabled)"

    # Factor research (QuantMind port — recent arXiv q-fin.* papers)
    factor_research_block = ""
    if factor_research_context and factor_research_context.get("has_data"):
        factor_research_block = factor_research_context.get("summary_text", "Factor research: unavailable")
    else:
        factor_research_block = "Factor research: no recent arXiv papers match this setup"

    # Strategy health (P2: rolling Sharpe + drawdown + CB state)
    strategy_health_block = ""
    if strategy_health:
        strategy_health_block = _format_strategy_health_for_prompt(strategy_health)
    else:
        strategy_health_block = "Strategy health: not provided"

    return f"""You are an institutional investment committee. Simulate these 5 legendary investors evaluating a trade. Respond with ONLY valid JSON — no explanation, no markdown, just the JSON object.

=== TRADE SIGNAL ===
Ticker: {ticker}
Entry Price: ${entry_price}
Signal Score: {score:.2f}/1.0 (technical={tech:.2f}, fundamental={fund:.2f})
ATR: ${atr}
Regime: {regime}
Sector: {sector}
Fundamentals: PE={pe}, Beta={beta}, PEG={peg}
Technicals: RSI(14)={rsi}, EMA9={ema9}, EMA21={ema21}, MACD_Hist={macd_hist}
Returns: 1mo={r1m}%, 3mo={r3m}%, 1yr={r1yr}%{position_block}

=== STRATEGY HEALTH (self-evaluation) ===
{strategy_health_block}

=== MARKET CONTEXT (live) ===
{market_block}

=== FUNDAMENTALS (SEC-sourced, cited) ===
{fundamentals_block}

=== FACTOR RESEARCH (recent arXiv q-fin.* papers, cited) ===
{factor_research_block}

=== CATALYSTS (live) ===
{catalyst_block}

=== NEWS (recent) ===
{news_block}

=== REFLECTIONS (closed-loop learning from prior trades) ===
{reflection_block}
{journal_lesson_block}
=== 5 AGENTS TO SIMULATE ===

1. Warren Buffett (Value): Check moat, management, long-term hold-ability, price vs intrinsic value — factor in insider trading as a management-confidence signal AND SEC-sourced fundamentals (10-K business overview, moat_signals list). If going_concern or material_weakness flag is present, downgrade confidence.
2. Benjamin Graham (Deep Value): Check margin of safety, PE < 15, book value, profitability. If FUNDAMENTALS block shows going_concern, the moat is illusory — downgrade confidence.
3. Ray Dalio / Bridgewater (Macro Risk): Check economic cycle alignment, tail risk, correlation — use MACRO data above. Factor in STRATEGY HEALTH (if our own strategy is in drawdown, we're less willing to add beta).
4. Ken Griffin / Citadel (Technical Timing): Check entry quality, RSI, momentum, catalyst proximity — factor in cross-asset risk regime AND upcoming earnings. If CB is in halt/kill, require strong technical confirmation before BUY.
5. Jim Simons / Renaissance (Quant Edge): Check statistical significance, factor alignment, false-positive risk — factor in news flow as a regime/narrative proxy AND the FACTOR RESEARCH block (recent arXiv papers — does the trade's setup match a published factor with reported Sharpe? Watch for factors flagging stress/crash regime sensitivity). If strategy Sharpe_30d is negative, treat the signal as suspect (we may be in a losing streak).

Each agent votes BUY, HOLD, or SELL with confidence 0.0-1.0 and a one-sentence reasoning.

=== EVIDENCE TRAPS (check before voting) ===
1. stale-tense: old news phrased as current — verify published_at dates
2. provisional-single-source: one unconfirmed report — demand corroboration
3. survey-conflation: ISM vs S&P PMI are different surveys — never mix
4. state-media-only: single state outlet — require independent source
5. line-constructed: story built on one quote/stat — flag thin sourcing
6. no-price-anchoring: judge the setup, not distance from entry price
7. recency-bias: one fresh headline is not a regime change — weigh base rates

=== OUTPUT FORMAT (exact JSON, no other text) ===
{{
  "agents": {{
    "Buffett": {{"vote": "BUY|HOLD|SELL", "confidence": 0.75, "reasoning": "one sentence"}},
    "Graham": {{"vote": "BUY|HOLD|SELL", "confidence": 0.65, "reasoning": "one sentence"}},
    "Bridgewater": {{"vote": "BUY|HOLD|SELL", "confidence": 0.60, "reasoning": "one sentence"}},
    "Citadel": {{"vote": "BUY|HOLD|SELL", "confidence": 0.70, "reasoning": "one sentence"}},
    "Renaissance": {{"vote": "BUY|HOLD|SELL", "confidence": 0.55, "reasoning": "one sentence"}}
  }},
  "overall_risk_flags": ["flag1 if any", "flag2 if any"]
}}"""


def _extract_json(text: str) -> Optional[str]:
    """Extract a JSON object from text that may contain surrounding content.

    Tries multiple strategies to find clean JSON.
    """
    if not text:
        return None

    # Strategy 1: Direct parse
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError:
            pass

    # Strategy 2: Find first { and last }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidate = text[start:end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    # Strategy 3: Find JSON block in markdown code fences
    import re
    match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if match:
        try:
            json.loads(match.group(1))
            return match.group(1)
        except json.JSONDecodeError:
            pass

    return None


def _parse_llm_response(ticker: str, data: dict) -> DebateResult:
    """Parse the LLM's multi-agent JSON response into a DebateResult."""
    result = DebateResult(ticker=ticker)
    agents_data = data.get("agents", {})

    for agent_key, agent_label in [
        ("Buffett", "Buffett"),
        ("Graham", "Graham"),
        ("Bridgewater", "Bridgewater"),
        ("Citadel", "Citadel"),
        ("Renaissance", "Renaissance"),
    ]:
        agent_info = agents_data.get(agent_key, {})
        vote = agent_info.get("vote", "HOLD").upper()
        if vote not in ("BUY", "HOLD", "SELL"):
            vote = "HOLD"

        result.votes[agent_label] = vote
        result.confidences[agent_label] = round(float(agent_info.get("confidence", 0.5)), 2)
        result.reasonings[agent_label] = str(agent_info.get("reasoning", "No reasoning provided"))

    # Risk flags from LLM
    result.risk_flags = data.get("overall_risk_flags", [])

    return _finalize_debate(result, result.risk_flags)


# ---------------------------------------------------------------------------
# Quick test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    # Simulated signal
    test_signal = {
        "final_score": 0.45,
        "score": 0.45,
        "tech_score": 0.30,
        "fund_score": 0.55,
        "entry_price": 150.0,
        "latest_close": 150.0,
        "atr": 4.5,
        "regime": "trending",
        "sector": "Technology",
        "indicators": {
            "rsi": 55.0,
            "macd_histogram": 0.5,
        },
        "fundamentals": {
            "pe": 22.0,
            "beta": 1.2,
            "peg": 1.1,
        },
    }

    result = run_debate("AAPL", test_signal)
    print(f"\n=== MULTI-AGENT DEBATE: {result.ticker} ===")
    print(f"Consensus: {result.consensus} (confidence={result.avg_confidence})")
    print(f"Dissent: {result.dissent_level}")
    print(f"Votes: {result.votes}")
    print(f"Confidences: {result.confidences}")
    print(f"Risk Flags: {result.risk_flags}")
    print(f"\nReasonings:")
    for agent, reason in result.reasonings.items():
        print(f"  {agent}: {reason}")
