---
title: Dashboard health/desk fixes + denser overview — 2026-12-10
date_modified: 2026-12-10
tags: [dashboard, overview, health, polymarket, recon, social, mirofish, deploy]
status: active
related: [INDEX, k8s-deploy-2026-07-22, mirofish-gateway-cap-starvation-fix-2026-12-10, polymarket-live-health-fix-2026-10-24]
---

# Health-check sweep + desk overview — 2026-12-10

Live sweep (`/api/health` overall `warn`) found 4 real faults behind the noise:

1. **Polymarket live pilot permanently halted by a stale recon halt.**
   `pilot_recon.py` sets `live_halt` on mismatch but the GREEN path never
   cleared it (`clear_halt()` had zero callers). The pre-v4.58 "no shadow
   twin" false-halt (Oct fills, twins pruned at 14d) blocked live sends
   forever while every later recon printed GREEN. Fix (engine image
   `v4.60-recon-clearhalt`, digest `sha256:423f32ba…`): GREEN clears the
   halt only when its reason starts with `pilot-recon mismatch`
   (`should_clear_halt` + test in `tests/test_pilot_recon.py`); operator/R1
   halts still need a human. Manual recon job verified:
   `cleared stale recon halt: …` → dashboard polymarket `ok`, `dq-polymarket`
   action gone. Rollback: re-pin recon CronJob to `v4.58-recon-retention`.
2. **social-signals.py state push 401 since ~2026-12-01** (225h stale).
   Host crontab `INGEST_API_KEY` env value rotated stale; `pull_social.py`
   kept working because it takes the key as argv (the `financial-assistance/.env`
   value). Fixed by rewriting all 19 crontab ingest-key lines to the `.env`
   value (in-process, values never printed; probe: stale key 401, correct key
   reaches type dispatch). Engine is disarmed dry-run since 2026-11-14, so
   dashboard detector now: dry-run state only alerts (info) when >24h old.
   Also fixed ingest route dropping `publish_failures` (the mt4-publish-failure
   detector could never fire).
3. **Concentration noise**: 1–2-leg systems flag trivially (1 HSI contract =
   100%). `lib/exposure.ts` now skips systems with <3 open legs; flags went
   7 → 2 real ones (Polymarket BTC windows).
4. **Social snapshot overnight false-warn**: collector runs US hours only;
   `lib/health.ts` warns on age>2h only inside Mon–Fri 08–22 ET
   (`inSocialWindow`), or any time age>36h.

Also: unauthenticated `/api/*` now returns `401 JSON` instead of redirecting
to login HTML (JSON clients silently failed parsing HTML); PM MiroFish
producer deadline 1200s→1800s (match MT4; the 09:00Z slot timed out at
1200s, 13:00Z slot with 1800s succeeded).

MT4 exec-gap warning (10 expired/7d) is historical: USDINDEX cluster
Dec 3–4 at 3.3–5.0 lots predates the Dec 4 sizing/SL fixes. WTI bleed
(25% WR/20) is strategy performance under post-fix monitoring — no code fix.

## Overview densification (`app/page.tsx`, no new fetches beyond cached news)

- **Social spikes strip** — top-10 volume anomalies by SVC (was just a count).
- **Portfolio Pulse** — per-system `today` P&L line from existing byDay30d.
- **Open Book** — every open leg across systems (system/symbol/dir/qty/notional);
  `ExposureReport.legs` added (additive API field).
- **News Wire** — latest 5 headlines (`cachedNewsWire`) beside the book.

Deployed dashboard `desk-overview-20261210`
(`sha256:c1d62580c045c5c63a9d4497e23a0d0ccb53c1f30b264fcfb7ab7b79082e6402`);
251 vitest + tsc green. Rollback: re-pin `k8s/deployment.yaml` to
`hsi-live-readiness-20261206`.
