---
title: MiroFish FM live pilot (bounded BUY reduction)
date_modified: 2026-09-08
tags: [fund-manager, mirofish, glm, live-pilot, sizing, paper-trading]
status: active
related: [mirofish-fm-forecast-pilot-2026-09-03, mirofish-oasis-stall-fix-2026-09-05, fundmanager-calibration-policy]
---

# MiroFish FM live pilot — 2026-09-08

Live-only repair of the production FM MiroFish pipeline. Production verification
uses real services (Alpaca paper, local GLM gateway, dashboard ingest). Unit-test
fixtures stay isolated and are not evidence of a completed live forecast.
Follow-up fixes and rollout: [[mirofish-fm-live-verification-2026-09-08]].

## Why

- Forecast pipeline was armed (`FM_MIROFISH_ENABLED=1`) but produced zero
  valid forecasts: Sep-4 runs hit gateway stalls + one 429 on `glm-5.3-low`,
  and the Sep-7 run treated Labor Day as a trading session and died before
  the LLM call. GLM usage showed low/high only, never `glm-5.3-max`.
- Gateway `/usage` reported a stale Sep-4 day with no rollover, and the FM
  panel rendered green from stale heartbeats.
- User direction: real forecasts plus bounded trading influence on the
  existing Alpaca paper account, overriding the 126-session gate after one
  valid live forecast + safety checks. Cap: at most 10% reduction on new
  BUYs only.

## What changed (code)

- `~/financial-assistance/scripts/mirofish/fm_snapshot.py`
  - NYSE calendar guard: `exchange_open_dates()` (Alpaca calendar, 1h cache,
    offline weekday fallback) + `is_trading_session()`.
  - `cutoff_check()` and `build_snapshot()` reject non-sessions with
    `SnapshotError("market closed ...")` before any market-data fetch.
- `~/mirofish/glm_gateway/glm_gateway.py`
  - `summary()` rolls the NY calendar day on read (no inference request needed);
    `reconcile()` also handles requests crossing midnight.
  - Hard-stop `until` is TZ-aware (ET midnight) instead of naive local.
  - New `readiness()` separates reachable (HTTP 200) from ready (no stop,
    budget left); `GET /healthz` and `/usage` expose
    `reachable`/`ready` + `ready_detail`.
- `~/financial-assistance/scripts/mirofish/fm_mirofish_forecast.py`
  - Project/simulation IDs are retained as each stage completes, including failures.
  - Final-call wall-clock guard (refuses when at most 30 seconds remain; call
    timeout is bounded by the remaining run time). Gateway enforces token caps.
  - Date-aware `usage_delta_since()` (clamps resets, no negatives).
  - Holiday path exits 0 with an `error` run record (snapshot rejected).
  - Re-pushes an already valid forecast for the same session without regenerating
    it or changing its date. Delivery failure retries spend no new GLM tokens.
  - Ingest delivery failures now fail the run (no silent green).
  - Lock released in `finally`.
- `~/financial-assistance/scripts/mirofish/fm_mirofish_status.py`
  - Heartbeat gateway detail now shows the gateway day + NOT READY reason.
- `~/financial-assistance/algo-trading/execution/orders.py`
  - Live pilot sizing (default ON, `FM_MIROFISH_SIZING_ENABLED=1`,
    `FM_MIROFISH_MAX_REDUCTION=0.10`): after existing Kelly/caps, a fresh
    T+1 bear forecast (`today == next session`, `prob_up < 0.50`,
    `expected_return_bps < 0`, shares >= 10, BUY/STRONG_BUY only) reduces
    shares by `floor(shares * 0.10)`. Never increases, never touches
    sells/exits, fail-closed, attribution in `sizing.mirofish` + order docs
    + structured logs. Kill switch: `FM_MIROFISH_SIZING_ENABLED=0`.
- Dashboard (`trading-dashboard`)
  - `lib/fm-mirofish.ts`: header updated to LIVE PILOT.
  - `app/fund-manager/page.tsx`: panel badge/text to
    `LIVE PILOT — ≤10% BUY REDUCTION ONLY`; Recent Orders gains a MiroFish
    column (`sizing.mirofish`: `-N (session)` or —).
  - `app/api/ingest/[type]/route.ts`: comment updated (schema unchanged).

## Validation (2026-09-08)

- `test_fm_shadow_fixes.py`: 30 passed (22 existing + 8 new: holiday skip,
  offline fallback, rollover/readiness, delta clamp, ≤10% reduction,
  small/sell skip, freshness gate).
- Gateway `test_glm_gateway.py`: 15 passed.
- Dashboard: `typecheck` clean, `vitest` 90 passed, `npm run build` passed
  (`.next` cleaned afterwards per AGENTS.md).

## Ops notes

- Kill switches: `FM_MIROFISH_ENABLED=0` (forecasts), `FM_MIROFISH_SIZING_ENABLED=0`
  (order influence), gateway hard-stop, prior image rollback.
- Gateway restart and dashboard rollout were approved and completed in the
  follow-up verification. Additional sizing guards require paper mode, confirmed
  canonical delivery, valid numerics, whole shares, and an authoritative calendar.
- Still unverified: the next eligible after-close run end-to-end
  (snapshot → graph → sim → report → `glm-5.3-max` → validated `ok` →
  matching canonical record), then any naturally qualifying BUY. The real provider
  diagnostic and real holiday skip do not satisfy those checks.
- The gate exception and first-five-session operational checks are now recorded
  in `MIROFISH-FM-PLAN.md` §9a. It supersedes older shadow-only SOP wording only for
  this bounded paper pilot; no broader promotion is approved.
- Full 126-session promotion gates in `MIROFISH-FM-PLAN.md` §9 remain for
  any broader influence beyond this bounded pilot.
