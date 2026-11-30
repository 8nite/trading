---
title: AI Team mt4 consumers precheck fix
date_modified: 2026-09-09
tags: [ai-team, mt4, signal-api, precheck, scripts, bugs-fixed]
status: active
related: [ai-team]
---

# AI Team mt4 consumers precheck — fixed 2026-09-09

## Symptom

Every MT4 LLM decision run filed an error like `GET /api/v1/consumers returns
/login redirect` or `(route not found, no ADMIN key in env)`. The DATA_CTX in
`scripts/ai-team/mt4-decision.sh` told the agent to curl consumers "with ADMIN
key from signal-algo-trade env" — but `~/signal-algo-trade/.env` does not
exist, so the agent flailed every day.

## Root cause + fix

- signal-api `/api/v1/consumers` auth is `X-API-Key: $SIGNAL_API_KEY` (the
  same key the trading-dashboard uses; verified 200). The key lives in
  `~/trading-dashboard/.env.local`, nowhere else.
- `scripts/ai-team/ai-team-common.sh`:
  - `ai_load_env` now pulls `SIGNAL_API_KEY` from
    `~/trading-dashboard/.env.local` (single-var grep — deliberately NOT a
    full-file source, so `DASHBOARD_PASSWORD` etc. never reach the LLM agent).
  - `ai_precheck` fetches `precheck-mt4-consumers.json` for mt4 only
    (`-m 10`, `{"error":"unreachable"}` on failure) — deterministic precheck
    beats agent-side curl.
- `scripts/ai-team/mt4-decision.sh` DATA_CTX now references the precheck file.

Verified live: consumers returns executor-11646892, EA v3.14.

## Gotchas

- signal-api health endpoint is `/healthz` (root, unauthenticated);
  `/api/v1/healthz` is 404.
- Don't source whole env files into the agent environment; grep the one var.
- Takes effect on the next scheduled mt4 decision run (Mon–Fri 10:15 ET);
  no restart needed — scripts are sourced fresh each cron run.
- **EA log source rename (same day)**: live log sources are `SignalTrader`
  (EA, renamed from SignalExecutor at v3.04) + `api-strategy-engine`; the
  1000-row store cap prunes old INFO first. The 09-09-era decisions' "SignalExecutor
  logs returns 0 / observability gap" was this rename + cap, not a fault.
  DATA_CTX now documents both, and says to use precheck-mt4-consumers.json
  heartbeats for EA online-ness.
- Host Mongo access is via `mongodb-0.nexvision.cc` (public DNS → VPS) in
  algo-trading/.env — verified healthy 2026-09-09 (fresh risk_snapshots).
  "Mongo unreachable (DNS failure)" in old decisions was transient.
