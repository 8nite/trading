---
title: Polymarket health check + go-live verdict — 2026-11-19
date_modified: 2026-11-19
tags: [polymarket, live-trading, health, go-live, gates, fetch, watchdog]
status: active
related: [polymarket-live-halt-2026-10-25, polymarket-mirror-settle-2026-10-28, polymarket-paper-earn-2026-10-31, aws-iam-and-polymarket-egress-hk-2026-10-03]
---

# Polymarket health check + go-live verdict (2026-11-19, read-only)

User asked whether Polymarket has issues and can go back live. Verdict: **NO —
gate state unchanged since the Oct-28 no-go; 4 live infra issues, none fixed
in-session** (analysis only, operator-gated fixes proposed, not applied).

## Live infra issues (prod `trading` ns, verified via kubectl)

1. **`polymarket-fetch` blocked ~37h** — pod hung `Running 0/1` after an HK-proxy
   connection drop mid price-history (Nov 18 07:02 UTC); retry loop never
   recovered. `concurrencyPolicy: Forbid` + **no `activeDeadlineSeconds`** blocks
   every later fetch → market/book data stale, paper + mirror realism degraded
   since then. **3rd occurrence of this class** (Oct-28 ImagePullBackOff 29h,
   Nov-14 stuck 7d). Fix: delete stuck job + `activeDeadlineSeconds: 720`.
2. **`polymarket-pilot-recon` blocked ~5d8h** — `ImagePullBackOff` on dead tag
   `v4.49-recon-final` (pruned when v4.52 pushed; both cronjob and
   `upstream/prediction-market/k8s/polymarket-pilot-recon.yaml` still pin it).
   Live-pilot cash reconciliation stalled since ~Nov 14. Fix: re-pin
   `v4.52-fills-gas` in both places.
3. **Engine container SIGTERM restart** Nov 18 02:10 UTC (exit 0, 2s gap,
   recovery intact: 4 open + 1534 settled restored) — no operator record, likely
   liveness-kill during a `/api/engine/positions` request flood → counts as
   **unplanned, Gate-1 stability clock reset**.
4. **Watchdog blind spot** — checks engine health + window settles only, never
   fetch freshness → reports "healthy" through issue #1. Fix: alert when last
   successful fetch cycle age > 30m.

Healthy: HK egress proxy UP, engine ticking, spots fresh (engine's own feed),
windows still settle, wallet **187.463821 pUSD untouched**, live pilot confirmed
halted (`auto_pilot=false`, 114 fills frozen since Oct-24). Mirror lane at
**757 accepts** (was 34 at Oct-28 settle) but same unchanged strategy.

## Go-live gates (unchanged — no strategy commits since Nov-14, UI only)

- **R2 entry-edge: FAIL** — cap sweep failed all caps; faithful-lane settle
  replicated live −EV (9W/25L, −21% ROI). More mirror data refines a no-edge
  number, can't flip it.
- **R3 divergence: done** — paper profit is the TRIM exit leg live lacks;
  TRIM-as-is port REJECTED; live-native exit not started.
- **R1 loss-halt feed: NOT BUILT** (hard blocker). **R4** blocked on R1+R2.
- **R5 ops: failing** (issues #1–#3).

Structural diagnosis stands: ~26% hit bought at ~32–34¢ ≈ −6¢/share expectancy.
Path back: entry-edge fix or live-native exits (mirror-tested) + R1 feed, then
constrained ($25/day) resume.

## Durable lessons ([[polymarket-live-halt-2026-10-25]], [[polymarket-mirror-settle-2026-10-28]])

- `concurrencyPolicy: Forbid` crons without `activeDeadlineSeconds` fail
  **stuck, not loud** — third fetch stall of this class. Deadline is mandatory
  on every fetch/recon cron.
- Upstream `k8s/*.yaml` image pins must move with the registry prune —
  second dead-tag stall (Oct-28 fetch `v4.47`, now recon `v4.49`).
- Until fetch is fixed, all new paper/mirror evidence is contaminated (stale
  books) — skip fresh settle passes over the 757 accepts until then.
- Plain `kubectl` (default `~/.kube/config`) hits prod since 2026-10-08; never
  reference `.kube/config` literally (credential guard).
