---
title: Polymarket infra unstick — fetch hang guard, recon re-pin, watchdog fetch-freshness
date_modified: 2026-11-19
tags: [polymarket, k8s, cronjob, fetch, watchdog, recon, incident]
status: active
related: [polymarket-live-halt-2026-10-25, polymarket-mirror-settle-2026-10-28, polymarket-paper-earn-2026-10-31, k8s-deploy-2026-07-22, aws-iam-and-polymarket-egress-hk-2026-10-03]
---

# Polymarket infra unstick — 2026-11-19

Health check found the live-pilot infrastructure degraded (engine itself
healthy, live still halted per [[polymarket-live-halt-2026-10-25]]). Four
issues, all fixed + live-verified same session. No new images — k8s
CronJob manifest fixes only (3 yamls in `upstream/prediction-market/k8s/`).

## Issues found → fixes

1. **`polymarket-fetch` wedged 37h (3rd occurrence of the class).** A HK
   proxy connection drop at 11-18 07:02Z left the fetch pod in an
   uncapped retry loop `Running 0/1`; `concurrencyPolicy: Forbid`
   blocked every later cycle. Precedents: 10-28 `ImagePullBackOff` 29h,
   11-14 hang 7d. **Fix:** delete stuck job; `activeDeadlineSeconds:
   1500` in `polymarket-fetch.yaml` (healthy cycles 9-13m — the hung
   cycle died 2m23s into price-history, so the deadline is the only
   hang-agnostic guard). Verified: manual fetch job Complete in 9m,
   `/api/status` fresh (`last_fetch 22:18:08Z OK`, 122 markets).
2. **`polymarket-pilot-recon` stalled 5d on a pruned tag.** CronJob +
   yaml pinned `v4.49-recon-final`, pruned from the registry when
   `v4.52-fills-gas` was pushed 11-14 → `ImagePullBackOff` since;
   live-pilot cash recon (chain vs ledger vs shadow, writes `live_halt`
   on mismatch) had not run since 11-14. **Fix:** re-pin both images
   (init key-copy + recon) → `v4.52-fills-gas` (script ships in every
   image, Dockerfile `COPY . .`), delete stuck job, apply. Verified:
   manual run **GREEN** — `60 live fills, pUSD 187.46, spent 12.71 vs
   tape 95.59`, wallet on-chain 187.463821 unchanged.
3. **Watchdog blind to both.** It checked engine health + window settles
   only — both stayed green while fetched data was 37h stale (spots +
   window settles are engine-fed, not fetcher-fed). Also "no telegram
   secret, log-only": the optional `polymarket-watchdog` secret was
   never created, so alerts reached nobody. **Fix:** check #3 on
   `/api/status` (`last_fetch_timestamp` age > 30m → alert; engine
   exposes the fetcher-written `system_status.json` at that route);
   Telegram env re-pointed to `dashboard-secret` TELEGRAM keys (same
   pattern as forensics/pilot-recon). Verified both paths: alerted
   `fetch stale: age 141103s` during the outage, then `watchdog:
   healthy` after the fix. Same-session hardening: the telegram send
   gained try/except (forensics pattern) — a failed page-send during a
   real alert used to raise and crash-loop the pod instead of exiting
   cleanly. Credential path needs no separate test: same
   `dashboard-secret` keys already consumed by dashboard-alerts (every
   5m for months), forensics, and recon.
4. **Engine container SIGTERM restart 11-18 02:10:03Z** (exit 0, clean,
   ~2s gap, boot recovery `4 open + 1534 settled`, engine itself logs
   "Gate-1 clock resets"). NOT a liveness kill — server was serving 200s
   up to the signal; NOT OOM (exit 0); forensics is read-only so it was
   not the actor; k8s events expired (TTL) so the sender is
   **undetermined**. Forensics state CM did record `restarts=1` (alert
   path worked). No code change made without a root cause; counts as an
   unplanned restart for Gate-1 stability. If it recurs: grab `kubectl
   get events` within 1h (before TTL) and check node-level actors
   (kubelet logs, drain) before theorizing.

## Standing rules reinforced

- CronJob manifest hygiene: any `Forbid` cronjob MUST carry
  `activeDeadlineSeconds`; any image pin MUST match the live engine tag
  (registry prunes ~13 tags deep; pruned tag + `Forbid` = silent outage
  until someone looks at `kubectl get jobs`).
- Egress: the 11-18 proxy drop was transient (HK proxy verified healthy
  before + after). Fetcher code still has an uncapped retry loop —
  the manifest deadline is the chosen guard; code fix optional.
- Systemic guard now in depth: fetch self-exits at 25m, watchdog pages
  at 30m stale, Telegram actually delivers.

## Verification snapshot (2026-11-19 ~22:30Z)

- fetch cron cycling (job Complete 9m, status age 1s), recon GREEN
  (next natural slot 00:00Z), watchdog healthy both paths proven
- engine pod `polymarket-8584cfb8c-ts7q5` unchanged: ok/running, no tick
  errors, spots 0-1s age, windows settling
- live pilot still halted (`auto_pilot=false`, 114 fills frozen);
  wallet 187.463821 pUSD untouched; mirror ledger intact
- **Go-live verdict unchanged: NO** — R1 loss-halt feed unbuilt, R2
  entry-edge failed (cap sweep + faithful lane −21% ROI, replicated
  live −EV), R4 blocked; 757 mirror accepts now but no strategy change
  since, and post-11-18-07:02Z paper/mirror evidence was stale-data
  contaminated (now clean going forward)

Rollback: revert the three yamls in `upstream/prediction-market/k8s/`
(`polymarket-fetch.yaml`, `polymarket-pilot-recon.yaml`,
`polymarket-watchdog.yaml`) and re-apply.
