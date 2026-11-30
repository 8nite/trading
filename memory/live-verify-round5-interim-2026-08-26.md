---
title: live-verify round 5 interim — EA terminal outage blocks final window
date_modified: 2026-08-26
tags: [mt4, live-verify, ea-outage, detectors, validation]
status: active
related: [live-verify-round4-2026-08-26, mt4-signal-fix-2026-08-21, mission-trading-systems-2026-08-22]
---

# live-verify round 5 — interim record (returned early on EA outage)

Round 5 (final) opened 2026-08-26 03:20Z with v3.11 gate PASS. All standing passes were
re-verified 03:23–03:45Z, then the MT4 terminal went dark at 07:56:30Z and never recovered,
blocking every fresh-execution assertion ahead of the Wed 17:15Z social window. Worker returned
to orchestrator ~11:00Z so the user can restart the terminal with ~6h lead time.

## What was re-verified before the outage (all PASS)

- **VAL-EA-085**: `/healthz` trader `ea_version=3.11`, healthy, age<=50s (03:23Z).
- **VAL-EA-096**: `Config loaded. Lots=0.07 MaxRisk=1.0 MaxCatchup=300 Poll=5s Sync=15s Debug=true`
  recurring every 5 min under 3.11; `/api/v1/config` serves the renamed trio
  (`max_risk_pct_of_balance`, `managed_trade_log_interval_sec`, `*_interval_sec`) and the
  Config line mirrors them exactly.
- Suites: vitest 46/46 (03:42Z), pytest 84/84 (03:44Z), go test all packages ok (03:45Z).
- Dashboard baseline `/mt4-signals`: recon 22 EXEC / 13 MISS / 13 CANC / 2 PEND of 50 (63%),
  both ACTIVE social signals render PEND with suggested lots 0.77 / 0.51 (non-fallback chain armed);
  screenshot `evidence/live-verify/mt4-signals-round5-baseline.png`.
- Publisher log clean through the closed window (last run 22:45 local, held at
  "1 open social trade(s)", no republish).

## Tonight's fresh signal — disposition documented

`sig_20260826T001503_67ad435c6eac` (WTI SHORT, published 00:15:09Z inside the open-market window)
was REJECTED by **v3.10** at 00:15:53Z: WARN `age=10850s threshold=300s` on a 44-second-old signal —
the known v3.10 clock-domain bug (TimeGMT vs UTC signalTime ≈ broker offset 10806s), fixed in v3.11
which finished installing 02:28Z. Behavior itself was CORRECT bounded-retry: WARN naming id+age,
no position, RememberProcessed. Server-side `PollLatest` measures offerability from PublishedAt
(file_store.go:687), so the signal WAS offerable when polled; the wrong verdict was purely the
old binary's guard. Signal remains ACTIVE but unpollable (>24h server clamp); expires
2026-08-28T00:15Z. Left ACTIVE per standing policy.

## Outage timeline (2026-08-26, all UTC)

| Time | Event |
|---|---|
| 07:13:07 | Config+Instruments refresh OK (collect=8 trade=5) — last fully normal cycle |
| ~07:21 | XAUUSD/BTCUSD/WTI/SPX500 cycles vanish from EA loop (no ingest, no synth fill); USDINDEX + FX synths continue |
| 07:56:30 | Last EA output of any kind (Synth fill GBPUSD) |
| ~08:15 | All 5 symbols stale in healthz; `mt4-stale-symbols` detector FIRES LIVE naming 4 then 5 symbols |
| ~08:33 | trader agent unhealthy (age > 900s) |
| ~08:57 | `mt4-ea-silent` FIRES ("last agent activity 64m ago"); `mt4-unhealthy-agents` FIRES critical |
| 10:45+ | Still zero recovery; worker returns to orchestrator |

No WARN/ERROR accompanied the stall onset — the EA simply stopped cycling those symbols, then
stopped entirely. Terminal is off-host (user-run VPS/workstation); nothing host-side can revive it.

## Live-fire detector proofs captured during the outage (upgrades over round 4)

- `mt4-stale-symbols`: fired live naming the stalled symbols (round 4 had vitest-only proof).
- `mt4-ea-silent`: fired live at 64m silence (round 4 had code+vitest proof).
- `mt4-unhealthy-agents`: critical item fired on the ERROR-state agent.
- Evidence: `evidence/live-verify/stale-bars-incident-actions.png`, `ea-silent-outage-actions.png`,
  plus continuous snapshots in `r5_watch2.jsonl`.

## Known quirk found: consumer last_seen_at measures change, not liveness

`FileStore.UpsertPositions` persists the consumer balance record only on CHANGE, so with flat
equity `/api/v1/consumers last_seen_at` froze at 02:28:00Z (age grew past 21000s) while the EA
was demonstrably syncing. Anything using consumer age as a heartbeat will false-alarm in flat
markets; healthz agent age (log-based) is the reliable liveness source.

## Remaining for round 6 (after user restarts the terminal)

Gate first (`/healthz` trader healthy, 3.11, bars fresh), then the untouched fresh-execution set:
**VAL-EA-086/087/092**, **VAL-CROSS-001/002/017/028** (+VAL-EA-088 only if an engine signal
executes). Window: Wed 17:15Z (13:15 America/Toronto); watch :15/:45 runs tightly; expect
delivery within ~60s (5s poll cadence, max_age_seconds=300) and execution within ~5 min.
A rejection WARN naming id+age under v3.11 would now be a REAL staleness/drift verdict — capture
verbatim. Never publish/poll/cancel manually. Watcher script:
`evidence/live-verify/r5_watch2.sh` (durable output — /tmp was wiped mid-round again).
