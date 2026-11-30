---
title: MiroFish HSI rehearsal pilot — sidecar + nightly driver + dashboard card
date_modified: 2026-08-18
tags: [mirofish, hsi, crowd-simulation, advisory-gate, sidecar, agpl, cron]
status: active
related: [hsi-multi-strategy-plan-2026-08-17, ai-team-llm-decisions-2026-08-08, social-v2-hsi-traces-fm-mt4-2026-08-14]
---

# MiroFish HSI rehearsal pilot (2026-08-18)

LLM-agent crowd simulator (upstream https://github.com/666ghj/MiroFish, OASIS-based)
deployed as a **pre-event rehearsal layer for HSI**: seed with news/IV/state →
simulate HK participant population → verdict {sentiment, panic, volatility} →
**advisory risk gate** (never a signal source, never auto-executes).
Pilot: measure 2-4 weeks (gate vs actual next-day outcomes) before trusting.

## Why advisory-only
Upstream's own financial-forecasting examples are unproven ("coming soon").
Token-heavy: keep MIROFISH_MAX_ROUNDS ≤ 12. **Call-count correction (2026-09-03,
source-verified in pinned oasis==0.2.5 / camel-ai==0.2.78):** the earlier
"thousands of LLM calls per sim" figure is wrong — OASIS `SocialAgent` defaults to
`max_iteration=1`, so each active-agent action is normally ONE model request. A
capped pilot run (≤12 rounds × ≤6 active agents + profiles + report ≈ tens to low
hundreds of calls). The real cost driver is reasoning tokens per call, not call
multiplication. See [[mirofish-fm-forecast-pilot-2026-09-03]].

## Components

| Piece | Where | Notes |
|---|---|---|
| Sidecar (unmodified AGPL clone) | `~/mirofish/` | `docker-compose.pilot.yml` — localhost-only 3900 (UI) / 5001 (API); upstream compose is v2-syntax, host only has classic docker-compose 1.29. Fill `~/mirofish/.env` (LLM_API_KEY OpenAI-compatible + ZEP_API_KEY) to activate. See `~/mirofish/PILOT.md` |
| Nightly driver | `trading-dashboard/scripts/mirofish-rehearsal.py` | stdlib-only; seed build (news_sentiment.jsonl aggregates + iv_history + HK_HSI state) → ontology → graph → prepare → start → report → verdict via `/api/report/chat` (strict-JSON prompt) → gate → `POST /api/ingest/mirofish` + decision-trace. State: `~/.mirofish/` |
| Ingest | `app/api/ingest/[type]/route.ts` `type==="mirofish"` | Mongo `mirofish_runs` (_id `date:simid`) + `mirofish_snapshot` (_id "latest", only non-error) |
| Read lib | `lib/mirofish.ts` | `getMiroFishLatest` / `getMiroFishHistory` |
| Card | `app/hsi-options/page.tsx` "MiroFish Rehearsal" section | verdict stats + gate badge + runs table |
| Cron | `0 6 * * 1-5` (06:00 ET = 18:00 HKT) | **guarded MIROFISH_ENABLED=0** — no-op until keys set. Log: `logs/mirofish-rehearsal.log` |

## Gate (thresholds in cron env, not code)
- risk_off if `panic ≥ MIROFISH_PANIC_THRESHOLD (0.6)` OR `sentiment ≤ MIROFISH_NEG_SENTIMENT (-0.4)`
- Every run → `decision_traces` (system "mirofish") for the profitability-review habit.

## MiroFish API flow (verified against source 2026-08-18)
`POST /api/graph/ontology/generate` (multipart files+simulation_requirement) →
`POST /api/graph/build` → poll `GET /api/graph/task/<id>` → `POST /api/simulation/create`
→ `POST /api/simulation/prepare` → poll `POST /api/simulation/prepare/status` →
`POST /api/simulation/start {max_rounds}` → poll `GET /api/simulation/<id>/run-status`
(runner_status: completed/stopped terminal; report also accepts stopped) →
`POST /api/report/generate` → poll `/api/report/generate/status` →
`GET /api/report/by-simulation/<id>` → `POST /api/report/chat`.
TaskStatus: pending/processing/completed/failed. All responses `{success, data}`.

## Gotchas
- `docker compose` v2 plugin NOT installed — classic `docker-compose` 1.29 only
  (no `!override` YAML tags). Host 3000 taken (postiz) → frontend remapped 3900.
- news_sentiment.jsonl is **aggregate-per-timestamp** ({timestamp, sentiment,
  bullish_count, top_headlines[]}), not per-article — seed builder handles this.
- rtk grep output wraps with headers — never parse env values through it in
  test one-liners (caused "Invalid header value" during wiring test).
- Wiring verified e2e 2026-08-18 via MIROFISH_DRYRUN=1: ingest 200, Mongo docs
  written, HSI page renders card (login cookie `td-${len}-${first4}` for curl).
- Dashboard changes NOT yet deployed to k8s (local build+lint+tsc pass; live
  pod still needs image rebuild + rollout before the live cron matters).
- AGPL discipline: upstream runs unmodified as HTTP sidecar; no MiroFish code
  copied into trading-dashboard.
