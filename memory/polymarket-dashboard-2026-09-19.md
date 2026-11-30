---
title: Polymarket dashboard integration 2026-09-19
date_modified: 2026-09-19
tags: [polymarket, prediction-market, dashboard, integration, health, pnl, exposure, paper-trading]
status: active
related: [build-2026-07-20, k8s-deploy-2026-07-22, oversight-v2-2026-07-22]
---

# Polymarket dashboard integration — 2026-09-19

## Canonical-location rule (user directive)

**The Polymarket system lives in `~/prediction-market`. Any edit or fix to
the engine, fetcher, terminal UI, k8s manifests, or strategy belongs there —
never in this dashboard repo.** The dashboard is a read-only oversight
consumer of its REST surface. The `/polymarket` page footer states this.

## What was wired (full scope: tab + rollups, not just a link)

| Layer | Change |
|---|---|
| Fetcher | NEW `lib/polymarket.ts` — server-side read-only client over `/api/engine/health`, `/api/engine/state`, `/api/engine/positions`, `/api/engine/equity?limit=20000`, `/api/status`. Base = `POLYMARKET_BASE_URL` env, else in-cluster `http://polymarket.trading.svc.cluster.local` when `KUBERNETES_SERVICE_HOST` is set, else `https://polymarket.nexvision.cc`; tries primary then fallback once. 8s timeout, throws on failure (callers `.catch(() => null)`). |
| Cache | `cachedPolymarketSummary` in `lib/cache.ts` (React `cache()`). |
| Health | `polymarket` source in `lib/health.ts`: down when engine not running/unreachable, stale when 0 active windows. |
| Quality | `polymarketChecks()` in `lib/dataquality.ts`: reachable, engine running, equity finite, gross-exposure sanity (≤10× deposit). |
| P&L | `polymarket` leg in `lib/pnl.ts` (`PnlRollup.polymarket`, system label `Polymarket (paper)`): day-over-day equity delta, same convention as FM. Single-day jumps >50% of deposit are treated as deposit steps, not trading P&L. Folded into combined 7d/30d, sparkline, and earnings pie. |
| Exposure | `Polymarket` in `SystemId` (`lib/exposure.ts`): open engine positions as `shares` legs, BTC/ETH-windowed symbols → crypto class, `cost_basis_usd` as notional. Flows into concentration flags + top symbols. |
| Page | `app/polymarket/page.tsx`: bankroll grid, engine-state table, open-positions table (cap 100), link-out to the live terminal. Unreachable → honest error card, not zeros. |
| Nav/overview | `NavLinks.tsx` + overview `Polymarket (paper)` card (equity, realized, opens, active windows, gross). Pulse grid widened to `lg:grid-cols-5`. |
| Actions | No new detector needed: the generic `stale-<id>` loop picks up polymarket down/stale, `dq-polymarket` covers check failures, and the concentration detector covers paper legs. |

## Upstream outage found during integration (resolved same day — fixed in ~/prediction-market)

2026-09-19: public `polymarket.nexvision.cc/api/engine/health` → nginx **503**;
pod `polymarket-579886f949-8vh2h` is `0/1 Running`, restart x2. The app IS
serving (logs show HTTP 200s + `settled btc/eth-updown-5m` lines) but
`/api/engine/health` intermittently exceeds the 10s probe timeout →
readiness fails → pod leaves the Service endpoints → ingress 503; liveness
timeouts then restart the pod. In-cluster fetch from the dashboard pod →
`ECONNREFUSED` (no ready endpoints). **Fix goes in
`~/prediction-market/k8s/polymarket.yaml`** (probe tuning and/or cheaper
`health()`), not here. Dashboard degrades honestly until then (down badge +
unreachable card); the tab lights up with zero dashboard changes on recovery.

## Gotchas

- `tests/health.test.ts` mocks `@/lib/cache` wholesale — the three mock
  factories now include `cachedPolymarketSummary` (counted suite uses a
  null-returning stub so the single-flight count stays 2).
- `PnlRollup` gained a required `polymarket: SystemPnl` field; no test
  constructs the type literally (verified), only `app/` consumers read fields.
- `SystemId` (exposure) gained `"Polymarket"`; `lib/ai-team.ts` has a
  SEPARATE `SystemId` (`mt4|fund-manager|hsi`) for briefs — untouched,
  Polymarket has no AI-team brief pipeline.
- Paper P&L is excluded from nothing: combined rollup mixes real + paper.
  Card/pie labels say `(paper)`; if that ever misleads, split the rollup
  rather than silently dropping the leg.

## Equity-curve-vs-number fix (2026-09-19, in ~/prediction-market, v4.13 + v4.14)

Symptom: terminal equity curve disagreed with the equity number. Two stacked
causes, both upstream:

1. **Stale curve** — `EngineRepository.equity_curve(limit)` selected
   oldest-first (`ORDER BY ts LIMIT ?`). The writer appends ~1 sample/sec, so
   past ~20k rows (~6h runtime) the chart froze on ancient history. Fixed to
   newest-window selection with oldest-first wire order (same shape).
   The `test_equity_curve_oldest_first_with_limit` test had pinned the buggy
   behavior — rewritten as `test_equity_curve_newest_window_with_limit`.
2. **Frozen number** — `/api/engine/state` broker money came from shared
   `EngineState`, refreshed only at boot/settlement, so the wallet number
   froze up to ~5 min between settlements while fills/fees/marks moved live
   equity. Fixed with cheap per-tick `PaperBroker.publish_scalars(state)`
   (5 money fields only — no fills/positions copies, which stay on the
   settlement cadence for tick-budget reasons).

Verified: full upstream suite 511 passed; live post-deploy
`number == curve_last` to the cent (diff −0.0). Side benefit for this
dashboard: `lib/pnl.ts` consumes `/api/engine/equity`, so the Polymarket
30d P&L leg is now computed off fresh data instead of the oldest window.

## Deploy status

`tsc --noEmit` + `health.test.ts` + `npm run build` green, docker image
`registry.nexvision.cc/8nite/trading-dashboard:polymarket-20260919`
(`sha256:a6bdcbccf348e035e892ff8476320fee3e59d63ea0771d40c3df45767f167727`),
yaml tag bumped + applied, rollout 1/1. Live `/api/health` 200 with all 7
sources including `polymarket: ok` — the upstream pod recovered from the
probe-timeout crash loop on restart, so the tab is populated immediately.
Deploy row appended to `memory/k8s-deploy-2026-07-22.md`.
