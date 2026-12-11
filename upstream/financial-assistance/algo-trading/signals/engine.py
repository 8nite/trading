"""
Signal Aggregation Engine

Combines news, technical, and fundamental scores into a final
decision and writes a signal document to MongoDB.

The Change Stream listener watches the signals collection and
triggers order execution when status = "ready".
"""

import os
import time
import uuid
import json
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dotenv import load_dotenv
from db.mongo import get_collection
from db.log_setup import get_logger
from signals.news import get_news_score
from signals.technical import calc_technical_score
from execution.risk import get_trading_client, log_portfolio_snapshot, _fm_tracked_symbols

# override=True: cron wrappers source the ROOT .env first (ai-team-common.sh), which
# can pin stale values (e.g. OPENCODE_DEBATE_VARIANT=max). algo-trading/.env is the
# authoritative config for this app and must win over ambient env. 2026-10-13 fix.
load_dotenv(override=True)

log = get_logger(__name__)

WEIGHT_NEWS = float(os.getenv("WEIGHT_NEWS", "0.20"))
WEIGHT_TECH = float(os.getenv("WEIGHT_TECHNICAL", "0.30"))
WEIGHT_FUND = float(os.getenv("WEIGHT_FUNDAMENTAL", "0.50"))

# ─── Calibration flag (architecture C1; default OFF = legacy blend bit-identical) ───
# When ON: cross-sectional rank-transform of fund/news/tech → calibrated weights
# → Platt-scaled P(win) → thresholds re-expressed as P(win). When OFF (or unset):
# the legacy weighted blend below runs unchanged (golden fixture regression in
# tests/test_calibration.py). One-line rollback: CALIBRATION_MODE=off (or unset).
CALIBRATION_MODE = os.getenv("CALIBRATION_MODE", "off").lower() in ("1", "true", "yes", "on")

# ─── Phase-2 profitability flags (2026-08-16; all default OFF = live behavior
# unchanged until validated by A/B backtest. See memory/backtest-lab-repair) ───
# No new buys when SPY < 40-week SMA (dual-momentum absolute filter).
REGIME_TREND_GATE = os.getenv("REGIME_TREND_GATE", "0").lower() in ("1", "true", "yes")
# Skip buy signals whose edge over the buy bar is < margin (noise filter).
RANK_CONCENTRATION = os.getenv("RANK_CONCENTRATION", "0").lower() in ("1", "true", "yes")
RANK_MIN_MARGIN = float(os.getenv("RANK_MIN_MARGIN", "0.10"))
# No new entries within N days of earnings (binary-event risk).
EARNINGS_BLACKOUT = os.getenv("EARNINGS_BLACKOUT", "0").lower() in ("1", "true", "yes")
EARNINGS_BLACKOUT_DAYS = int(os.getenv("EARNINGS_BLACKOUT_DAYS", "3"))

# ─── Decision Journal flag (architecture C3; default OFF = zero behavior change) ───
# When ON: Phase A appends pending entries per decision (zero LLM cost);
# Phase B resolves pending entries with realized return + alpha + lesson;
# lessons injected into the final approver (debate) prompt only.
# Rollback: FM_DECISION_JOURNAL=off (or unset).
FM_DECISION_JOURNAL = os.getenv("FM_DECISION_JOURNAL", "off").lower() in ("1", "true", "yes", "on")

# ─── Risk Debate flag (architecture C4; default OFF = zero behavior change) ───
# When ON: after the persona debate, a 3-way aggressive/conservative/neutral
# debate attacks the concrete proposal with typed output (action/entry/stop/
# sizing + nullish coercion). A deterministic post-pass enforces per-name cap,
# max positions, min size, daily loss limit with auto-reduce where feasible,
# and closes-before-opens ordering. Evidence gating before any LLM call
# (snapshot mismatch → abort/fallback with zero LLM spend).
# Rollback: FM_RISK_DEBATE=off (or unset).
FM_RISK_DEBATE_FLAG = os.getenv("FM_RISK_DEBATE", "off").lower() in ("1", "true", "yes", "on")

# ─── LLM decision gate (mode B; DEFAULT gate per operator 2026-12-11) ───
# gate: LLM verdict decides — HOLD->BUY promotion allowed — but hard screens
# (liquidity, news abstain, social/thesis blocks, cooldowns, entry caps) and
# execution sizing/circuit breakers stay deterministic. Any LLM failure
# (provider down, timeout, invalid output) falls back to the legacy score
# decision for that candidate.
# shadow: verdict logged only, legacy decides. off: legacy score gate decides,
# LLM debate vetoes BUYs only (pre-gate behavior). Rollback: FM_LLM_DECISION=off|shadow.
FM_LLM_DECISION = os.getenv("FM_LLM_DECISION", "gate").lower()
if FM_LLM_DECISION == "shadow":
    pass
elif FM_LLM_DECISION in ("off", "0", "false", "no"):
    FM_LLM_DECISION = "off"
else:
    FM_LLM_DECISION = "gate"  # gate/on/1/true/typo -> mode B default
FM_LLM_MIN_CONF = float(os.getenv("FM_LLM_MIN_CONF", os.getenv("DEBATE_MIN_CONF", "0.65")))

# Thesis-tracker sell overlay (AI Berkshire port, 2026-06-27).
# When the thesis-review cron writes a SELL/TRIM signal for a ticker, the
# engine reads it and blocks new BUYs for that ticker until the file is
# updated. The signals file lives at:
#   memory/market-signals/thesis_review_signals.json
THESIS_SELL_OVERLAY_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "memory"
    / "market-signals"
    / "thesis_review_signals.json"
)


def _load_thesis_sell_overlay() -> dict:
    """Load thesis-review sell overlay (in-memory cache, 5m TTL).

    Returns {ticker: {action, health, ...}} for any ticker with an active
    thesis signal (health ≤ 4). Empty dict if file missing or stale.
    """
    import time as _time
    now = _time.time()
    cache = _load_thesis_sell_overlay._cache
    if (now - cache.get("ts", 0)) < 300 and cache.get("data") is not None:
        return cache["data"]
    data = {}
    try:
        if THESIS_SELL_OVERLAY_PATH.exists():
            payload = json.loads(THESIS_SELL_OVERLAY_PATH.read_text())
            data = payload.get("signals", {}) or {}
    except Exception as e:
        log.debug(f"thesis sell overlay read failed (non-fatal): {e}")
    cache["ts"] = now
    cache["data"] = data
    return data


_load_thesis_sell_overlay._cache = {"ts": 0, "data": None}  # type: ignore[attr-defined]


def get_decision(final_score: float, risk_on: bool = False) -> str:
    # Thresholds raised for quarterly holding strategy (2026-05-26):
    # Higher bar means fewer, higher-conviction entries.
    # Regime adjustment (2026-08-13): in risk-on regimes (RISK_ON cross-asset
    # regime, or EXPANSION macro), the buy bar drops 0.35→0.25 so the fund
    # deploys into rallies instead of watching them with stale limits.
    strong_buy_bar = 0.60 if risk_on else 0.70
    buy_bar = 0.25 if risk_on else 0.35
    if final_score >= strong_buy_bar:
        return "STRONG_BUY"
    if final_score >= buy_bar:
        return "BUY"
    if final_score <= -0.70:
        return "STRONG_SELL"
    if final_score <= -0.35:
        return "SELL"
    return "HOLD"


def buy_threshold(risk_on: bool = False) -> float:
    """Current BUY bar (mirrors get_decision)."""
    return 0.25 if risk_on else 0.35


def signal_side(final_score: float) -> str:
    return "buy" if final_score > 0 else "sell"


def map_llm_decision(consensus, avg_confidence, held=False, min_conf=None):
    """Map an LLM debate consensus to a trade decision. Pure; HOLD = no trade.

    Clamps (deterministic, cannot be overridden by the model): sells only on
    held names (long-only book), buys never re-buy a held name, and
    low-confidence verdicts abstain. Returns (decision, attribution dict).
    """
    consensus = str(consensus or "").upper()
    try:
        conf = float(avg_confidence or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    if not math.isfinite(conf):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    bar = FM_LLM_MIN_CONF if min_conf is None else float(min_conf)
    base = {"consensus": consensus or "UNKNOWN", "avg_confidence": round(conf, 4),
            "min_confidence": bar, "held": bool(held)}
    if consensus in ("BUY", "STRONG_BUY"):
        if conf < bar:
            return "HOLD", {**base, "reason": "llm_low_confidence"}
        if held:
            return "HOLD", {**base, "reason": "holding_no_rebuy"}
        return consensus, {**base, "reason": "llm_buy"}
    if consensus in ("SELL", "STRONG_SELL"):
        if conf < bar:
            return "HOLD", {**base, "reason": "llm_low_confidence"}
        if not held:
            return "HOLD", {**base, "reason": "llm_sell_not_held"}
        return consensus, {**base, "reason": "llm_sell"}
    return "HOLD", {**base, "reason": "llm_hold"}


def spy_trend_gate() -> tuple[bool, str]:
    """REGIME_TREND_GATE: absolute-momentum filter on the market itself.

    Dual momentum (Antonacci): require the index above its long trend before
    taking new longs. Uses SPY weekly close vs 40-week SMA (≈200-day MA).
    Computed from bars — works point-in-time in backtests (market_regime Mongo
    is frozen there) and live. Returns (allowed, detail).

    Caches per day; failure = permissive (gate open, detail explains).
    """
    if not REGIME_TREND_GATE:
        return True, "gate_off"
    # Cache keyed on datetime.now() (NOT time.time()): the backtest freezes
    # datetime.now() per sim day, so the gate re-evaluates every day; a real-
    # clock key would compute once (day 1) and serve one stale regime for the
    # entire run. Live behavior is unchanged (both are wall clock there).
    now = datetime.now(timezone.utc).timestamp()
    cache = spy_trend_gate._cache
    if now - cache.get("ts", 0) < 3600 and cache.get("data") is not None:
        return cache["data"]
    try:
        from signals.technical import fetch_bars
        df = fetch_bars("SPY", days=400)
        allowed, detail = True, "gate_open"
        if df is None or df.empty or len(df) < 45:
            detail = "insufficient_spy_bars (gate permissive)"
        else:
            close = df["close"]
            sma40 = float(close.tail(40).mean())
            last = float(close.iloc[-1])
            if last < sma40:
                allowed, detail = False, f"spy_below_40w_sma ({last:.2f} < {sma40:.2f})"
            else:
                detail = f"spy_above_40w_sma ({last:.2f} ≥ {sma40:.2f})"
    except Exception as e:
        allowed, detail = True, f"gate_error_permissive ({type(e).__name__})"
    spy_trend_gate._cache = {"ts": now, "data": (allowed, detail)}
    return allowed, detail


spy_trend_gate._cache = {"ts": 0, "data": None}  # type: ignore[attr-defined]


def get_order_type(final_score: float, risk_on: bool = False) -> str:
    """High conviction = market order, moderate = limit order."""
    bar = 0.60 if risk_on else 0.70
    return "market" if abs(final_score) >= bar else "limit"


def process_candidate(
    candidate: dict,
    run_id: str,
    market_context: dict | None = None,
    risk_on: bool = False,
    held: bool = False,
    trend_gate: dict | None = None,
    cal_ctx: dict | None = None,
    workflow=None,
) -> dict | None:
    """
    Run full signal pipeline for one candidate.
    Returns signal doc if actionable, None if HOLD.

    Args:
        candidate: Candidate dict from MongoDB
        run_id: Signal pass ID
        market_context: Pre-fetched macro + cross-asset context (None = debate will fetch)
        risk_on: Regime adjustment flag — lowers buy bar + market-order bar
        held: Ticker is already in the book — gets real news scores, only SELLs
            are actionable; BUY decisions return None.
        trend_gate: {"trend_allowed": bool, "trend_detail": str} from
            spy_trend_gate() — buys blocked when the market trend filter is shut.
        cal_ctx: Calibration context (CALIBRATION_MODE=on). When provided,
            pre-computed rank-transformed scores + calibrated weights + Platt
            params + P(win) thresholds are used instead of the legacy blend.
            When None (flag off), the legacy weighted blend runs unchanged.
    """
    ticker = candidate["ticker"]
    t0 = time.monotonic()
    mirofish_attr = None
    llm_attr = None
    early_debate = None
    early_debate_failed = False
    llm_hold_reason = None

    def report(status, reason, signal=None):
        if workflow is not None:
            workflow.record(ticker, status, reason, held=held, signal=signal,
                            scores=signal.get("scores", {}) if signal else {},
                            mirofish_tilt=mirofish_attr, llm_decision=llm_attr)

    log.info(f"[{run_id}] Processing {ticker} (fund_score={candidate.get('fundamental_score', 0):.3f})")

    # 1. Fundamental score (already computed by Stock Analyst ETL)
    fund_score = candidate.get("fundamental_score", 0.0)

    # ── CALIBRATION_MODE=on: use pre-computed scores (skip tech/news API calls) ──
    _calibrated = cal_ctx is not None and ticker in cal_ctx.get("precomputed", {})
    cal_order_type = None

    if _calibrated:
        pc = cal_ctx["precomputed"][ticker]
        tech_result = pc["tech_result"]
        news_result = pc["news_result"]
        news_score = pc["news"]
        tech_score = pc["tech"]
    else:
        # 2. Technical score — skip news API if tech+fund combined is strongly negative
        tech_result = calc_technical_score(ticker)
        if tech_result.get("error") == "low_liquidity":
            log.info(f"[{run_id}] {ticker} skipped — low liquidity (avg_vol={tech_result.get('avg_volume',0):,.0f})")
            report("screened_out", "low_liquidity")
            return None
        if tech_result.get("error"):
            log.warning(f"[{run_id}] {ticker} technical error: {tech_result.get('error')}")
            report("data_unavailable", "technical_data_unavailable")
            return None

        tech_score = tech_result.get("score", 0.0)

        # 3. Pre-score filter — skip news fetch if a new candidate is too weak.
        # Held tickers are NOT skipped: news is yfinance+VADER (free, no
        # quota), so names in the book get real scores for sell re-eval.
        # ponytail: 9 held fetches/day is trivial vs yfinance limits; any
        # fetch failure falls back to 0.0 inside get_news_score.
        pre_score = (tech_score * WEIGHT_TECH) + (fund_score * WEIGHT_FUND)
        if not held and pre_score < -0.20:
            log.info(
                f"[{run_id}] {ticker} news skipped — pre_score={pre_score:.3f} too low "
                f"(tech={tech_score:.3f} fund={fund_score:.3f})"
            )
            news_score = 0.0
            news_result = {"score": 0.0, "article_count": 0, "skipped": True, "source": "skipped"}
        else:
            news_result = get_news_score(ticker)
            news_score = news_result.get("score", 0.0)
            if news_result.get("quota_exceeded"):
                log.warning(f"[{run_id}] {ticker} news quota exceeded, using score=0.0")

    # A successful search with no coverage is different from a provider outage.
    # New entries abstain on unavailable evidence; protective exits stay live.
    news_unavailable = news_result.get("source") in ("error", "stale")
    if news_unavailable and not held:
        report("data_unavailable", "news_unavailable")
        return None

    # 4. Aggregate
    if _calibrated:
        # CALIBRATION_MODE=on: rank-transformed scores + calibrated weights + Platt P(win)
        from signals.calibration import calibrated_composite, calibrated_decision, pwin_to_final_score
        rt_scores = cal_ctx["rank_transformed"][ticker]
        _composite, _p_win = calibrated_composite(rt_scores, cal_ctx["weights"], cal_ctx["fit"])
        final_score = pwin_to_final_score(_p_win)
        decision = calibrated_decision(_p_win, cal_ctx["thresholds"])
        cal_order_type = "market" if _p_win >= cal_ctx["thresholds"]["strong_buy"] else "limit"
        log.info(
            f"[{run_id}] {ticker}: CALIBRATED "
            f"news={news_score:+.3f} tech={tech_score:+.3f} fund={fund_score:+.3f} "
            f"→ composite={_composite:.4f} P(win)={_p_win:.4f} final={final_score:+.4f} [{decision}]"
        )
    else:
        # Legacy weighted blend (unchanged when CALIBRATION_MODE=off)
        final_score = round(
            (news_score * WEIGHT_NEWS) +
            (tech_score * WEIGHT_TECH) +
            (fund_score * WEIGHT_FUND),
            4,
        )
        decision = get_decision(final_score, risk_on=risk_on)
    base_final = final_score

    # 4b. Social overlay (SVC from trading-dashboard, SOCIAL_OVERLAY=1).
    # Post-aggregation, additive — the 0.50/0.20/0.30 formula is untouched.
    # crowd flag blocks BUYs (fade risk); spike ±0.05 nudge. Every evaluation
    # is traced (JSONL + Mongo decision_traces) for input→outcome fine-tuning.
    social_row = None
    social_block = None
    try:
        from signals.social import evaluate as social_evaluate
        from signals.social import ENABLED as SOCIAL_ENABLED
        from signals.social import BOOST as SOCIAL_BOOST
        if SOCIAL_ENABLED:
            adj, social_row, social_block = social_evaluate(ticker, base_final)
            if social_block and not held:
                log.warning(f"[{run_id}] {ticker} BLOCKED by social overlay: {social_block}")
                try:
                    from signals.social import trace_line
                    trace_line(
                        "fm-social", ticker, "blocked", social_block,
                        {"fund": fund_score, "news": news_score, "tech": tech_score,
                         "final_base": base_final, "social": social_row},
                        {"SOCIAL_OVERLAY": 1, "SOCIAL_BOOST": SOCIAL_BOOST},
                    )
                except Exception:
                    pass
                report("screened_out", "social_overlay")
                return None
            if adj != base_final:
                log.info(f"[{run_id}] {ticker} social overlay: {base_final:+.4f} → {adj:+.4f} (svc={social_row.get('svc')})")
                final_score = adj
    except Exception as e:
        log.debug(f"[{run_id}] {ticker} social overlay error (non-fatal): {e}")

    # 4c. Research tilt (proven shadow research; fully automatic).
    # Post-aggregation, additive, bounded ±0.03 — smaller than the social
    # overlay. Applies only in the legacy path (the calibrated decision is
    # never re-derived), only when the promotion gate for evidence-brief-v1 /
    # short is open on a fresh status doc. Never blocks, never vetoes,
    # never touches risk or entry caps. Fail-closed by default: no status,
    # closed/stale status, abstaining view, kill switch
    # (FM_RESEARCH_SIGNALS_KILL=1), or any error all mean zero tilt and
    # unchanged scores.
    research_attr = {"status": "disabled", "reason": "research_signals_disabled"}
    if not _calibrated:
        try:
            from research.promotion import evaluate_tilt
            _tilt, research_attr = evaluate_tilt(ticker, get_collection)
            if _tilt:
                log.info(f"[{run_id}] {ticker} research tilt: {final_score:+.4f} → {final_score + _tilt:+.4f} ({research_attr})")
                final_score = round(final_score + _tilt, 4)
        except Exception as e:
            log.debug(f"[{run_id}] {ticker} research tilt error (non-fatal): {e}")
            research_attr = {"status": "error", "reason": type(e).__name__}

    # 4d. MiroFish tilt (SPY T+1 crowd outlook; reduce-only, opt-in).
    # Evaluate ONLY a legacy, non-held candidate that is already BUY/STRONG_BUY
    # before this overlay. A negative nudge may downgrade that decision, but can
    # never create/strengthen a SELL or affect an exit/holding.
    mirofish_attr = {
        "status": "skipped", "reason": "not_evaluated", "applied": False,
        "pre_tilt_decision": decision, "post_tilt_decision": decision,
        "pre_tilt_score": final_score, "post_tilt_score": final_score,
    }
    if _calibrated:
        mirofish_attr["reason"] = "calibrated"
    elif held:
        mirofish_attr["reason"] = "held"
    else:
        pre_tilt_decision = get_decision(final_score, risk_on=risk_on)
        mirofish_attr.update(pre_tilt_decision=pre_tilt_decision,
                             post_tilt_decision=pre_tilt_decision)
        if pre_tilt_decision not in ("BUY", "STRONG_BUY"):
            mirofish_attr["reason"] = "native_not_buy"
        else:
            pre_tilt_score = final_score
            try:
                from signals.mirofish_tilt import evaluate_mirofish_tilt
                _mtilt, mirofish_attr = evaluate_mirofish_tilt()
            except Exception as e:
                log.debug(f"[{run_id}] {ticker} mirofish tilt error (non-fatal): {e}")
                _mtilt = 0.0
                mirofish_attr = {"status": "error", "reason": type(e).__name__}
            if not isinstance(mirofish_attr, dict):
                _mtilt = 0.0
                mirofish_attr = {"status": "error", "reason": "invalid_attribution"}
            if (not isinstance(_mtilt, (int, float)) or isinstance(_mtilt, bool)
                    or not math.isfinite(_mtilt) or _mtilt > 0):
                _mtilt = 0.0
                mirofish_attr = {"status": "error", "reason": "invalid_tilt"}
            if _mtilt:
                tilted_score = round(pre_tilt_score + _mtilt, 4)
                tilted_decision = get_decision(tilted_score, risk_on=risk_on)
                if tilted_decision in ("SELL", "STRONG_SELL"):
                    mirofish_attr = {"status": "skipped", "reason": "unsafe_decision"}
                else:
                    final_score = tilted_score
                    decision = tilted_decision
                    mirofish_attr.update(status="applied", applied=True,
                                         tilt=_mtilt)
                    log.info(
                        f"[{run_id}] {ticker} mirofish tilt: {pre_tilt_score:+.4f} "
                        f"→ {final_score:+.4f} ({pre_tilt_decision}→{decision}; "
                        f"{mirofish_attr})"
                    )
            else:
                mirofish_attr["applied"] = False
                decision = get_decision(final_score, risk_on=risk_on)
            mirofish_attr.update(
                pre_tilt_decision=pre_tilt_decision,
                post_tilt_decision=decision,
                pre_tilt_score=pre_tilt_score,
                post_tilt_score=final_score,
            )
    downgraded = (mirofish_attr.get("applied") is True
                  and mirofish_attr.get("pre_tilt_decision") in ("BUY", "STRONG_BUY")
                  and mirofish_attr.get("post_tilt_decision") in ("BUY", "STRONG_BUY", "HOLD")
                  and mirofish_attr.get("post_tilt_decision") != mirofish_attr.get("pre_tilt_decision"))
    try:
        from signals.social import trace_line
        trace_line(
            "fm-mirofish", ticker,
            "buy-to-hold" if downgraded and decision == "HOLD"
            else "applied" if mirofish_attr.get("applied") else "skipped",
            "mirofish_downgrade" if downgraded else mirofish_attr.get("reason", "unknown"),
            {"fund": fund_score, "news": news_score, "tech": tech_score,
             "final_base": base_final, "pre_tilt_score": mirofish_attr.get("pre_tilt_score"),
             "post_tilt_score": mirofish_attr.get("post_tilt_score"),
             "pre_tilt_decision": mirofish_attr.get("pre_tilt_decision"),
             "post_tilt_decision": mirofish_attr.get("post_tilt_decision")},
            {"mirofish_tilt": mirofish_attr, "risk_on": risk_on},
            outcome_ref=run_id,
        )
    except Exception:
        pass  # never break trading on trace failure

    # CALIBRATION_MODE=on: the calibrated decision was computed above from
    # P(win) thresholds; do NOT overwrite it with the legacy score-threshold
    # get_decision() (which would re-apply 0.70/0.35 logic on the remapped
    # score, defeating calibration). Only re-derive via get_decision in the
    # legacy path, where the social overlay may have nudged final_score.
    if not _calibrated:
        decision = get_decision(final_score, risk_on=risk_on)
    elapsed = time.monotonic() - t0

    log.info(
        f"[{run_id}] {ticker}: "
        f"news={news_score:+.3f}(w={WEIGHT_NEWS}) "
        f"tech={tech_score:+.3f}(w={WEIGHT_TECH}) "
        f"fund={fund_score:+.3f}(w={WEIGHT_FUND}) "
        f"→ final={final_score:+.4f} [{decision}] "
        f"regime={tech_result.get('regime','?')} "
        f"({elapsed:.1f}s)"
    )

    # ── LLM decision layer (FM_LLM_DECISION=shadow|gate) ──
    # One debate call per candidate reaching the decision point; the hard
    # screens above (liquidity, news abstain, social block) already ran, so a
    # blocked candidate never spends an LLM call. shadow: verdict logged only,
    # legacy decision trades (and the early result is reused as the buy veto
    # below — no second call). gate: verdict replaces the score decision
    # (HOLD->BUY promotion allowed); any LLM failure falls back to the legacy
    # score decision. off: skipped entirely, legacy path untouched.
    legacy_decision = decision
    if FM_LLM_DECISION in ("shadow", "gate"):
        llm_attr = {"mode": FM_LLM_DECISION, "status": "pending",
                    "legacy_decision": legacy_decision}
        debate_signal = {
            "ticker": ticker, "final_score": final_score, "score": final_score,
            "tech_score": tech_score, "fund_score": fund_score,
            "fundamental_score": fund_score,
            "latest_close": tech_result.get("latest_close"),
            "entry_price": tech_result.get("latest_close"),
            "atr": tech_result.get("atr"), "regime": tech_result.get("regime"),
            "sector": candidate.get("sector"),
            "indicators": tech_result.get("indicators") or {},
            "components": tech_result.get("components") or {},
            "scores": {"news": news_score, "technical": tech_score,
                       "fundamental": fund_score},
        }
        if held:
            try:
                from execution.risk import get_trading_client
                def _pf(_pos, *keys):
                    for _k in keys:
                        _v = _pos.get(_k) if isinstance(_pos, dict) else getattr(_pos, _k, None)
                        if _v is not None:
                            return _v
                    return None
                for _pos in (get_trading_client().get_all_positions() or []):
                    if str(_pf(_pos, "symbol", "ticker") or "").upper() == ticker:
                        debate_signal["position"] = {
                            "entry_price": _pf(_pos, "avg_entry_price", "entry_price"),
                            "qty": _pf(_pos, "qty", "shares"),
                            "unrealized_pnl": _pf(_pos, "unrealized_pl", "unrealized_pnl"),
                            "unrealized_pnl_pct": _pf(_pos, "unrealized_plpc"),
                        }
                        break
            except Exception as e:
                log.debug(f"[{run_id}] {ticker} held-position fetch for LLM debate failed (non-fatal): {e}")
        try:
            from signals.agents.debate import run_debate as _debate_early
            early_debate = _debate_early(ticker, debate_signal, market_context=market_context)
        except Exception as e:
            early_debate_failed = True
            log.warning(f"[{run_id}] {ticker} LLM debate unavailable: {type(e).__name__}")
        if early_debate is not None and "llm_provider_fallback" in (early_debate.risk_flags or []):
            early_debate_failed = True
            early_debate = None
        if early_debate_failed or early_debate is None:
            early_debate_failed = True
            llm_attr.update(
                status="fallback_score_gate" if FM_LLM_DECISION == "gate" else "failed_shadow",
                reason="llm_unavailable", mapped_decision=legacy_decision, applied=False)
        else:
            mapped, map_attr = map_llm_decision(
                early_debate.consensus, early_debate.avg_confidence, held=held)
            llm_attr.update(status="ok", votes=getattr(early_debate, "votes", None),
                            dissent_level=getattr(early_debate, "dissent_level", None),
                            mapped_decision=mapped,
                            applied=(FM_LLM_DECISION == "gate"), **map_attr)
            if FM_LLM_DECISION == "gate":
                decision = mapped
                if decision == "HOLD":
                    llm_hold_reason = map_attr.get("reason", "llm_hold")
        log.info(
            f"[{run_id}] {ticker} LLM decision [{FM_LLM_DECISION}]: "
            f"status={llm_attr.get('status')} legacy={legacy_decision} "
            f"mapped={llm_attr.get('mapped_decision')} conf={llm_attr.get('avg_confidence')}")

    if decision == "HOLD":
        hold_reason = llm_hold_reason or ("mirofish_downgrade" if downgraded else "below_threshold")
        try:
            from signals.social import trace_line
            trace_line(
                "fm-social", ticker, "hold", hold_reason,
                {"fund": fund_score, "news": news_score, "tech": tech_score,
                 "final_base": base_final, "final": final_score, "social": social_row,
                 "mirofish_tilt": mirofish_attr, "llm_decision": llm_attr},
                {"WEIGHT_NEWS": WEIGHT_NEWS, "WEIGHT_TECH": WEIGHT_TECH,
                 "WEIGHT_FUND": WEIGHT_FUND, "risk_on": risk_on},
                outcome_ref=run_id,
            )
        except Exception:
            pass
        report("hold", hold_reason)
        return None

    # Held ticker with a buy-side decision: already in the book, skip silently.
    # (Decision-based, not score-based: equivalent in legacy mode, and in gate
    # mode an LLM BUY on a held name must not re-buy regardless of score.)
    if held and decision in ("BUY", "STRONG_BUY"):
        log.info(f"[{run_id}] {ticker} held — {decision} skipped (no re-buys)")
        report("hold", "holding_no_rebuy")
        return None

    # Effective side follows the (possibly LLM-mapped) decision, not the raw
    # score sign — a promoted HOLD->BUY has a low/negative score, an LLM SELL
    # on a held name may carry a positive one.
    decision_side = "buy" if decision in ("BUY", "STRONG_BUY") else "sell"

    # REGIME_TREND_GATE: market below its long trend → no NEW longs (sells pass).
    if REGIME_TREND_GATE and decision_side == "buy":
        tg = trend_gate or {}
        if not tg.get("trend_allowed", True):
            log.info(f"[{run_id}] {ticker} {decision} skipped — trend gate closed ({tg.get('trend_detail')})")
            report("screened_out", "trend_gate")
            return None

    # RANK_CONCENTRATION: only act on signals with a clear edge over the buy
    # bar — marginal 0.01-over-threshold fills are noise (top-decile momentum
    # effect concentrates in the strongest names).
    # CALIBRATION_MODE=on: use calibrated buy threshold (P(win)-remapped to [-1,1]).
    _eff_buy_bar = buy_threshold(risk_on)
    if _calibrated:
        from signals.calibration import pwin_to_final_score as _p2f
        _eff_buy_bar = _p2f(cal_ctx["thresholds"]["buy"])
    if (
        RANK_CONCENTRATION
        and decision_side == "buy"
        and (final_score - _eff_buy_bar) < RANK_MIN_MARGIN
    ):
        log.info(
            f"[{run_id}] {ticker} {decision} below margin — "
            f"final={final_score:+.4f} vs bar+{RANK_MIN_MARGIN}={_eff_buy_bar + RANK_MIN_MARGIN:.4f} — skipped"
        )
        report("screened_out", "rank_margin")
        return None

    # EARNINGS_BLACKOUT: no new entries right before a binary event. The
    # catalysts module caches earnings dates 24h (1 yfinance call).
    if EARNINGS_BLACKOUT and decision_side == "buy":
        try:
            from signals.catalysts import get_upcoming_earnings
            ern = get_upcoming_earnings(ticker)
            days = getattr(ern, "days_until", None)
            if days is not None and 0 <= days <= EARNINGS_BLACKOUT_DAYS:
                log.warning(
                    f"[{run_id}] {ticker} BUY skipped — earnings in {days}d "
                    f"(blackout ≤{EARNINGS_BLACKOUT_DAYS}d)"
                )
                report("screened_out", "earnings_blackout")
                return None
        except Exception as e:
            log.debug(f"[{run_id}] {ticker} earnings blackout check failed (non-fatal): {e}")

    # Dedup: skip if a signal already exists for this ticker today
    col = get_collection("signals")
    from signals.workflow import session_bounds
    session_date, today_start, today_end = session_bounds(datetime.now(timezone.utc))
    if col.find_one({"ticker": ticker, "createdAt": {"$gte": today_start, "$lt": today_end},
                     "status": {"$nin": ["error", "blocked_data"]}}):
        log.info(f"[{run_id}] {ticker} signal already written today — skipping duplicate")
        report("deduplicated", "signal_already_evaluated")
        return None

    # Order type stays deterministic: in gate mode an LLM STRONG_BUY is a
    # market order and a plain/promoted BUY is a limit order; otherwise the
    # legacy score/calibration-based rule applies unchanged.
    if FM_LLM_DECISION == "gate" and llm_attr and llm_attr.get("status") == "ok":
        order_type = "market" if decision == "STRONG_BUY" else "limit"
    elif cal_order_type is not None:
        order_type = cal_order_type
    else:
        order_type = get_order_type(final_score, risk_on=risk_on)

    signal = {
        "ticker": ticker,
        "run_id": run_id,
        "session_date": session_date,
        "sector": candidate.get("sector"),
        "decision": decision,
        "side": decision_side,
        "order_type": order_type,
        "final_score": final_score,
        "final_score_base": base_final,  # pre-social-overlay score (attribution)
        "social": social_row,  # SVC vector at decision time (None = overlay off/unknown)
        "research_tilt": research_attr,  # promotion-gated short-horizon tilt (attribution)
        "mirofish_tilt": mirofish_attr,  # reduce-only SPY T+1 crowd tilt (attribution)
        "scores": {
            "news": news_score,
            "technical": tech_score,
            "fundamental": fund_score,
        },
        "technical_detail": tech_result.get("components"),
        "technical_indicators": tech_result.get("indicators"),
        "regime": tech_result.get("regime"),
        "latest_close": tech_result.get("latest_close"),
        "atr": tech_result.get("atr"),
        "avg_volume": tech_result.get("avg_volume"),
        "news_detail": {
            "article_count": news_result.get("article_count"),
            "event_types": news_result.get("event_types"),
            "source": news_result.get("source"),
        },
        "status": "ready",  # Change Stream watches for this
        "execution_path": "direct",  # Mark as direct execution to prevent listener double-execution
        "createdAt": datetime.now(timezone.utc),
        "data_quality": {"news": news_result.get("source", "unknown"),
                         "news_unavailable": news_unavailable},
    }
    if llm_attr is not None:
        signal["llm_decision"] = llm_attr

    # Metrics: track signal generation
    try:
        from observability.metrics import metric_inc
        metric_inc("signals_generated", labels={"decision": decision})
    except Exception:
        pass  # never break trading on metrics failure

    result = col.insert_one(signal)
    # Keep ObjectId for DB queries; expose string version for serialization
    signal["_id"] = result.inserted_id
    signal["id"] = str(result.inserted_id)
    log.info(f"[{run_id}] Signal written for {ticker} → {decision} (id={result.inserted_id})")

    # ── Decision Journal Phase A: append pending entry (architecture C3) ──
    # Zero LLM cost — appends ticker, action, scores, thesis hash, as_of.
    # Gated by FM_DECISION_JOURNAL flag — no-op when off.
    if FM_DECISION_JOURNAL:
        try:
            from ai.decision_journal import append_pending_entry, compute_thesis_hash
            as_of_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            t_hash = compute_thesis_hash(signal)
            append_pending_entry(
                ticker=ticker,
                action=decision,
                scores=signal.get("scores", {}),
                thesis_hash=t_hash,
                as_of=as_of_date,
                signal_id=signal["id"],
                run_id=run_id,
                entry_price=signal.get("latest_close"),
            )
            log.info(f"[{run_id}] Decision Journal Phase A: pending entry appended for {ticker} (thesis_hash={t_hash})")
        except Exception as e:
            log.warning(f"[{run_id}] Decision Journal Phase A failed (non-fatal): {e}")

    # Decision trace — the full input vector behind this signal (fine-tuning hook)
    try:
        from signals.social import trace_line
        trace_line(
            "fm-social", ticker, decision.lower().replace("_", "-"), "signal-written",
            {"fund": fund_score, "news": news_score, "tech": tech_score,
             "final_base": base_final, "final": final_score, "social": social_row,
             "mirofish_tilt": mirofish_attr, "llm_decision": llm_attr},
            {"WEIGHT_NEWS": WEIGHT_NEWS, "WEIGHT_TECH": WEIGHT_TECH,
             "WEIGHT_FUND": WEIGHT_FUND, "risk_on": risk_on,
             "mirofish_tilt": mirofish_attr},
            outcome_ref=signal["id"],
        )
    except Exception:
        pass  # never break trading on trace failure

    # Execute order immediately (Change Stream listener is legacy/unused in production)
    # Mark signal as "executed_direct" so the listener won't double-execute if it's still running
    if signal["side"] == "buy":
        if workflow is not None and workflow.entry_block:
            signal["status"] = "blocked_data"
            signal["block_reasons"] = [workflow.entry_block]
            col.update_one({"_id": signal["_id"]}, {"$set": {
                "status": signal["status"], "block_reasons": signal["block_reasons"]}})
            report("data_unavailable", workflow.entry_block, signal)
            return signal
        # Run multi-agent debate before execution (adds risk flags and confidence)
        # shadow/gate: reuse the early verdict (one LLM call total).
        # gate + early failure: score-gate fallback already decided — no veto.
        # shadow + early failure: preserve today's fail-closed buy behavior.
        # off: legacy call here, unchanged.
        DEBATE_VETO = os.getenv("DEBATE_VETO", "1").lower() in ("1", "true", "yes")
        DEBATE_MIN_CONF = float(os.getenv("DEBATE_MIN_CONF", "0.65"))

        debate_result = None
        if FM_LLM_DECISION == "gate" and early_debate_failed:
            pass  # fallback: trade on the legacy score decision, no debate veto
        elif early_debate is not None:
            debate_result = early_debate
        elif FM_LLM_DECISION in ("shadow", "gate"):
            log.warning(f"Debate unavailable for {ticker}: llm_debate_failed_early")
            signal["status"] = "blocked_data"
            col.update_one({"_id": signal["_id"]}, {"$set": {
                "status": "blocked_data", "block_reasons": ["research_unavailable"]}})
            report("data_unavailable", "research_unavailable", signal)
            return signal
        else:
            try:
                from signals.agents.debate import run_debate as _debate
                debate_result = _debate(ticker, signal, market_context=market_context)
            except Exception as e:
                log.warning(f"Debate unavailable for {ticker}: {type(e).__name__}")
                signal["status"] = "blocked_data"
                col.update_one({"_id": signal["_id"]}, {"$set": {
                    "status": "blocked_data", "block_reasons": ["research_unavailable"]}})
                report("data_unavailable", "research_unavailable", signal)
                return signal

        if debate_result is not None:
            signal["debate"] = {
                "consensus": debate_result.consensus,
                "dissent_level": debate_result.dissent_level,
                "votes": debate_result.votes,
                "confidences": debate_result.confidences,
                "avg_confidence": debate_result.avg_confidence,
                "risk_flags": debate_result.risk_flags,
                "reasonings": debate_result.reasonings,
            }
            if "llm_provider_fallback" in (debate_result.risk_flags or []):
                signal["status"] = "blocked_data"
                col.update_one({"_id": signal["_id"]}, {"$set": {
                    "status": "blocked_data", "debate": signal["debate"],
                    "block_reasons": ["research_unavailable"]}})
                report("data_unavailable", "research_unavailable", signal)
                return signal

            if FM_LLM_DECISION != "gate":
                # Debate Veto: block BUY if consensus is SELL/STRONG_SELL/HOLD or confidence is too low.
                # Skipped in gate mode — the early verdict already decided.
                if DEBATE_VETO:
                    veto_reasons = []
                    consensus = str(debate_result.consensus or "").upper()
                    avg_conf = float(debate_result.avg_confidence or 0.0)

                    if consensus in ("SELL", "STRONG_SELL"):
                        veto_reasons.append(f"consensus is {consensus} (dissent={debate_result.dissent_level})")
                    elif consensus == "HOLD":
                        veto_reasons.append(f"consensus is HOLD (dissent={debate_result.dissent_level})")
                    elif avg_conf < DEBATE_MIN_CONF:
                        veto_reasons.append(f"avg_confidence {avg_conf:.2f} < min {DEBATE_MIN_CONF}")

                    if veto_reasons:
                        reason_str = "; ".join(veto_reasons)
                        log.warning(f"[{run_id}] {ticker} BUY BLOCKED by debate veto: {reason_str}")
                        signal["status"] = "blocked_debate"
                        signal["block_reasons"] = [f"debate veto: {reason_str}"]
                        col.update_one(
                            {"_id": signal["_id"]},
                            {"$set": {
                                "status": "blocked_debate",
                                "block_reasons": signal["block_reasons"],
                                "debate": signal["debate"],
                            }},
                        )
                        try:
                            from observability.metrics import metric_inc
                            metric_inc("orders_blocked_debate", labels={"ticker": ticker})
                        except Exception:
                            pass
                        report("vetoed", "debate_veto", signal)
                        return signal

                # Downgrade STRONG_BUY if debate strongly disagrees (fallback if veto disabled)
                if decision == "STRONG_BUY" and debate_result.dissent_level in ("STRONG_DISAGREEMENT", "SPLIT"):
                    signal["decision"] = "BUY"
                    signal["debate_downgrade"] = True
                    log.warning(f"Debate downgraded STRONG_BUY→BUY for {ticker} (dissent={debate_result.dissent_level})")

        # Thesis-tracker sell overlay: if the thesis-review cron has flagged
        # this ticker (health ≤ 4 → SELL/TRIM), block the new BUY. Lets the
        # engine re-evaluate without us taking on a name whose thesis is broken.
        thesis_overlay = _load_thesis_sell_overlay()
        if ticker in thesis_overlay:
            sig = thesis_overlay[ticker]
            log.warning(
                f"[{run_id}] {ticker} BLOCKED by thesis-tracker overlay: "
                f"action={sig.get('action')} health={sig.get('health')} "
                f"trigger={sig.get('trigger')}"
            )
            signal["status"] = "blocked_thesis"
            signal["thesis_block"] = sig
            col.update_one(
                {"_id": signal["_id"]},
                {"$set": {"status": "blocked_thesis", "thesis_block": sig}},
            )
            try:
                from observability.metrics import metric_inc
                metric_inc("orders_blocked_thesis", labels={"ticker": ticker})
            except Exception:
                pass
            report("vetoed", "thesis_overlay", signal)
            return signal

        # ── Second-stage risk debate + hard-constraint enforcer (architecture C4) ──
        # After the persona debate produces a candidate trade, a 3-way
        # aggressive/conservative/neutral debate (1 round, count-terminated)
        # attacks the concrete proposal. A deterministic post-pass enforces
        # per-name cap, max positions, min size, daily loss limit with
        # auto-reduce. Evidence gating before any LLM call (zero LLM spend on
        # mismatch). Gated by FM_RISK_DEBATE flag — no-op when off.
        if FM_RISK_DEBATE_FLAG:
            try:
                from ai.risk_debate import run_risk_debate, get_risk_config

                # Build candidate trade from signal
                rd_candidate = {
                    "ticker": ticker,
                    "action": "BUY" if signal["side"] == "buy" else "SELL",
                    "entry_price": signal.get("latest_close"),
                    "final_score": signal.get("final_score", 0),
                    "atr": signal.get("atr", 0),
                }

                # Snapshot = deterministic inputs at signal construction time
                rd_snapshot = {
                    "entry_price": signal.get("latest_close"),
                    "final_score": signal.get("final_score", 0),
                }

                # Fetched data = current signal values (just written, so should match)
                rd_fetched = {
                    "entry_price": signal.get("latest_close"),
                    "final_score": signal.get("final_score", 0),
                }

                # Portfolio state — fetch open positions + daily P&L
                rd_portfolio = {"open_positions": [], "daily_pnl_pct": 0.0}
                try:
                    from execution.risk import get_account
                    acct = get_account()
                    daily_pnl = acct.get("equity", 0) - acct.get("last_equity", acct.get("equity", 0))
                    equity = acct.get("equity", 1)
                    rd_portfolio["daily_pnl_pct"] = daily_pnl / equity if equity else 0.0
                except Exception:
                    pass
                try:
                    from execution.orders import get_open_positions
                    positions = get_open_positions()
                    rd_portfolio["open_positions"] = [
                        {"ticker": p.get("symbol", p.get("ticker", ""))}
                        for p in (positions or [])
                    ]
                except Exception:
                    pass

                rd_result = run_risk_debate(
                    rd_candidate, rd_snapshot, rd_fetched,
                    portfolio_state=rd_portfolio,
                    risk_config=get_risk_config(),
                )

                signal["risk_debate"] = {
                    "round_count": rd_result.round_count,
                    "aborted": rd_result.aborted,
                    "abort_reason": rd_result.abort_reason,
                    "llm_calls_made": rd_result.llm_calls_made,
                    "final_action": rd_result.final_proposal.action if rd_result.final_proposal else None,
                    "final_sizing": rd_result.final_proposal.sizing if rd_result.final_proposal else None,
                    "post_pass_clamps": rd_result.post_pass.clamps if rd_result.post_pass else [],
                    "post_pass_blocks": rd_result.post_pass.blocks if rd_result.post_pass else [],
                    "post_pass_drops": rd_result.post_pass.drops if rd_result.post_pass else [],
                    "post_pass_reasons": rd_result.post_pass.reasons if rd_result.post_pass else [],
                    "daily_loss_block": rd_result.post_pass.daily_loss_block if rd_result.post_pass else False,
                }

                # If evidence gating aborted → block (zero LLM spend was spent)
                if rd_result.aborted:
                    log.warning(
                        f"[{run_id}] {ticker} BLOCKED by risk debate evidence gating: "
                        f"{rd_result.abort_reason}"
                    )
                    signal["status"] = "blocked_risk_debate"
                    signal["block_reasons"] = [f"risk debate abort: {rd_result.abort_reason}"]
                    col.update_one(
                        {"_id": signal["_id"]},
                        {"$set": {
                            "status": "blocked_risk_debate",
                            "block_reasons": signal["block_reasons"],
                            "risk_debate": signal["risk_debate"],
                        }},
                    )
                    try:
                        from observability.metrics import metric_inc
                        metric_inc("orders_blocked_risk_debate", labels={"ticker": ticker, "reason": "evidence_gate"})
                    except Exception:
                        pass
                    report("risk_blocked", "risk_debate_evidence", signal)
                    return signal

                # If post-pass blocked or dropped the entry → block
                if rd_result.post_pass and (
                    rd_result.post_pass.daily_loss_block
                    or len(rd_result.post_pass.drops) > 0
                    or len(rd_result.post_pass.blocks) > 0
                ):
                    reasons = rd_result.post_pass.blocks + rd_result.post_pass.drops
                    reason_str = "; ".join(reasons) if reasons else "post-pass constraint"
                    log.warning(
                        f"[{run_id}] {ticker} BLOCKED by risk debate post-pass: {reason_str}"
                    )
                    signal["status"] = "blocked_risk_debate"
                    signal["block_reasons"] = [f"risk debate post-pass: {reason_str}"]
                    col.update_one(
                        {"_id": signal["_id"]},
                        {"$set": {
                            "status": "blocked_risk_debate",
                            "block_reasons": signal["block_reasons"],
                            "risk_debate": signal["risk_debate"],
                        }},
                    )
                    try:
                        from observability.metrics import metric_inc
                        metric_inc("orders_blocked_risk_debate", labels={"ticker": ticker, "reason": "post_pass"})
                    except Exception:
                        pass
                    report("risk_blocked", "risk_debate_constraints", signal)
                    return signal

                # If post-pass clamped sizing → record but proceed
                if rd_result.post_pass and rd_result.post_pass.clamps:
                    log.info(
                        f"[{run_id}] {ticker} risk debate post-pass clamps: "
                        f"{rd_result.post_pass.clamps}"
                    )

            except Exception as e:
                log.warning(f"Risk debate unavailable for {ticker}: {type(e).__name__}")
                signal["status"] = "blocked_data"
                col.update_one({"_id": signal["_id"]}, {"$set": {
                    "status": "blocked_data", "block_reasons": ["risk_review_unavailable"]}})
                report("data_unavailable", "risk_review_unavailable", signal)
                return signal

        identity = None
        if workflow is not None:
            identity, entry_block = workflow.reserve_entry(ticker)
            if entry_block:
                signal["status"] = "blocked_entry"
                col.update_one({"_id": signal["_id"]}, {"$set": {
                    "status": "blocked_entry", "block_reasons": [entry_block]}})
                report("entry_blocked", entry_block, signal)
                return signal
            signal["client_order_id"] = identity

        from execution.orders import place_order
        from observability.metrics import metric_inc, metric_observe
        t0 = time.time()
        try:
            order_result = place_order(signal)
        except Exception:
            if identity:
                workflow.settle_entry(identity, {"status": "error"})
            raise
        if identity:
            workflow.settle_entry(identity, order_result)
        latency_ms = (time.time() - t0) * 1000
        metric_observe("order_placement_latency_ms", latency_ms)
        status = order_result.get("status")
        signal["status"] = status or "error"
        metric_inc("orders_attempted", labels={"status": status or "unknown"})

        # Update signal with status + debate + context. Done in one update so
        # downstream queries (review/audit) see all fields atomically.
        update_fields = {"status": status if status == "submitted" else (status or "ready")}
        if "debate" in signal:
            update_fields["debate"] = signal["debate"]
        if "debate_downgrade" in signal:
            update_fields["debate_downgrade"] = signal["debate_downgrade"]
        if market_context:
            update_fields["market_context"] = {
                "macro_regime": market_context.get("macro_regime", "UNKNOWN"),
                "macro_score": market_context.get("macro_score", 0.0),
                "cross_asset_risk": market_context.get("cross_asset_regime", {}).get("risk_regime", "UNKNOWN"),
                "cross_asset_dollar": market_context.get("cross_asset_regime", {}).get("dollar_regime", "UNKNOWN"),
                "cross_asset_curve": market_context.get("cross_asset_regime", {}).get("yield_curve_signal", "UNKNOWN"),
            }
        col.update_one(
            {"_id": signal["_id"]},
            {"$set": update_fields},
        )
        
        if status == "submitted":
            log.info(f"[{run_id}] {ticker} order submitted — id={order_result.get('order_id','')}")
        elif status == "blocked":
            log.warning(f"[{run_id}] {ticker} order blocked: {order_result.get('reasons')}")
        else:
            log.error(f"[{run_id}] {ticker} order failed: {order_result}")
        report("submitted" if status == "submitted" else
               "risk_blocked" if status == "blocked" else
               "deduplicated" if status == "skipped" else "error",
               "broker_accepted" if status == "submitted" else
               "order_" + str(status or "unknown"), signal)
    else:
        # SELL/STRONG_SELL: close an existing position (long-only book — sells
        # never open shorts). Enabled 2026-08-13 — previously every sell signal
        # was skipped, so losers rode to -12% auto-exit and winners could only
        # exit via the static bracket TP.
        try:
            from execution.orders import place_sell_order
            sell_result = place_sell_order(signal)
            status = sell_result.get("status")
            signal["status"] = status or "error"
            col.update_one(
                {"_id": signal["_id"]},
                {"$set": {"status": status if status in ("submitted", "skipped") else (status or "ready")}},
            )
            if status == "submitted":
                log.info(f"[{run_id}] {ticker} SELL submitted — id={sell_result.get('order_id','')}")
            elif status == "skipped":
                log.info(f"[{run_id}] {ticker} SELL skipped: {sell_result.get('reasons')}")
            else:
                log.error(f"[{run_id}] {ticker} SELL failed: {sell_result}")
            report("submitted" if status == "submitted" else
                   "exit_blocked" if status in ("skipped", "blocked") else "error",
                   "sell_" + str(status or "unknown"), signal)
        except Exception as e:
            log.error(f"[{run_id}] {ticker} SELL execution error: {e}", exc_info=True)
            col.update_one({"_id": signal["_id"]}, {"$set": {"status": "error", "error": str(e)}})
            signal["status"] = "error"
            report("error", "sell_execution_error", signal)

    return signal


def _build_calibration_context(
    candidates: list[dict],
    held_set: set[str],
    run_id: str,
) -> dict | None:
    """Pre-compute raw scores, rank-transform cross-sectionally, load calibration
    artifact. Returns cal_ctx dict for process_candidate, or None on failure.

    Only called when CALIBRATION_MODE=on. Does a pre-pass to compute raw
    fund/news/tech scores for all candidates (mirroring process_candidate's
    skip logic), then rank-transforms them cross-sectionally so no single
    outlier factor can dominate the composite.
    """
    try:
        from signals.calibration import rank_transform, load_artifact, LEGACY_WEIGHTS, DEFAULT_PWIN_THRESHOLDS
    except ImportError:
        log.warning(f"[{run_id}] calibration module import failed — falling back to legacy blend")
        return None

    # Pre-compute raw scores for all candidates (same skip logic as process_candidate)
    raw: dict[str, dict] = {}
    for c in candidates:
        ticker = c["ticker"]
        fund_score = c.get("fundamental_score", 0.0)
        tech_result = calc_technical_score(ticker)
        if tech_result.get("error"):
            continue  # skip candidates with tech errors (process_candidate will too)
        tech_score = tech_result.get("score", 0.0)
        held = ticker in held_set
        pre_score = (tech_score * WEIGHT_TECH) + (fund_score * WEIGHT_FUND)
        if not held and pre_score < -0.20:
            news_result = {"score": 0.0, "article_count": 0, "skipped": True, "source": "skipped"}
            news_score = 0.0
        else:
            news_result = get_news_score(ticker)
            news_score = news_result.get("score", 0.0)
        raw[ticker] = {
            "fund": fund_score, "tech": tech_score, "news": news_score,
            "tech_result": tech_result, "news_result": news_result,
        }

    if len(raw) < 2:
        log.info(f"[{run_id}] calibration: <2 candidates with valid scores — skipping rank-transform")
        return None

    # Rank-transform cross-sectionally
    tickers = list(raw.keys())
    factor_scores = {
        "fund": [raw[t]["fund"] for t in tickers],
        "news": [raw[t]["news"] for t in tickers],
        "tech": [raw[t]["tech"] for t in tickers],
    }
    rt = rank_transform(factor_scores)
    rank_transformed = {
        tickers[i]: {
            "fund": rt["fund"][i],
            "news": rt["news"][i],
            "tech": rt["tech"][i],
        }
        for i in range(len(tickers))
    }

    # Load calibration artifact (weights, Platt params, P(win) thresholds)
    artifact = load_artifact()
    if artifact is None:
        log.warning(f"[{run_id}] calibration: no artifact found — using legacy weights + uncalibrated thresholds")
        artifact = {
            "method": "uncalibrated",
            "weights": dict(LEGACY_WEIGHTS),
            "thresholds": dict(DEFAULT_PWIN_THRESHOLDS),
            "calibrated": False,
            "a": 0.0, "b": 0.0,
        }

    method = artifact.get("method", "uncalibrated")
    if artifact.get("skip_code"):
        log.info(f"[{run_id}] calibration: cold start ({artifact['skip_code']}) — uncalibrated thresholds used")
    else:
        log.info(
            f"[{run_id}] calibration: method={method}, n_labels={artifact.get('n_labels', 0)}, "
            f"weights={artifact.get('weights', {})}, thresholds (P(win))={artifact.get('thresholds', {})}"
        )

    return {
        "precomputed": raw,
        "rank_transformed": rank_transformed,
        "weights": artifact.get("weights", dict(LEGACY_WEIGHTS)),
        "platt_params": {"a": artifact.get("a", 0.0), "b": artifact.get("b", 0.0)},
        "thresholds": artifact.get("thresholds", dict(DEFAULT_PWIN_THRESHOLDS)),
        "fit": artifact,
    }


def run_signal_pass(top_n: int = 20, entry_block: str | None = None):
    """One resumable exchange-session pass; never overlap entry writers."""
    from signals.workflow import WorkflowRun
    now = datetime.now(timezone.utc)
    run_id = now.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    workflow = WorkflowRun(run_id, get_collection, now,
                           clock=lambda: datetime.now(timezone.utc))
    if entry_block:
        workflow.entry_block = entry_block
        workflow.issues.append(entry_block)
    force = os.getenv("SKIP_IDEMPOTENCY", "").lower() in ("1", "true", "yes")
    if not workflow.acquire(force=force):
        log.info("Signal pass skipped: session already completed or active")
        return []
    signals = []
    try:
        _run_signal_pass(top_n, workflow, signals)
    except Exception as exc:
        workflow.issues.append("run_failed:" + type(exc).__name__)
        workflow.finish(signals, failed=True)
        raise
    state = workflow.finish(signals, getattr(workflow, "market_context", None))
    if state != "completed":
        raise RuntimeError("Signal pass incomplete; see run_logs issues and fm_funnel")
    return signals


def _run_signal_pass(top_n, workflow, signals):
    """
    Pull top N candidates from MongoDB and run signal pipeline.
    Skips stocks with sudden_death flag.
    """
    import os

    run_id = workflow.run_id
    t_start = time.monotonic()

    # ── Decision Journal Phase B: resolve pending entries (architecture C3) ──
    # Resolves prior pending decisions with realized return + alpha + lesson.
    # Zero LLM cost when no pending entries exist (cold start clean no-op).
    # Gated by FM_DECISION_JOURNAL flag — no-op when off.
    if FM_DECISION_JOURNAL:
        try:
            from ai.decision_journal import resolve_pending_entries
            log.info(f"[{run_id}] Decision Journal Phase B: resolving pending entries...")
            dj_summary = resolve_pending_entries()
            log.info(
                f"[{run_id}] Decision Journal Phase B: "
                f"resolved={dj_summary['resolved']}, deferred={dj_summary['deferred']}, "
                f"skipped={dj_summary['skipped']}, errors={dj_summary['errors']}"
            )
        except Exception as e:
            log.warning(f"[{run_id}] Decision Journal Phase B failed (non-fatal): {e}")

    log.info(f"=== Signal pass started run_id={run_id} top_n={top_n} ===")
    log.info(f"Weights: news={WEIGHT_NEWS} tech={WEIGHT_TECH} fund={WEIGHT_FUND}")

    # Fetch market context (macro regime + cross-asset) once per signal pass.
    # Cached internally by the macro + cross_asset modules (24h for FRED, 60m for yfinance).
    # Failure is non-fatal — debate will fall back to UNKNOWN / NEUTRAL.
    market_context = None
    try:
        from signals.agents.debate import _get_market_context
        market_context = _get_market_context()
        macro = market_context.get("macro_regime", "UNKNOWN")
        ca_r = market_context.get("cross_asset_regime", {})
        log.info(
            f"Market context: macro={macro} cross_asset_risk={ca_r.get('risk_regime','?')} "
            f"dollar={ca_r.get('dollar_regime','?')} curve={ca_r.get('yield_curve_signal','?')}"
        )
    except Exception as e:
        log.warning(f"Market context fetch failed (non-fatal, debate will use UNKNOWN): {e}")
        workflow.issues.append("market_context_unavailable")
        workflow.entry_block = "market_context_unavailable"
    workflow.market_context = market_context
    if not market_context or market_context.get("macro_regime", "UNKNOWN") == "UNKNOWN":
        workflow.entry_block = "market_context_unavailable"
        workflow.issues.append("market_context_unavailable")

    # Confirm the actual exchange session; never approximate holidays/DST.
    try:
        from execution.core_sleeve import fetch_exchange_sessions
        sessions = fetch_exchange_sessions(datetime.now(timezone.utc), lookback_days=7)
        if workflow.session not in {s["date"] for s in sessions}:
            workflow.entry_block = "market_closed"
    except Exception:
        workflow.entry_block = "calendar_unavailable"
        workflow.issues.append("calendar_unavailable")

    # Auto-exit: scan for stop-loss violations before generating new signals
    try:
        from execution.orders import auto_exit_stop_violations
        exits = auto_exit_stop_violations()
        if exits:
            log.warning(f"[{run_id}] Auto-exit triggered for {len(exits)} positions: {[e['ticker'] for e in exits]}")
    except Exception as e:
        log.warning(f"[{run_id}] Auto-exit scan failed: {e}")
        workflow.issues.append("protective_exit_scan_failed")
        workflow.entry_block = "protective_exit_scan_failed"

    # Order lifecycle sync: reconcile stale Mongo order docs with Alpaca and
    # re-price unfilled limit entries before placing today's new orders, so
    # sizing/risk checks see the true book and yesterday's stale limits don't
    # linger. Non-fatal — a failure here must never block the signal pass.
    try:
        from execution.orders import sync_orders
        sync_result = sync_orders()
        if sync_result.get("errors") or sync_result.get("broker_only_open"):
            workflow.issues.append("order_reconciliation_incomplete")
            workflow.entry_block = "order_reconciliation_incomplete"
    except Exception as e:
        log.warning(f"[{run_id}] Order sync failed (non-fatal): {e}")
        workflow.issues.append("order_reconciliation_unavailable")
        workflow.entry_block = "order_reconciliation_unavailable"

    # Import fills from other trade paths (adaptive-trading skill, ai-team,
    # manual) into `orders` so the rebuy cooldown + dashboard see the full book.
    try:
        from execution.orders import import_alpaca_orders
        import_alpaca_orders()
    except Exception as e:
        log.warning(f"[{run_id}] Order import failed (non-fatal): {e}")
        workflow.issues.append("order_import_unavailable")
        workflow.entry_block = "order_import_unavailable"

    try:
        workflow.reconcile_entries(get_trading_client())
    except Exception:
        workflow.entry_block = "entry_reconciliation_unavailable"
        workflow.issues.append("entry_reconciliation_unavailable")

    # FM v2 core sleeve (architecture §2a): daily SPY core rebalance, entirely
    # behind CORE_SLEEVE_ENABLED (default off → run_core_pass is a no-op).
    # Non-fatal by design — a core failure must never break the satellite pass.
    try:
        from execution.core_sleeve import run_core_pass
        core_result = run_core_pass() if not workflow.entry_block else {"status": "blocked"}
        if core_result.get("status") != "disabled":
            log.info(f"[{run_id}] Core sleeve pass: {core_result}")
    except Exception as e:
        log.warning(f"[{run_id}] Core sleeve pass failed (non-fatal): {e}")
        workflow.issues.append("core_pass_failed")

    # Trailing profit stops: lock in gains on winners before new entries.
    try:
        from execution.orders import trail_profit_stops
        trails = trail_profit_stops()
        if trails:
            log.warning(f"[{run_id}] Trailing-stop exits: {[t.get('ticker') for t in trails]}")
    except Exception as e:
        log.warning(f"[{run_id}] Trailing stop scan failed (non-fatal): {e}")
        workflow.issues.append("trailing_stop_scan_failed")
        workflow.entry_block = "trailing_stop_scan_failed"

    # Auto hedge: SPY-short sized to book beta on bad regimes (HEDGE_ENABLED).
    try:
        from execution.orders import maintain_hedge
        hedge = maintain_hedge() if not workflow.entry_block else {"status": "blocked"}
        if hedge.get("status") not in ("noop", "disabled"):
            log.warning(f"[{run_id}] Hedge: {hedge}")
    except Exception as e:
        log.warning(f"[{run_id}] Hedge maintenance failed (non-fatal): {e}")
        workflow.issues.append("hedge_maintenance_failed")

    col_candidates = get_collection("candidates")
    candidates = list(
        col_candidates.find({"sudden_death": {"$ne": True}, "eligible": {"$ne": False}})
        .sort("raw_score", -1)
        .limit(top_n)
    )

    log.info(f"[{run_id}] Loaded {len(candidates)} candidates from MongoDB")

    # Held tickers stay IN the pool (marked held) so they can still generate
    # SELL signals — with real (free yfinance) news scores — and never re-BUY.
    # Previously held tickers were dropped entirely, which made sell-side
    # impossible and let deteriorating positions ride to the -12% auto-exit.
    held_set: set[str] = set()
    try:
        tracked_symbols = _fm_tracked_symbols(strict=True)
        positions = get_trading_client().get_all_positions()
        held_set = {
            str(p.symbol).upper()
            for p in positions
            if str(getattr(p, "symbol", "")).upper() in tracked_symbols
        }
        if held_set:
            log.info(f"[{run_id}] FM-tracked held tickers (re-evaluated for SELL only): {sorted(held_set)}")
        elif not tracked_symbols:
            log.info(f"[{run_id}] No FM-tracked positions available — held set empty")
    except Exception as e:
        log.warning(f"[{run_id}] Failed to fetch held positions: {e}")
        workflow.issues.append("holdings_unavailable")
        workflow.entry_block = "holdings_unavailable"

    from signals.workflow import candidate_pools
    held_candidates, candidates = candidate_pools(
        candidates, held_set, lambda ticker: col_candidates.find_one({"ticker": ticker}))

    # TSFA Guard: 30-day cooldown after stop-loss sell — no rebuy of recently sold tickers
    try:
        col_orders = get_collection("orders")
        thirty_days_ago = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
        sold_tickers = list(col_orders.distinct("ticker", {
            "side": "sell",
            "createdAt": {"$gte": thirty_days_ago},
        }))
        recently_sold = set(sold_tickers)
        if recently_sold:
            before = len(candidates)
            for c in candidates:
                if c["ticker"] in recently_sold:
                    workflow.record(c["ticker"], "screened_out", "sell_cooldown")
            candidates = [c for c in candidates if c["ticker"] not in recently_sold]
            excluded_count = before - len(candidates)
            if excluded_count > 0:
                log.info(
                    f"[{run_id}] TSFA guard: excluded {excluded_count} recently-sold "
                    f"tickers (30d cooldown): {sorted(recently_sold)}"
                )
    except Exception as e:
        log.warning(f"[{run_id}] Cooldown filter failed (non-fatal): {e}")
        workflow.entry_block = "cooldown_unavailable"
        workflow.issues.append("cooldown_unavailable")

    # Order-Memory Guard: cooldown after cancelled/expired buy order (prevents refill loops)
    ORDER_MEMORY_DAYS = int(os.getenv("ORDER_MEMORY_DAYS", "14"))
    ORDER_MEMORY_FILTER = os.getenv("ORDER_MEMORY_FILTER", "1").lower() in ("1", "true", "yes")
    if ORDER_MEMORY_FILTER:
        try:
            col_orders = get_collection("orders")
            memory_window = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=ORDER_MEMORY_DAYS)
            cancelled_docs = list(col_orders.find({
                "side": "buy",
                "createdAt": {"$gte": memory_window},
                "$or": [
                    {"status": {"$in": ["canceled", "cancelled", "expired"]}},
                    {"alpaca_status": {"$in": ["OrderStatus.CANCELED", "canceled", "cancelled", "expired", "OrderStatus.EXPIRED"]}},
                ],
            }, {"ticker": 1, "cancel_reason": 1}))

            cancelled_tickers = {
                d["ticker"] for d in cancelled_docs
                if d.get("ticker") and d.get("cancel_reason") not in ("reprice_exhausted", "alpaca_not_found")
            }
            if cancelled_tickers:
                before = len(candidates)
                for c in candidates:
                    if c["ticker"] in cancelled_tickers:
                        workflow.record(c["ticker"], "screened_out", "order_cooldown")
                candidates = [c for c in candidates if c["ticker"] not in cancelled_tickers]
                excluded_count = before - len(candidates)
                if excluded_count > 0:
                    log.info(
                        f"[{run_id}] Order-memory guard: excluded {excluded_count} recently-cancelled "
                        f"tickers ({ORDER_MEMORY_DAYS}d cooldown): {sorted(cancelled_tickers)}"
                    )
        except Exception as e:
            log.warning(f"[{run_id}] Order-memory filter failed (non-fatal): {e}")
            workflow.entry_block = "order_memory_unavailable"
            workflow.issues.append("order_memory_unavailable")

    workflow.max_buys = max(0, int(os.getenv("MAX_BUYS_PER_DAY", "2")))
    candidates = held_candidates + candidates

    # Regime adjustment: risk-on markets get a lower buy bar (0.25) and market
    # orders for strong scores — so the book deploys into rallies.
    risk_on = False
    if market_context:
        ca = market_context.get("cross_asset_regime", {})
        macro = market_context.get("macro_regime", "UNKNOWN")
        risk_on = ca.get("risk_regime") == "RISK_ON" or (macro == "EXPANSION" and ca.get("risk_regime") != "RISK_OFF")
        if risk_on:
            log.info(f"[{run_id}] Risk-on regime detected (macro={macro}, cross_asset={ca.get('risk_regime')}) — lowered buy bar")

    # REGIME_TREND_GATE: absolute-momentum market filter (SPY vs 40w SMA).
    # Blocks NEW buys when the index is below its long trend; sells/exits stay
    # live. Computed from bars — point-in-time safe in backtests.
    trend_allowed, trend_detail = spy_trend_gate()
    if REGIME_TREND_GATE:
        if trend_allowed:
            log.info(f"[{run_id}] Trend gate OPEN — {trend_detail}")
        else:
            log.warning(f"[{run_id}] Trend gate CLOSED — new buys blocked ({trend_detail})")
    gate_state = {"trend_allowed": trend_allowed, "trend_detail": trend_detail}

    # ── CALIBRATION_MODE=on: pre-compute raw scores, rank-transform, build cal_ctx ──
    cal_ctx = None
    if CALIBRATION_MODE:
        cal_ctx = _build_calibration_context(candidates, held_set, run_id)

    for c in candidates:
        held = c["ticker"] in held_set
        workflow.heartbeat()
        try:
            if c.get("fundamental_score") is None:
                workflow.record(c["ticker"], "data_unavailable",
                                "missing_fundamentals", held=held)
                continue
            if not held:
                updated = c.get("updatedAt")
                if isinstance(updated, datetime) and updated.tzinfo is None:
                    updated = updated.replace(tzinfo=timezone.utc)
                if not isinstance(updated, datetime) or updated < workflow.started_at - timedelta(days=7):
                    workflow.record(c["ticker"], "data_unavailable", "stale_candidate")
                    continue
                if workflow.entry_block:
                    workflow.record(c["ticker"], "entry_blocked", workflow.entry_block)
                    continue
                if workflow.entry_usage() >= workflow.max_buys:
                    workflow.record(c["ticker"], "entry_blocked", "daily_entry_limit")
                    continue
            sig = process_candidate(c, run_id, market_context=market_context, risk_on=risk_on,
                                    held=held, trend_gate=gate_state,
                                    cal_ctx=cal_ctx, workflow=workflow)
            if sig:
                signals.append(sig)
        except Exception as e:
            ticker = c.get("ticker", "?")
            log.error(f"[{run_id}] Unhandled error processing {ticker}: {e}", exc_info=True)
            workflow.record(ticker, "error", "candidate_processing_failed", held=held)

    elapsed = time.monotonic() - t_start

    log.info(
        f"=== Signal pass complete run_id={run_id} — "
        f"signals={len(signals)}, elapsed={elapsed:.1f}s ==="
    )

    # WorkflowRun persists each disposition and finalizes the run atomically
    # with its session lease. Legacy summaries never represent partial runs.

    # Log portfolio snapshot for risk metrics (Sharpe, VaR, correlation tracking)
    try:
        log_portfolio_snapshot()
    except Exception as e:
        log.debug(f"Risk snapshot logging failed (non-fatal): {e}")

    return signals


def _persist_run_summary(run_id: str, candidates: list, signals: list, elapsed: float, market_context: dict | None = None):
    """Write a run-level summary doc to MongoDB for auditing and improvement.

    Includes the macro regime + cross-asset snapshot at run time so we can
    post-hoc analyze which market conditions produced which signals.
    """
    col = get_collection("run_logs")
    decisions = {}
    for sig in signals:
        d = sig.get("decision", "UNKNOWN")
        decisions[d] = decisions.get(d, 0) + 1

    doc = {
        "run_id": run_id,
        "status": "completed",
        "candidates_processed": len(candidates),
        "signals_generated": len(signals),
        "decisions": decisions,
        "signal_tickers": [s["ticker"] for s in signals],
        "elapsed_seconds": round(elapsed, 2),
        "createdAt": datetime.now(timezone.utc),
    }
    # Attach market context for post-hoc analysis (lightweight — just the regimes)
    if market_context:
        doc["market_context"] = {
            "macro_regime": market_context.get("macro_regime", "UNKNOWN"),
            "macro_score": market_context.get("macro_score", 0.0),
            "cross_asset_risk": market_context.get("cross_asset_regime", {}).get("risk_regime", "UNKNOWN"),
            "cross_asset_dollar": market_context.get("cross_asset_regime", {}).get("dollar_regime", "UNKNOWN"),
            "cross_asset_curve": market_context.get("cross_asset_regime", {}).get("yield_curve_signal", "UNKNOWN"),
        }
    col.insert_one(doc)
    log.debug(f"Run summary persisted: run_id={run_id}")
