---
title: Second-Stage Risk Debate + Hard-Constraint Enforcer
date_modified: 2026-08-21
tags: [fm, risk-debate, constraints, llm, architecture-c4]
status: active
related: [llm-io-ladder-2026-08-21, decision-journal-2026-08-21, signal-calibration-2026-08-21]
---

# Second-Stage Risk Debate + Hard-Constraint Enforcer (architecture C4)

## What

Implements the second-stage risk debate + deterministic hard-constraint enforcer
per architecture C4:

- **3-way risk debate**: after the persona debate (C3) produces a candidate trade,
  a 1-round, count-terminated aggressive/conservative/neutral debate attacks the
  *concrete* proposal. No LLM judge — deterministic synthesis (majority vote on
  action, median sizing, neutral entry/stop).
- **Typed output with nullish coercion**: the debate produces typed
  `TraderProposal` objects (action/entry/stop/sizing). Fields arriving as
  `"N/A"`, `null`, `"-"`, or missing are coerced to typed defaults (action→HOLD,
  entry/stop/sizing→None, confidence→0.5). The object the post-pass receives is
  never schema-invalid.
- **Deterministic post-pass**: enforces hard constraints the LLM cannot exceed:
  - Per-name cap (`MAX_POSITION_PCT`): oversized proposals are clamped (auto-reduce),
    not rejected. A 2× cap fixture is clamped to exactly the cap.
  - Max positions (`MAX_OPEN_POSITIONS`): at max → new entry dropped with reason;
    adding to existing position still allowed.
  - Min size (`MIN_POSITION_PCT`): below min → auto-raised to min; zero/negative →
    rejected with reason.
  - Daily loss limit (`DAILY_LOSS_LIMIT`): at/beyond limit → new entries blocked;
    CLOSE actions still pass (matching system-B semantics).
  - Closes-before-opens ordering: all CLOSE operations ordered before BUY/SELL.
- **Evidence gating**: before any LLM call, deterministic snapshot inputs are
  verified against fetched data. On mismatch → abort to fallback with ZERO LLM
  spend (the LLM caller is never invoked).

## Files

- `ai/risk_debate.py` (NEW): `TraderProposal`, `RiskDebateResult`, `TradeAction`,
  `PostPassResult` dataclasses; `coerce_proposal()`, `verify_snapshot()`,
  `run_risk_debate()`, `enforce_constraints()`, `enforce_plan()`,
  `order_closes_before_opens()`, `get_risk_config()`, `_synthesize_final()`,
  `_fallback_proposals()`, `RISK_DEBATE_SCHEMA`.
- `signals/engine.py`: `FM_RISK_DEBATE_FLAG` (reads `FM_RISK_DEBATE` env). Risk
  debate integration in `process_candidate()` after persona debate + thesis
  overlay, before `place_order()`. Blocks on evidence-gate abort or post-pass
  drop/block; records clamp info; stores `signal["risk_debate"]` for audit.
- `tests/test_risk_debate.py` (NEW): 54 tests covering VAL-FM-012..016, 023, 024.

## Feature Flag

`FM_RISK_DEBATE` (default OFF = zero behavior change).
Rollback: `FM_RISK_DEBATE=off` (or unset).

When OFF, the risk debate integration is completely skipped — the engine
proceeds from persona debate → thesis overlay → place_order exactly as before.

## Integration

The risk debate runs in `process_candidate()` only when:
1. `FM_RISK_DEBATE=on`
2. The signal passed the persona debate veto (consensus ≥ BUY, confidence ≥ min)
3. The signal passed the thesis-tracker sell overlay

It then:
1. Builds a candidate trade from the signal (ticker, action, entry_price, score, ATR)
2. Builds a snapshot from deterministic signal inputs
3. Verifies snapshot vs fetched data (evidence gating)
4. On mismatch → blocks with `SNAPSHOT_MISMATCH` reason, zero LLM spend
5. Runs 3-way debate via `ai/llm_io.py` structured-output ladder
6. Synthesizes final proposal (majority action, median sizing, neutral entry/stop)
7. Runs deterministic post-pass (caps, max positions, min size, daily loss limit)
8. On post-pass drop/block → blocks signal with reason
9. On post-pass clamp → records clamp, proceeds with order

## Risk Config (from .env)

| Env Var | Default | Usage |
|---|---|---|
| `MAX_POSITION_PCT` | 8.0 (→0.08) | Per-name position cap |
| `RISK_PER_TRADE` | 0.05 | Default sizing when None |
| `DAILY_LOSS_LIMIT` | 0.05 | Block new entries at/beyond this daily loss |
| `MAX_PORTFOLIO_HEAT` | 0.18 | (available for future use) |
| `MAX_OPEN_POSITIONS` | 10 | Max concurrent positions |
| `MIN_POSITION_PCT` | 1.0 (→0.01) | Minimum position size |

## LLM Usage

- Agent ID: `risk_debate`
- Uses `ai/llm_io.py` structured-output ladder (architecture C2, fm-llm-io-ladder)
- Schema: `RISK_DEBATE_SCHEMA` (3 personas × action/entry/stop/sizing/confidence/reasoning)
- Evidence gating ensures zero LLM spend on snapshot mismatch
- Fallback to deterministic proposals when LLM unavailable or response unparseable

## Tests

54 tests in `tests/test_risk_debate.py`:
- `TestRiskDebateTypedProposal` (10): VAL-FM-012 — typed proposals, nullish coercion,
  round count fixed at 1, LLM unavailable fallback, garbage response fallback
- `TestPostPassClampOversized` (6): VAL-FM-013 — 2× cap clamped, 10× cap clamped,
  NaN clamped, determinism, no raw oversized size leaks
- `TestClosesBeforeOpens` (6): VAL-FM-014 — mixed plan ordering, all-close/all-open
  unchanged, empty plan, enforce_plan ordering, quantity pairing preserved
- `TestDailyLossLimit` (6): VAL-FM-015 — at/beyond limit blocks entries, closes
  still pass, below limit doesn't block, distinct reason code
- `TestEvidenceGating` (7): VAL-FM-023 — matching snapshot proceeds, mismatch
  aborts with zero LLM spend, missing key aborts, abort reason recorded
- `TestMaxPositionsAndMinSize` (10): VAL-FM-024 — at max drops, existing ticker
  allowed, below max allowed, determinism, below min auto-raised, zero rejected
- `TestRiskDebateIntegration` (11): end-to-end pipeline tests
- `TestSuiteCompleteness` (1): meta-test for VAL-FM-016

Full suite: 345 passed, 1 skipped (no regressions).
