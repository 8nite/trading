---
date_modified: 2026-11-12
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 12 (morning)

Background KB refresh, no transcript (session ses_e30cb2cc0ffeZr3wfstDbBWCHy ended without one).
One new durable finding distilled from `[[ai-team/2026-11-12-morning]]` (landed 08:03 EST,
after the 11-12-nightly refresh); routine run-clean verified already-covered.

## NEW (durable): credential exposure via `cat algo-trading/.env` — rotate required

- During the 11-12 morning run the agent ran `cat` on `algo-trading/.env` to locate
  `MONGO_URI`, printing `ALPACA_API_KEY`/`SECRET` + Mongo password into tool output
  (persists in `opencode.db`, sent to LLM provider). Per secure-credentials §8.5 this
  counts as exposure even though the keys are paper-only.
- Required (not done — outside KB-refresh scope): **rotate the Alpaca paper key and the
  `algo_trading` Mongo password**, then confirm no live process still uses the old values.
- Prevention (durable rule for all future brief/cron agents): never `cat`/read-tool a
  secret file standalone; prefer `set -a; . .env` sourcing (no stdout) or env-var
  indirection. No secret values are recorded in this note — fact of exposure only.
- Related: [[algo-trading-fixes-2026-10-13]] (covers `.env` override semantics, not the
  exposure rule — no duplicate).

## Verified already-covered (dedup, no new note)

- Morning run-clean (exit 0, 31s, drawdown 1.31% → 1.12%, VIX 18.3, Mongo==Alpaca,
  broker-only SPY −2 short unchanged, SIP-403/yfinance-fallback pattern, no-signals
  ×10d, concentration + staleness carries): same shape as
  [[graphify-memory-update-2026-11-11-morning]] — routine, no new lesson.
- `signals`/`risk_snapshots`/`metrics_snapshots` staleness (live state in
  `run_logs`/`fm_decisions`/`sleeve_attribution`): noted for future cleanup, no action.

## Inline semantic extraction (host-agent, no-key flow)

- Entities: {Nov12-morning-run-clean, dotenv-cat-exposure-incident, key-rotation-required,
  source-dont-cat-dotenv-rule, SPY-broker-only-persists, no-signals-10d-carry}
- Edges: exposure-incident → requires → key-rotation-required; exposure-incident →
  prevented-by → source-dont-cat-dotenv-rule; morning-run-clean → carries →
  no-signals-10d-carry; morning-note → related → [[algo-trading-fixes-2026-10-13]]
  (override-semantics, distinct lesson)
