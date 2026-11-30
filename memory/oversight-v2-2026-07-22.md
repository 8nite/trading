---
title: Oversight v2 — data-quality + exposure layers
date_modified: 2026-07-22
tags: [dashboard, oversight, data-quality, exposure, risk, accuracy]
status: active
related: [[INDEX]], [[k8s-deploy-2026-07-22]]
---

# Oversight v2 — data-quality + cross-system exposure (2026-07-22)

## Problem
5 subsystems working differently with no unified accuracy/risk view. Existing oversight (health/actions/pnl) caught freshness + a few hardcoded failure modes, but missed two classes: **silent data corruption** (malformed/zeroed/out-of-range data that looks present) and **aggregate risk** (no cross-system exposure view). The highest tail-risk system (DeepCopy grid/martingale follower) was entirely invisible.

## Decisions (with rationale)

### 1. Generalize accuracy checks into a declarative validator framework (`lib/dataquality.ts`)
**Why not keep adding ad-hoc fixes to actions.ts:** the 10 accuracy fixes from earlier were one-off patches (stale-file-as-open, arbitrary-row quote, masked staleness). Each new failure mode required rediscovery. A per-source validator table (freshness + schema + plausibility) catches the *class* — shape drift, zeroed fields, out-of-range values — without per-case code.

**Design:** composes ON TOP of health report (reuses freshness/reachability, no duplication). Adds `CheckResult[]` per source. Level = worst(health level, check level); reachability dominates (down = down). Rollback: if a validator misfires, the check shows in the panel with its detail — no silent suppression.

### 2. Cross-system exposure rollup (`lib/exposure.ts`)
**Why native units, not fabricated USD notional:** FX notional needs base-currency→USD rates we don't have. Fabricating ~$100k/lot would repeat the exact silent-inaccuracy pattern the data-quality layer exists to catch. FX/index/commodity reported in **lots** (market convention); equities get real USD notional (shares × price when price known).

**Honest-gap rule (critical):** the DeepCopy follower account is NOT connected. It surfaces as an explicit "not connected" badge, never silently omitted. This is the same principle as pnl.ts `available:false` — never zero-fill an absent source.

### 3. Health TTL cache (8s)
**Why:** readiness+liveness probes hit `/api/health` every 10–30s, each re-running 5 upstream calls. An 8s module-level TTL coalesces probes + the overview render. `HEALTH_CACHE_TTL_MS` env-tunable. Tradeoff: 8s staleness is invisible to human viewers but halves probe upstream load.

## What was NOT done (deliberate)
- **Telegram not wired** — creds still empty in k8s secret. The alert pipeline evaluates but never sends. This is the #1 effectiveness gap and is a 10-min fix once creds exist.
- **DeepCopy follower not connected** — needs a position-reporting source (either EA reporting endpoint or broker investor-API reader). Identified as the single biggest risk-coverage win, deferred as a separate task.
- **FM P&L still equity-delta only** — no trade-level attribution yet.

## Files added/changed
- `lib/dataquality.ts` (new) — `getQuality()` → `QualityReport`
- `lib/exposure.ts` (new) — `getExposure()` → `ExposureReport`
- `lib/mongo.ts` — added `getFundPositions()` (OPEN positions: ticker/shares/price)
- `lib/cache.ts` — `cachedFundPositions`, `cachedQuality`, `cachedExposure`
- `lib/health.ts` — module-level TTL cache (`getHealth` → `computeHealth`)
- `lib/actions.ts` — `dq-<source>` + `exposure-concentration` detectors
- `app/api/quality/route.ts`, `app/api/exposure/route.ts` (new)
- `app/page.tsx` — Data Quality + Cross-System Exposure panels

## Verification
- `tsc --noEmit` clean, `next lint` clean
- `/api/quality` live: MT4 degraded (SPX500 stale symbol), HSI/Stocks trusted, all checks enumerated
- `/api/exposure` live: MT4 1 open position (0.07 lots commodity), HSI 0 open, FM evaluated
- Overview page renders all new panels (46KB, HTTP 200)
