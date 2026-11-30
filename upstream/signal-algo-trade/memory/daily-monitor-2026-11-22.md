---
date_modified: 2026-11-22
tags: [daily-monitor, execution, store, pre-publish-drop, weekend]
status: active
related: [LATEST-SUMMARY]
---

# Daily monitor — 2026-11-22 01:13Z (Sat night / Fri 20:13 EST, weekend)

No starvation (all 5 symbols active Fri 11-20; Sat/Sun = market-closed weekend). EA healthy, 3 OPEN match Friday acks, Friday realized +273.74. **Store FAIL 23.9M still over 20MB guard — MANUAL compaction pending since 11-20.**

## Checks

- History (50): latest XAU LONG M1 11-20 21:02Z CONSUMED str 670; XAU 12 / SPX 23 / DX 9 / BTC 3 / WTI 3; 39 CONSUMED / 11 EXPIRED. All symbols ≤1 trading day.
- Engine: scans all 5/30s; SPX br=16 / DX br=86 / BTC br=57 / XAU br=2 → signals=0 published=0, all skips 0 = pre-publish drop intermittent (Friday DID publish). WTI zones=0 cycles=0.
- Ingest: `SignalBarCollector` log source = stale name (0 rows); use `SignalTrader`. 100% synth fills, no MT4 ticks.
- EA: 39/50 CONSUMED; consumers age 5s FRESH v3.17 bal 5541.01/eq 5538.84; live per-1s exec + per-5s signal polls all 5 M1. SignalExecutor /logs empty (known gap).
- Poll: found=false with `?consumer_id=` (plain poll 400 = consumer_id required).
- Positions: 694 total, 3 OPEN match Friday acks (BTC SHORT 19:00Z, SPX LONG 21:01Z, XAU LONG 21:03Z, <30h, no orphans). 0 closes 11-21/11-22 (weekend). 11-20: 17 closes +273.74.
- Bars: M1 fresh 01:10Z all 5 (~1-2min). H1 11-20 21:00Z all 5 (~28h) = weekend INFO, not failure.
- Pods: 1/1 Running restarts 0 age 21h; compactors Completed.
- Store: 64,299 lines / 23.9M FAIL (>20MB); /data 5 backups incl stale Sep. DO NOT restart (RAM-served).
- Dup-publish: 2 DX H1 signal_time pairs in 50-window (M1-only-poll pattern, known).

## Actions

- MANUAL structured compaction P1 (queued since 11-20): preserve ≥1000 bars/feed/TF + active/acks/positions/logs; raw `tail -5000` FORBIDDEN. Next compactor 04:00Z may trim — verify.
- Pre-publish drop: ongoing investigation (intermittent).
- Prune /data Sep-stale backup WATCH. OrderSend-130 DX H1 watch (from 11-20).

Full log: `logs/daily-trade-monitor.log` (`=== 2026-11-22T01:13:00-05:00 ===`).
