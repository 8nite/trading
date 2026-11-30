---
title: daily monitor 2026-08-12
date_modified: 2026-08-12
tags: [daily-monitor, xauusd-silence, spx500-starvation, h1-mismatch, store-growth, wti-risk-skip]
related: [LATEST-SUMMARY, daily-monitor-2026-08-10, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15, unified-ea-v3-2026-08-11]
---

# 2026-08-12 Daily Trade Monitor

Three runs today: 13:00Z (09:00 EDT), 14:00Z (10:00 EDT), 17:01Z (13:01 EDT). Full entries: `logs/daily-trade-monitor.log`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running 0 restarts (pod 10h old; compactor cron ran 04:00Z). Executor EA v3.02 (SignalTrader source) ingests all 5 symbols every minute, config reloads every 5 min, polls @5s. Bars fresh all 5 symbols (14:00Z M1, age 1-2 min). Store 8.5MB/25,702 lines at 14:01Z.

## WTI pipeline healthy end-to-end (continues)
WTI SHORT @12:39:02Z → zero-latency ingest consume → Order placed Ticket=249130579 @82.293 SL=82.892 TP=80.740 lots 0.07 → acked. Position still OPEN at 14:01Z, profit +4.64. 36/36 WTI signals in 50-window CONSUMED.

## NEW: WTI risk_skipped while position open
Engine cycles 13:55-57Z: WTI signals=1 published=0 risk_skipped=1 per cycle — breakout generated but risk filter skipped, likely max-1-position-per-symbol rule with 249130579 open. Expected behavior, INFO not failure.

## XAUUSD silence persists (~6 days, WATCH carried)
0 signals since 08-06T01:52Z; 4/4 in 50-window EXPIRED (7/7 EXPIRED ever incl. earlier window). Zones=5 today (was 6-8 on 08-10/11, 3 at 13:00Z run — fluctuating, not collapsing), breakouts=0 → market not qualifying. Still open question: 08-06 signals expired while EA online/ingesting — verify XAUUSD in executor trade whitelist (MANUAL).

## SPX500 starvation (ACTION ITEM carried)
No signal in ~8 trading days (last 07-31T15:43Z CONSUMED). Engine healthy (zones=14, breakouts=2/cycle) → market not forming qualifying breakouts.

## Store growth recurrence (WARN — recurring 08-06/07/10/11/12)
25,702 lines / 8.5MB at 14:01Z, up from 8.0MB at 13:00Z (~+0.5MB/hr). Projects ~16-19MB before next 08-13 04:00Z cron. EA heartbeat/ingest logs (~5s × 5 symbols) top driver. Recommend: manual SOP compaction before breach, 2nd daily cron ~16:00Z, or cut EA heartbeat logging. Raw `tail` compaction forbidden.

## Still open (carried)
- USDINDEX/BTCUSD H1-vs-M1 poll mismatch UNFIXED since 08-05: engine publishes H1 (confirmed @14:01Z), executor polls M1 → H1 signals structurally un-consumable (USDINDEX 5/5 EXPIRED/CANCELLED ever, BTCUSD 0 signals ever). MANUAL: EA polls without timeframe or per-symbol H1.
- BTCUSD strong-zones: 0 fresh signals since 08-02 deploy (B1 watch, rollback to v2026-05-28-h1 if still 0 in ~2 weeks).

## Notes
- Log source for EA is now `SignalTrader` (ea_version 3.02); `SignalExecutor`/`SignalBarCollector` source names return 0 logs — old source naming obsolete.
- Poll endpoint requires `consumer_id`; plain poll returns 400 `{"error":"consumer_id is required"}`.
- Positions endpoint: `open_count` null; open = `status != "CLOSED"` (452 stored, 1 OPEN).

## Run 3 (17:01Z / 13:01 EDT) — all core systems still healthy
- Same profile: WTI position 249130579 still OPEN ~4.4h (no new signals published since 12:39Z → no new orders). Engine cycles all 5 symbols @17:00Z, all skip counters 0; XAUUSD still zones=5 breakouts=0.
- Store crossed 10MB: 30,864 lines / 10.2MB @17:01Z (+0.57MB/hr since 14:01Z) — projects ~14MB before 08-13 04:00Z cron, still under 20MB flag. Backups 08-09..08-12 present on PVC.
- No new failure classes; no fixes applied. Carried actions unchanged (XAUUSD ~4-5 trading days silent WATCH, SPX500 8 trading days, USDINDEX since 08-05, BTCUSD 0 signals, store 2nd compaction if >20MB).
- NOTE: 08-11 LATEST-SUMMARY corrected the H1/M1 blocker — server auto-detects H1 strategies (server.go:700-708), so H1 signals are consumable; mismatch entry kept only as historical note.
