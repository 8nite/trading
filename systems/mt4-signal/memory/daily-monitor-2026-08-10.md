---
title: daily monitor 2026-08-10
date_modified: 2026-08-10
tags: [daily-monitor, store-growth, xauusd-silence, spx500-starvation, h1-mismatch, wti]
related: [LATEST-SUMMARY, daily-monitor-2026-08-07, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15]
---

# 2026-08-10 Daily Trade Monitor

System health check run 13:01Z. Full entry: `logs/daily-trade-monitor.log`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running, 0 restarts (pod 9h old — daily compactor cron ran 04:00Z, backup 08-10 04:00Z auto-created). Executor-11646892 polling all 5 symbols every ~5s, heartbeats live to 13:01:18Z, positions/sync at 13:01:19Z. Bars fresh for all 5 live symbols (13:00Z M1, USDINDEX 12:59Z). 0 open positions (447 stored, all CLOSED). No signal starvation system-wide: WTI published + executed 07:26Z (ticket 249071870, since closed).

## WTI pipeline healthy end-to-end (continues)
WTI signal 07:26Z SHORT @77.433 → acked 07:26:06Z → ticket 249071870 CLOSED @77.46. Engine per-minute cycles: WTI zones=15-16, breakouts=7, signals=0 on recent cycles (filters/dedup — publish cadence 2-4/day is normal). 42+ CONSUMED of 83+ in store.

## XAUUSD silence persists (~95h, WATCH carried)
0 signals since 08-06T01:52Z (7/7 EXPIRED in the 50-signal window). Executor is online and polls XAUUSD normally (root cause of the 08-06 ack-gap — EA offline — is resolved). Zones healthy (7-8/cycle, breakouts=2). Signals only fire on 1M close outside dense zone; weekend + early Monday session may simply not qualify. WATCH: re-check zones if silence persists through this week's full sessions.

## SPX500 starvation (ACTION ITEM carried)
No signal in 5+ trading days (last 07-31T15:43Z CONSUMED). Engine healthy (zones=9-11, breakouts=1/cycle) → market not forming qualifying breakouts. Cannot auto-tune from monitor; carried since 08-07.

## Store growth recurrence (WARN — recurring 08-06/08-07/08-10)
41,141 lines / 15.9MB at 13:00Z, up from 8.76MB post-08-07 17:02Z manual compaction. Daily 04:00Z cron compactor ran today. Growth ~1.4MB/hr (EA heartbeat logs ~5s × 5 symbols are top driver) → projects >20MB mid-day, before next 08-11 04:00Z cron. Recommend: manual SOP compaction before breach, or second daily cron ~16:00Z, or cut EA heartbeat logging. Raw `tail` compaction forbidden (bar warmup).

## Still open (carried)
- USDINDEX/BTCUSD H1-vs-M1 poll mismatch UNFIXED since 08-05: `PollLatest` filters on timeframe (`file_store.go:623`), executor polls M1, engine publishes H1 → H1 signals structurally un-consumable (all EXPIRED/CANCELLED). MANUAL: EA polls without timeframe or per-symbol H1.
- BTCUSD strong-zones: 0 fresh signals since 08-02 deploy (B1 watch, next step rollback to v2026-05-28-h1 if still 0 in ~2 weeks). BTCUSD H1 engine scans 42 breakouts/cycle.

## Notes
- Poll endpoint requires `consumer_id` (e.g. `executor-11646892`); plain poll returns `{"error":"consumer_id is required"}`.
- Positions endpoint: key is `count` (447), `open_count` null; open = `status != "CLOSED"`.
- Bar collector broker clock = UTC−4 (09:00 broker = 13:00Z); latest bar 12:59Z uploaded 09:00:01 broker = fresh.
- Ingest `live_strategy_enabled=false` for GBPUSD/USDJPY/EURUSD = INFO (no strategy files, not in live scope).
