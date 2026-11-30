---
title: MiroFish top layer — shared research supervisor with review-only hooks
date_modified: 2026-09-09
tags: [mirofish, top-layer, fund-manager, mt4, hsi, advisory, opportunities]
status: active
related: [mirofish-fm-live-pilot-2026-09-08, mirofish-hsi-rehearsal-pilot-2026-08-18, ai-team-llm-decisions-2026-08-08]
---

# MiroFish top layer (2026-09-09)

Shared research supervisor over the three trading systems. Each system keeps
its own strategy, sizing, and execution gates. The top layer only produces
**review requests**, never orders.

## Workflow

```
Timestamped evidence + material events
  → cheap relevance/freshness/duplicate checks
  → shared supervisor (one service, three isolated configs)
  → validated, expiring advisory opportunities
  → matching system's read-only review
  → dashboard / optional notification
Existing engines run independently; no order waits for a simulation.
```

## Per-system roles

| System | Mode | MiroFish role | Timing |
|---|---|---|---|
| Fund Manager | live-pilot | After-close SPY scenarios; bounded ≤10% paper BUY reduction (existing pilot, unchanged) | After close, next-session expiry |
| HSI Options | shadow | HK event scenarios, panic/volatility context | Pre-open + post-event refresh |
| MT4 Signals | context-only | Event/crowding context; NO per-signal simulation (M1/H1 expires first) | Event-driven hooks only |

## Components (dashboard repo)

| Piece | Where | Notes |
|---|---|---|
| Pure adapters + validation | `lib/mirofish-top.ts` | `fmForecastToOpportunities` (bear T+1 only), `hsiRehearsalToOpportunities` (risk_off/high-vol), `mt4ContextToOpportunities` (empty by design), `validateIngestedOpportunity` (advisory allowlist, rejects expired + execution-shaped fields), `getLiveOpportunities` |
| Hook ingest | `app/api/ingest/[type]/route.ts` `type==="mirofish-opportunity"` | Mongo `mirofish_opportunities`, stable dedupe `_id`, upsert, no execution semantics |
| Read model | `app/api/opportunities/route.ts` (GET) | Derived FM/HSI hooks + live stored hooks; key-gated via middleware like `/api/market` |
| Page | `app/mirofish/page.tsx` + nav "MiroFish Top" | Per-system mode cards with kill switches + live hooks table |
| Tests | `tests/mirofish-top.test.ts` | 5 tests: FM bear-only, HSI risk_off, MT4 empty, ingest rejection, expiry |

## Safety boundaries

- Hooks carry `expires_at`; expired hooks are rejected at ingest and hidden in UI.
- Ingest allowlist rejects `lots/shares/qty/order/market_buy/market_sell/exec/shell/http` fields.
- Separate `mirofish_opportunities` collection — never touches the AI Team
  approval queue (which can auto-approve even `manual_only`).
- No access to MT4 exec commands or broker order endpoints.
- Cross-system exposure is awareness-only; lots/shares/contracts are not compared.

## Promotion order

FM (done, stabilize) → HSI shadow adapter → single MT4 instrument (XAUUSD
first, after feed-quality checks) → read-only review hooks → separate
promotion decisions per system with baseline-vs-simple-model-vs-MiroFish
comparison. The FM paper exception does not authorize MT4/HSI influence.

## Phase 2/3 implementation (2026-09-09, code only — nothing armed)

- HSI `scripts/mirofish-rehearsal.py`: added pure `build_opportunity()` (mirrors
  `lib/mirofish-top.ts` so ingested hooks agree with the derived read model) +
  `push_opportunity()` to `POST /api/ingest/mirofish-opportunity`. Wired into
  both dryrun and live paths; calm runs emit nothing. Cron guard stays
  `MIROFISH_ENABLED=0` — re-arm needs explicit approval (each run spends GLM budget).
- MT4 `scripts/mt4-mirofish-context.py` (new, stdlib-only): XAUUSD-only v1.
  Checks signal-api `/healthz` bar freshness, then posts ONE review hook only
  when an operator-supplied `MT4_MIROFISH_EVENT` note exists AND bars are fresh.
  Stale/unknown bars, weekends, or no event → no hook, exit 0. Never reads
  signals for ideas, never touches poll/ack, never places orders. Guard stays
  `MT4_MIROFISH_ENABLED=0`.
- Tests: `tests/test_mirofish_hook_payload.py` (3 passed) — HSI/TS parity,
  advisory-only field allowlist, MT4 freshness gating. Full `npm test` 101 pass,
  typecheck clean. No k8s deploy, no cron changes, no live runs.

## Validation 2026-09-09

- `npm run typecheck`: clean.
- `npm test`: 12 files / 101 tests pass (96 existing + 5 new).
- `npm run build`: passes; routes `/mirofish` + `/api/opportunities` present.
  `.next` cleaned afterwards per AGENTS.md.
- NOT deployed to k8s (no image build/rollout); host runners unchanged.
