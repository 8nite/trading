---
title: daily monitor 2026-11-16 (09:00 EST)
date_modified: 2026-11-16
tags: [daily-monitor, execution, h1-stall, store]
status: active
related: [memory/daily-monitor-2026-11-13.md]
---

# Daily monitor 2026-11-16 (09:00 EST run)

Execution HEALTHY: WTI M1 1/1 acked 0.7s. No starvation. H1 stall RESOLVED all 5 (current-hour 13:00Z, real variance+vol). Store TRIMMED 41,824/13.8M. 0 dup fingerprints = fully clean window.

## Signals (TODAY 2 engine, no starvation)
- WTI LONG M1 09:54Z CONSUMED str 326 MAJOR ack 0.7s, tkt 250336660, since CLOSED -29.53 (~2h hold)
- DX LONG H1 11:00Z EXPIRED str 73 (EA M1-only-poll pattern)
- 50-window (11-06..11-16): 35 CONSUMED / 15 EXPIRED, 0 ACTIVE. By sym WTI 22 / DX 9 / BTC 8 / SPX 6 / XAU 5.
- Most-recent/symbol: DX today, WTI today, XAU 11-15 (Sun) CONSUMED, BTC 11-13 CONSUMED, SPX 11-12 CONSUMED — all within 5 trading days.
- 0 dup fingerprints in 50-window (first fully clean window; 11-13 had 4 older groups).

## Engine
- Scans all 5/30s. Zones BTC 9-10 / DX 11 / WTI 16-17 / SPX 14 / XAU 7.
- Breakouts BTC 166 / DX 157 / WTI 5 / XAU 1 / SPX 1 -> signals 0 published 0, zero skips = pre-publish drop persists (intermittent — today's WTI/DX DID publish).
- WTI session_skipped=424 (design).

## EA / positions
- ALIVE: 891x exec polls + 83x signal polls (M1-only all 5) + 62x syncs per 2000 pod-log lines ~15min; EA v3.17 (was v3.16 on 11-13).
- /consumers age 7845s (last_seen 11:50:08Z) = SERVER STALENESS artifact (known 10-09/10-22/10-26 pattern), NOT death — live polls in pod logs prove alive.
- SignalExecutor /logs empty (known gap). Poll (consumer_id=executor-11646892) found=false, no stale ACTIVE.
- 649 positions: 0 OPEN, no orphans. Realized today -111.97 (3 closes: WTI 250336660 -29.53 / WTI -62.31 / XAU -20.13). Bal 5573.07/eq 5573.07.

## Bars
- M1 fresh all 5 (~0-1min): XAU 14:00Z, BTC 13:59Z, DX 13:59Z, WTI 13:59Z, SPX 14:00Z.
- Feed mixed: WTI M1 REAL variance (86.335-86.485, vol 102); XAU/BTC/DX/SPX M1 flat o=h=l=c (synth-suspect).
- H1 current-hour 13:00Z ALL 5 with real variance + volume — STALL RESOLVED holding (was 6-10h regression on 11-13).
- SignalTrader synth-fill only for non-live EURUSD/GBPUSD/USDJPY.

## Infra
- Pod 1/1 Running restarts 0 age 10h (~04:00Z redeploy); compactors Completed; 0 errors in 2000-line tail.
- Store 41,824 lines / 13.8M TRIMMED (was 16.2M on 11-13). /data ~135M with 5 backups — prune WATCH.
- Runbook note: source=SignalBarCollector returns 0 logs (stale source name); ingest proven via bars/ingest 201s. signals/poll requires consumer_id param (401/400 without).

## Actions
1. Pre-publish drop persists (BTC/DX scan br>150 vs pub=0 zero skips) — engine-level investigation MANUAL ACTION.
2. DX H1 expiry unacked = EA M1-only-poll pattern (unchanged).
3. /data ~135M 5 backups — prune rotation WATCH.
4. /consumers last_seen staleness artifact — server refresh fix still open.

## Addendum — 10:00 EST run (15:00Z)
- Same TODAY 2 engine, no new signals/closes since 09:00 run. Realized today still -111.97 (3 closes); 0 OPEN, no orphans; bal 5573.07/eq 5573.07.
- 50-window unchanged (35 CONSUMED / 15 EXPIRED); 0 dup fingerprints = fully clean window holding.
- Engine: same pre-publish drop (BTC br=165 / DX br=157-158 / SPX br=6-7 / XAU br=1 → 0, zero skips); WTI session_skipped=424 (design); bars_processed advancing all 5 (ingest proven).
- EA ALIVE via 878x exec + 77x signal polls + 62x syncs / 2000 lines; /consumers age 11489s = staleness artifact (was 7845s at 09:00); poll found=false.
- M1 fresh all 5 (15:00/15:01Z): BTC + DX real variance, XAU/WTI/SPX flat synth-suspect. H1 current-hour 14:00Z all 5 — stall RESOLVED holding.
- Pod 1/1 age 11h restarts 0; compactors Completed. Store 44,498/14.7M (+2.7k/+~1M normal rate); /data ~136M 5 backups — prune WATCH.

## Addendum — 13:01 EST run (18:01Z)
- NEW SPX LONG M1 15:46Z CONSUMED (str 167, ticket 250341871) → TODAY 3 engine (2 CONSUMED / 1 DX H1 11:00Z EXPIRED). New SPX since CLOSED -29.05 (~1h hold).
- 50-window: 36 CONSUMED / 14 EXPIRED (WTI 22 / DX 8 / BTC 8 / SPX 7 / XAU 5); 0 dup fingerprints = fully clean window holding.
- 650 positions: 0 OPEN, no orphans; realized today -141.02 on 4 closes (WTI 250336660 -29.53 / SPX 250341871 -29.05 / WTI 250322352 -62.31 / XAU 250329111 -20.13); bal/eq 5544.02.
- Engine: pre-publish drop persists (BTC br=166 / DX br=160 / SPX br=9 / WTI br=5 / XAU br=1 → 0, zero skips); WTI session_skipped=524 (design); zones healthy.
- SignalTrader: Ingest OK all 5 ("no signal in response") + synth-fill all 8 = 100% SYNTH feed (no MT4 ticks), unchanged.
- EA ALIVE via live per-1s exec + per-5s signal polls (pod tail 18:01:09-16Z), v3.17; /consumers age 3994s last_seen 16:54:23Z = staleness artifact, NOT death; poll found=false.
- M1 fresh all 5 (18:00/17:59Z ~1-2min) SYNTH; H1 current-hour 17:00Z all 5 — stall RESOLVED holding.
- Pod 1/1 Running restarts 0 age 14h; compactors Completed. Store WARN 52,863/17.6M (+8.4k/+2.9M ~2.8k/h normal, under 20MB guard); /data 136.0M 5 backups — prune WATCH.
