---
title: Live Verify Round 4 — EA v3.11 installed, pre-window full sweep
date_modified: 2026-08-26
tags: [mt4, live-verify, ea-v311, install-gate, warn-inventory, engine-drought, poll-clamp, stuck-pending]
status: active
related: [INDEX, live-verify-round3-2026-08-25, mt4-signal-fix-2026-08-21]
---

# Live Verify Round 4 — EA v3.11 installed; everything verifiable pre-signal PASSED

Observed 2026-08-26 02:30–03:15 UTC. Evidence: `{missionDir}/evidence/live-verify/evidence-round4.json`.

## Install state (the gate)

- **EA v3.11 IS INSTALLED.** `/healthz runtime.agents.trader.ea_version=3.11`, healthy, bars all fresh.
- Install window: **between 00:16Z and 02:28Z** (v3.10's last log = the 00:15:53Z stale-rejection WARN;
  first positions/sync carrying `ea_version=3.11` persisted at 02:28:00Z — version change forces the
  consumer-balance write). "Config loaded ... Poll=5s" lines at 02:37:54Z / 02:42:55Z (attach/reload).

## Verified this round

- **WARN inventory now 20 / ERROR 0** (baseline was 0/0 over 72h). All failure-shaped messages ship at
  WARN; INFO carries only scan traces + Config loaded (VAL-EA-089/091 PASS; 090 variant B — no
  error-class event occurred, wrapper reachability via trace table).
- **The 00:15:53Z WARN is the v3.10 clock bug's only field casualty**: it rejected sig_20260826T001503
  at age=10850s when the signal was 44s old (+3h broker skew). v3.11's TimeGMT() domain fixes exactly
  this (trace-table row 13 [CHANGED]). No post-install WARN of that shape.
- **Engine drought explained, not an EA regression**: zero api-strategy-engine signals GENERATED since
  Aug 24 08:49Z (drought predates install). Scan traces continuous (`signals=0`, breakouts detected,
  gates unmet; WTI `session_skipped=958` correct). Zero post-install REJECTED-stale lines → nothing
  valid refused. Historical precedent: Aug 13→17 gap. CONSUMED frozen at 64 simply because none offered.
- **VAL-CROSS-020 proven live**: sig_20260825T004502 (48h expires_at) is past the 24h poll clamp and
  gets NO poll disposition while the EA polls continuously → clamp works; dashboard labels it
  stuck (mt4-stuck-pending firing, 26h) not deliverable.
- **Dashboard end-to-end rendering**: Social panel LIVE (armed WTI row matches signal-api record),
  recon buckets sum to total (22 exec /13 miss /13 canc /2 pend = 50, exec rate 63% rendered),
  CONSUMED→EXEC rows carry tickets, specs table shows real tick_size/tick_value.
- **Detectors**: mt4-stuck-pending firing live on the one legitimately-stuck legacy signal;
  publish-failure/ea-silent/stale-symbols correctly silent (conditions absent) and firing-capable
  per vitest 46/46. pytest 84/84 green.
- **VAL-CROSS-022 by construction**: publisher pins top-level `signal_time = now` at publish time
  (social-signals.py:697); guard consumes signal_time w/ published_at fallback → guard age ==
  publication age for every live signal.

## Caveats handed forward

1. **VAL-EA-097 expiry silence is server-side by design**: Go source emits no log line on TTL-expiry
   transitions. sig_20260825T004502 will expire Wed 00:45Z having never been poll-offered post-install
   (clamped pre-install) → its expiry will be silent. Contract scope is *polled* signals → holds, but
   anyone watching logs Thursday should expect zero entries for that id.
2. **Consumer `last_seen_at` = last CHANGE, not liveness** (re-confirmed; see round-3 note):
   `FileStore.UpsertPositions` persists consumer_balance only when balance/equity/version changed.
   Flat market + zero open positions ⇒ frozen UpdatedAt even while syncs land every 15s.
3. **VAL-CROSS-028's crafted-bar ingest step deliberately NOT run against production** — it would
   manufacture a real order on the live ~$6.5k account. Passive-watch only.
4. **Next fresh-signal opportunity: Wed 2026-08-26 17:15 UTC** (13:15 America/Toronto). Headline
   VAL-EA-086/087, lots (VAL-EA-092/CROSS-017), CLOSE path, and first-post-install engine execution
   remain time-gated on real publishes. Watch recipe: tail `/api/v1/logs?source=SignalTrader` +
   `history?source=social-svc` at :15/:45+1min; a fresh OPEN should show delivered→executed within
   ~60s or a WARN naming its id within one poll cycle.

## Watcher artifact

`/tmp/mt4-mission/watch.jsonl` — 15s-cadence social-history + SignalTrader-log snapshots covering the
02:45Z cron run (produced no signal; gates). Script: `/tmp/mt4-mission/live-watch.sh`.
