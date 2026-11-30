---
title: daily monitor 2026-08-11
date_modified: 2026-08-11
tags: [daily-monitor, store-growth, xauusd-silence, spx500-starvation, h1-mismatch, wti]
related: [LATEST-SUMMARY, daily-monitor-2026-08-10, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15]
---

# 2026-08-11 Daily Trade Monitor

System health check run 14:01Z (10:01 EDT). Full entry: `logs/daily-trade-monitor.log`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running, 0 restarts (pod 10h old), compactor cron jobs Completed. Executor-11646892 polling all 5 symbols every ~5s (heartbeats live 14:00Z). Bars fresh for all 5 live symbols (14:00Z M1, USDINDEX 13:59Z). 0 open positions (451 stored, all CLOSED). No signal starvation system-wide: WTI published + executed 3× today.

## WTI pipeline healthy end-to-end (continues)
3 WTI signals today, all CONSUMED and matched to broker orders:
- 01:03Z SHORT @81.181 → ticket 249101613 (CLOSED)
- 10:08Z SHORT @83.074 → ticket 249110365 (CLOSED)
- 11:42Z SHORT @80.973 → ticket 249111853 (CLOSED)
Recent engine cycles: WTI zones=15, breakouts=13, signals=0 between publishes (normal — publish cadence 2-4/day).

## Transient executor error (INFO, no action)
One `GET failed: 5203` at 09:53:58 broker-local during XAUUSD poll; polls recovered immediately (later acks at 10:08Z/11:42Z prove connectivity). 5203 = MT4 no-connection blip.

## XAUUSD silence persists (~113h, WATCH carried)
0 signals since 08-06T01:52Z. Executor online, polls normally. Engine healthy but zones=6, **breakouts=0** this run (dropped from 2 on 08-10, 0 also in 13:55-57Z cycles). No qualifying breakout activity — market not forming them. WATCH: if breakouts stay 0 next run, look at zone params (too strict) rather than consumption path.

## SPX500 starvation (ACTION ITEM carried)
No signal in 8+ trading days (last 07-31T15:43Z CONSUMED). Engine healthy (zones=10, breakouts=2/cycle) → market not forming qualifying breakouts. Cannot auto-tune from monitor; carried since 08-07.

## Store growth recurrence (WARN — recurring 08-06/07/10/11)
44,706 lines / 17.3MB at 14:01Z (16.1MB at 13:02Z earlier run). Growth ~1.2-1.8MB/hr (EA heartbeat logs top driver) → on pace ~38MB before next 04:00Z cron; 20MB breach mid-day. Recommend: second daily cron ~16:00Z or cut EA heartbeat logging. Raw `tail` compaction forbidden (bar warmup).

## Still open (carried)
- USDINDEX/BTCUSD H1-vs-M1 poll mismatch UNFIXED since 08-05: engine publishes H1 (confirmed 13:57Z cycles), executor polls M1 → H1 signals structurally un-consumable. MANUAL: EA polls without timeframe or per-symbol H1.
- BTCUSD strong-zones: 0 fresh signals since 08-02 deploy (B1 watch, rollback candidate 08-16). BTCUSD H1 engine scans breakouts=17/cycle.
- USDINDEX: last signal 08-05 CANCELLED — same H1 mismatch root cause.

## Notes
- Poll endpoint requires `consumer_id` (e.g. `executor-11646892`); plain poll returns `{"error":"consumer_id is required"}`.
- Positions endpoint: `open_count` null; use `count` and `status != "CLOSED"`.
- Executor broker clock = UTC−4; logs use broker-local timestamps.
