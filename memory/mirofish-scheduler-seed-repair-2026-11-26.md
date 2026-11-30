---
title: MiroFish scheduler gaps + holiday thin-seed prepare failures — repaired 2026-11-26
date_modified: 2026-11-26
tags: [mirofish, cron, ai-manager, scheduling, seed, fm-forecast, rehearsal, shadow]
status: active
related: [fm-daily-cron-migration-gap-2026-11-25, mirofish-fm-live-pilot-2026-09-08, ingest-fail-closed-auth-2026-11-25, INDEX]
---

# MiroFish health check + repairs — 2026-11-26

Health check of the MiroFish stack (sidecar, GLM gateway, zep-local, FM
forecast cron, HSI rehearsal cron, dashboard oversight). Two real issues found
and fixed; everything else verified healthy.

## Verdict: stack healthy, scheduling had two gaps, seed had one thin-gap bug

- Sidecar `mirofish-fm-live:20260908-r6` UP 2 weeks (`/api/simulation/list` ok,
  UI 3900 → 200). Gateway UP, caps 250req/1M-in/1M-out, 0 usage today.
  Zep-local UP, 50 graphs. Heartbeat (crontab `*/5`, still on classic cron)
  pushes status to dashboard every 5 min — last push current.
- Dashboard oversight already covers this system: `fm-mirofish-stalled`
  (7d, currently firing — last valid forecast ~Nov-17), `fm-mirofish-quota`,
  `fm-mirofish-heartbeat`. No dashboard change needed.

## Issue 1 (fixed): FM forecast ai-manager job never fired since migration

`cron_z7i97ahrmwwhc9bv` (45 16 * * 1-5, recreated 2026-11-25 13:51 ET per
[[fm-daily-cron-migration-gap-2026-11-25]]) had `runs:[]`, `lastRunAt:null` —
the Nov-25 16:45 ET slot never ran while sibling jobs (17:00/17:30/18:00/18:05)
all ran. Scheduler code (`cronMatch`, `isDue`, `tick`) reviewed — correct for
this job; no scheduler logs exist (journal empty) so the exact miss is
unexplained (transient tick failure or a stale read-modify-write of
`manager.json`, the known hazard from the Nov-25 incident). Job record itself
is healthy (enabled, correct cron/days/dir).

- Verified live: manual `POST /api/cronjobs/:id/run` → exit 0. On Thanksgiving
  (markets closed) the wrapper clean-skips: gateway/zep/sidecar checks pass,
  `market closed (2026-11-26) — skipping`, resolver reconciles 68/68, dashboard
  push ok, zero gateway tokens spent. Scheduler→script plumbing proven.
- Next slot Fri 2026-11-27 16:45 ET (early-close day, after-cutoff — normal run).
- Residual risk: silent single-slot misses are only caught after 7d by the
  dashboard stalled-detector. No code change (would mean re-architecting the
  ai-manager store); rule stands: re-GET critical jobs after any outside write.

## Issue 2 (fixed): HSI rehearsal had no schedule at all since ~Nov-20

Crontab line `0 6 * * 1-5 mirofish-rehearsal.py` was commented
`[migrated to ai-manager]` but no ai-manager job was ever created (the Nov-25
repair covered FM only, explicitly out of scope). Last rehearsal run Nov-20
06:17; Nov-23/24/25 missed. Restored as `cron_hj78mmg5mwx7nns2`
(`0 6 * * 1-5`, weekdays, dir `trading-dashboard`, read back via GET).

- Command carries NO inline secret (unlike the old crontab line, which embeds
  the live `INGEST_API_KEY` — see secret note below). Key is sourced at run
  time from `financial-assistance/.env` (`set -a; source …`), which the
  rehearsal script already supports via its `INGEST_API_KEY` env fallback.
- Verified without burning a sim: `py_compile` clean; `build_seed()` against
  live HSI files → 5748B seed, 12 fresh news rows, `stale_seed=false`; forced
  empty-window path → 842B fallback seed with `stale_seed=true` (the Nov-14
  hardening from [[ingest-fail-closed-auth-2026-11-25]] works on current data).

## Issue 3 (fixed): holiday-week thin seed → `prepare failed: no eligible entities`

FM snapshots carry `headlines: []` by design (v1, `fm_snapshot.py`) and the
macro calendar was EMPTY on 2026-11-19/20 (Thanksgiving week) → ~700B
stats-only seed → ontology extraction found zero entities → prepare failed two
days straight (Nov-18 was a separate transient 502). Same starvation class as
the rehearsal Nov-14 fix.

- Fix in `fm_mirofish_forecast.py::canonical_seed` (uncommitted working tree,
  with the other Nov-25 hardening): when headlines AND scheduled events are
  both empty, append a labelled snapshot-derived instrument/participant block
  (SPY/S&P 500/VIX/DXY/US10Y + participant roles + session facts). No news
  invented.
- Verified: Nov-19/20 snapshots → 1170B seed with fallback block (was 696B);
  Sep-03 snapshot (2 events) → 1099B, no block (normal-day behavior unchanged);
  `py_compile` clean.

## Deliberately not done

- No backend `pytest` run (no `.venv` in tree; sidecar is a pinned image and
  the live API + Nov-20 sims prove it; `uv sync` is heavy and unrelated).
- No commit: the monorepo tree has 109 modified files across systems (incl. the
  Nov-25 ingest/rehearsal/HSI hardening, signal-api Go work); committing is
  left to the normal flow. No k8s redeploy: no dashboard code changed.
- No full sim burns for verification (Thanksgiving; next live slots run on
  schedule Fri 06:00 rehearsal / 16:45 forecast).

## Secret note — ROTATE the ingest key

The old commented crontab line for `mirofish-rehearsal.py` embeds the live
`INGEST_API_KEY` in plaintext, and that line has now also entered agent tool
output during this check. Treat it as exposed: rotate `INGEST_API_KEY`
(FA `.env` + k8s `dashboard-secret` + any crontab leftovers), then delete or
redact the commented line. The new ai-manager job stores no secret.
