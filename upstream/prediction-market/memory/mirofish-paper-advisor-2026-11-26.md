---
title: Polymarket MiroFish paper advisor — 2026-11-26
date_modified: 2026-11-26
tags: [polymarket, mirofish, paper-trading, advisor, shadow, risk]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, mirror-shadow-lane-2026-10-26]
---

# MiroFish paper advisor

User approved MiroFish as a real decision input for all paper systems. Polymarket
previously had no MiroFish producer or consumer; its legacy predictor is disabled
and is not read by the engine.

## Contract and consumer

- Producer: `scripts/mirofish_polymarket.py`, one combined BTC+ETH MiroFish run
  every 4 hours (3 profiles from deterministic entity scaffolding, 1 LLM crowd
  round, headless sidecar API, 20-minute deadline).
- Artifact: immutable `polymarket-mirofish/v1` with 4h horizon, seed SHA-256,
  simulation progress, per-asset P(Up)/confidence, and expiry.
- Transport: host → public engine `POST /api/engine/advisor/artifact`, bearer
  token from the `polymarket-advisor` Kubernetes Secret. All non-local requests
  force the Hong Kong egress proxy.
- Storage: additive `engine_advisor_artifacts` SQLite table; boot-only load,
  no DB/network work in the strategy tick.
- Consumer: `engine/advisor.py` + `StrategyEngine._microbet_leg`. Only paper
  directional micro-bets read it. Maker quotes, complete-set arbs, risk fairs,
  trims, and the live executor never do.
- Bound: ±3¢ P(Up), confidence ≥0.2, max age 4.5h, hard expiry 4h. The blend
  also scales by confidence, so the current 0.25/0.30 forecasts can move fair
  value by less than 1¢. It may add, suppress, flip, or downsize a taker
  decision, but never upsize or go below the 5-share floor.
- Modes: `off`, `shadow`, `apply`. Effective mode is forced `off` when either
  live-trading flag is truthy. Live pilot remains halted and unchanged.

## Operations

- Producer kill: `PM_MIROFISH_ENABLED=0`.
- Consumer kill: `ENGINE_MIROFISH_MODE=off`.
- Secret: `polymarket-advisor/token` in namespace `trading`; host copy is the
  `polymarket-advisor-token` vault entry. Never logged or committed.
- Schedule: ai-manager `cron_95m5aywlmwxyuhae`, `0 */4 * * *`.
- Watchdog: `scripts/mirofish-slot-watchdog.py` checks current-slot posted
  artifacts and retries one missed start.
- Profile generation uses deterministic entity scaffolding (`use_llm_for_profiles=
  false`). LLM-generated 2000-word personas timed out the first live attempt;
  the crowd round itself remains a real MiroFish simulation.
- Final probabilities always come from a strict `/api/report/chat` JSON call;
  free-form report markdown is never parsed as a decision artifact.

## Rollout

Deployed `v4.53-mirofish` in shadow mode, then activated apply after a real
artifact. Final digest `sha256:2636bd4888bdb9bacc4aa4af8ed3b2f4f59c45e630b27cd5a09850244c1ebb62`.
The final planned rollout started 20:57:27Z and the new pod was ready at
20:58:29Z (pod start 20:57:33Z, ~6s gap); new Gate-1 anchor
2026-11-26T20:57:33Z. Advisor status shows effective_mode=apply, latest ACTIVE,
loaded=1, active/decisions=12. Live flags remain false and live fills stay at
114. The live tape carries `mirofish_advisor` events with run/seed provenance and
baseline-vs-adjusted edge/size attribution. No real-money gate is changed.
