---
title: FM LLM decision gate (mode B) — shadow-ready, promotion allowed
date_modified: 2026-12-11
tags: [fund-manager, llm-decision, shadow, signals-engine]
status: active
related: [signal-calibration-2026-08-21, mirofish-tilt-and-jev-2026-11-07, llm-io-ladder-2026-08-21]
---

# FM LLM decision gate (2026-12-11)

`FM_LLM_DECISION` in `signals/engine.py` (one early `run_debate()` per candidate reaching the decision point):

- `off` — legacy score gate decides (`0.50·fund+0.20·news+0.30·tech`, `get_decision` bars 0.35/0.70, 0.25/0.60 risk-on); buy-side debate veto as before. Bit-identical behavior.
- `shadow` — LLM verdict logged (`llm_decision` on signal doc + `fm_funnel` rows via `WorkflowRun.record`), legacy decides; early verdict reused as the buy veto (no second LLM call); LLM outage keeps today's fail-closed buy (`blocked_data`).
- `gate` (mode B, operator-chosen 2026-12-11) — LLM consensus decides via pure `map_llm_decision()`: HOLD→BUY promotion allowed, BUY→HOLD demotion allowed, SELL only on held names (long-only), buys never re-buy held, confidence below `FM_LLM_MIN_CONF` (default = `DEBATE_MIN_CONF` 0.65) abstains. LLM `STRONG_BUY` → market order, plain/promoted BUY → limit. ANY LLM failure/invalid output → fallback to legacy score decision for that candidate (no veto on top; note this intentionally differs from today's fail-closed outage buy block).
- Deterministic in every mode: liquidity/news-abstain/social-block screens (run before the LLM call, zero spend on abstain), thesis overlay, trend/rank/earnings gates (now keyed on decision side), cooldowns, `MAX_BUYS_PER_DAY`, dedup, sizing/circuit breakers in `execution/orders.py`, protective exits. LLM never supplies qty/price.
- Held sell evaluations pass a position snapshot (entry/qty/unrealized) into the debate prompt (`signal["position"]` → POSITION block).

Activation: **gate is the code default** (operator directive 2026-12-11, shadow evaluation skipped by operator choice) — unset/invalid `FM_LLM_DECISION` → `gate`; explicit `shadow` logs only, `off` restores legacy. No .env change needed (agent tools are credential-blocked on .env regardless). Monitor `llm_decision` attribution on live signals; rollback = `FM_LLM_DECISION=off|shadow` in .env.

Tests: `tests/test_llm_decision_gate.py` (mapper clamps, promotion/demotion, fallback, held-sell, shadow equivalence/fail-closed, off-mode no attribution, news hard-block). Full suite 2026-12-11: 1012 passed, 4 skipped.

Adjacent latent bug (not fixed, out of scope): `execution/orders.py` has no `get_open_positions` — the FM_RISK_DEBATE portfolio fetch in `engine.py` imports it inside a swallow-all try, so risk-debate portfolio state is silently empty.
