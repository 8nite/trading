---
title: Polymarket live health check + repairs 2026-10-24
date_modified: 2026-10-24
tags: [polymarket, prediction-market, health, k8s, cronjob, relayer, fix]
status: active
related: [polymarket-dashboard-2026-09-19, k8s-deploy-2026-07-22]
---

# Polymarket live health check + repairs — 2026-10-24

Prompt: "check the polymarket live if any issues" → "fix all".
All fixes landed upstream in `~/prediction-market` (canonical location);
this doc records the dashboard-side view.

## Live state (healthy, verified 17:30–17:50Z)

- Engine `polymarket-6bd7bcf4fc-s7c7s` (v4.47-auto-cooldown): Running, 0
  restarts, health `ok`, 4 active windows, no tick errors, p95 ~279ms.
- Dashboard `/api/health`: `polymarket: ok` (paper equity ~61624, 8 open
  paper positions). Alerts cron: 8 evaluated, 0 sent, 0 errors.
- Gate-5 auto-pilot actively posting live CLOB orders; recurring
  `400 FOK-kill` lines are expected no-fill outcomes (no money moved).

## Fixed

1. **`polymarket-fetch` CronJob dead 17h** — pinned deleted registry tag
   `v4.25-live-sender` (registry keeps ~13 tags). `last_fetch` stale since
   00:05Z. Bumped to `v4.47-auto-cooldown`, applied, verified with a
   one-shot job (61 markets saved, full cycle Complete, `last_fetch`
   fresh). Deleted the stuck 17h `Running` job. **Gotcha: keep cron image
   tags in sync with the deployed engine tag; a pruned tag fails silently
   every 15 min.**
2. **`relayer_probe.py` meaningless all-403 readings** — plain urllib is
   WAF-fingerprinted on every relayer route. Switched probe transport to
   curl_cffi chrome impersonation (same as `relayer_wallet_create.py`);
   existing 7 relayer tests still pass. Live verification job: 401 / 400 /
   404 = auth enforced, routes reachable, builder creds valid.
3. **Root-caused (no action needed)**: the 11:39Z `relayer-wallet-create`
   403 was the same urllib cause on stale image v4.38 — superseded by the
   successful wallet deploy + funding + Gate-5 fills. `pilot-recon-manual-5`
   `Failed` record was GC'd past log retrieval; scheduled q6h recon covers.
4. **Cluster sweep**: removed stuck fetch job, spent manual jobs/pods,
   `node-debugger` error pod, 3 ancient failed watchdog jobs. No
   non-Running/Completed pods remain.

No engine restart; Gate-1 stability clock untouched. Detail: upstream
`prediction-market/memory/real-money-pilot-checklist-2026-09-30.md` tail.
