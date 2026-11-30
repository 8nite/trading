---
title: Polymarket post-v4.55 health check — 2026-11-29 01:00 UTC
date_modified: 2026-11-29
tags: [polymarket, health-check, paper-trading, gate1, live-halt, watchdog, read-only]
status: active
related: [INDEX, paper-realism-v4.55-2026-11-28, weekly-performance-2026-11-28, real-money-pilot-checklist-2026-09-30, mirofish-paper-advisor-2026-11-26]
---

# Post-v4.55 health check — 2026-11-29 01:00 UTC

Read-only check ~8h after the `v4.55-paper-realism` rollout. No new issue in the
engine, paper book, fetch chain, or live halt.

## Gate-1 anchor (not previously recorded)

- Current engine pod `polymarket-5f967b54c4-bjjl2` started **2026-11-28T16:41:08Z**
  (new RS for `v4.55-paper-realism`), 0 restarts. This is the new Gate-1 anchor —
  the 12:26:16Z RS in [[paper-realism-v4.55-2026-11-28]] was `v4.54-paper-realism-r2`.
- Recovery clean: 8/8 threads, `last_tick_error=null`, persistence `last_error=null`,
  median 91ms / p95 2.41s (inside the <5s Gate-1 target; was 5.74s in the
  [[weekly-performance-2026-11-28]] snapshot).

## Live check results

- Paper: equity **$123,286** (up ~$466 since deploy), 4 active windows, 5 open,
  gross $97.54; mirror `logic_version=3`, 1,046 total accepts.
- Live unchanged and halted: `live_enabled=false`, `auto_pilot=false`,
  `total_fills=114`, $0 today. No resume decision implied.
- Fetch fresh (00:51:50Z, 91 markets), all `polymarket-*` CronJobs `Complete`;
  forensics: 1 engine pod, 0 restarts. Watchdog `healthy`.
- MiroFish advisor ACTIVE (21:00Z artifact, `errors=0`, 27.5k evaluations);
  01:00Z producer run started on schedule.
- Dashboard `/api/health`: `polymarket: ok`; overall `warn` only from the
  unrelated social snapshot (20h old, off-window).

## One transient (recovered)

- `mirofish-slot-watchdog` run at 00:45Z exited 1 on `watchdog status push failed:
  HTTPError`; all three producer slots were healthy, only the dashboard status
  POST failed. The 01:00Z run pushed cleanly (`polymarket: running`). Single
  failure in the last 20 runs; no engine impact.

## Go-live reassessment (same check): NO

Healthy operations ≠ live edge. R2 cap sweep still FAIL at every cap (lower 95%
CI negative), faithful-lane mirror −$12.15 at 26.5% WR, R3 says paper profit is
the exit leg + sizing/coverage while live is entries-only (TRIM port rejected
−$153). R1 loss-halt feed, R4 envelope, R5 ops boxes remain unchecked; Gate-1
7d steady-state not established (p95 5.74s in the 11-28 snapshot, 11-18 restart
still unclassified). v4.55 changed execution/mirror semantics, so old mirror
verdicts are stale — re-run the edge proof under v4.55 before any resume.
Live wallet stays funded and halted; no resume implied.

Alerts checked: Alertmanager `[]` (no firing), dashboard `/api/actions` 4 warnings
(all MT4/social, none Polymarket), `dashboard-alerts` cron 4 evaluated / 4
suppressed / 0 errors (one-per-system-per-day digest + 6h key cooldown are
working as designed).

## Fixes applied (user-approved: Polymarket ops only, live stays halted)

- **Watchdog status push**: `scripts/mirofish-slot-watchdog.py` now routes the
  dashboard POST through `push_status()` with 3 attempts and 2s/4s backoff
  (the 00:45Z `HTTPError` was transient). Two new tests (8/8 file green);
  live push verified with the cron's exact interpreter/env, and the real
  01:30Z ai-manager run exited 0 with `watchdog status pushed`.
- **Stale TRIM leak**: read-only pod DB query (RO sqlite URI) shows **0** OPEN
  TRIMs on SETTLED windows (was 6). v4.55's same-tick cancel/match fixed the
  documented leak — no ledger edit, no code change.
- **Freshness alerting**: already covered — k8s `polymarket-watchdog` checks
  engine/windows/tape + fetch age >30m with Telegram, and the slot watchdog
  enforces `expires > now` on the Polymarket 4h artifact. No redundant
  dashboard detector added.

Sources: public endpoints via the mandatory HK proxy; prod k8s (default kubeconfig
= VPS 172.93.53.224); ai-manager cron logs.
