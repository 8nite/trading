---
title: daily monitor 2026-08-13
date_modified: 2026-08-13
tags: [daily-monitor, xauusd-silence, spx500-starvation, store-growth, wti-trade]
related: [LATEST-SUMMARY, daily-monitor-2026-08-12, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15, unified-ea-v3-2026-08-11]
---

# 2026-08-13 Daily Trade Monitor

Run at 13:01Z (09:01 EDT). Full entry: `logs/daily-trade-monitor.log`. The 09:00Z (05:00 EDT) run did not complete — this run supersedes it.

## Status
All core systems healthy: signal-api-7ff5f457b-4khqf 1/1 Running 0 restarts, pod recreated since 08-12 (~4h42m old — deployment rollout, not a crash). Compactor cron ran 04:00Z. SignalTrader EA ingests all 5 symbols every minute; bars fresh (12:59Z, age 2 min). Store 7.8MB / 23,523 lines (reset by 04:00Z compaction from 10.2MB/30,864 @08-12 17:01Z).

## WTI pipeline healthy end-to-end (continues)
New WTI SHORT signal 2026-08-13T10:27:01Z CONSUMED → position 249146641 OPEN @80.693 (10:27:00Z, age ~2.5h). 41/50 signals in window CONSUMED (36 WTI, 5 SPX500, USDINDEX 5 [EXPIRED/CANCELLED], XAUUSD 4 [EXPIRED]). No starvation at system level.

## Per-symbol starvations (all carried, engine healthy)
- **XAUUSD: 5 trading days** (last 08-06T01:52Z EXPIRED). Zones=6 breakouts=1 today vs 5/0 yesterday — slight recovery, market not qualifying. WATCH.
- **SPX500: 9 trading days** (last 07-31T15:43Z CONSUMED). Zones=13 breakouts=2/cycle, no skips.
- **USDINDEX: 6 trading days** (last 08-05 CANCELLED). H1 zones=14 breakouts=27, signals=0. H1 signals consumable per 08-11 correction (server auto-detect server.go:700-708).
- **BTCUSD: 0 signals in store ever** (H1, 83 total WTI etc.). NEW observation: BTCUSD H1 bars_total=345 < bootstrap 600 — possible partial warmup; 21 breakouts/cycle signals=0. WATCH.

## Store growth recurrence (WARN — recurring)
23,523 lines / 7.8MB @13:01Z, growth ~0.5MB/hr resumed post-04:00Z compaction. Projects ~13-16MB before next 08-14 04:00Z cron — under 20MB flag but lines > 10k. Recommend: 2nd daily cron ~16:00Z or cut EA heartbeat logging. Raw `tail` compaction forbidden.

## Notes
- EA log source is `SignalTrader` (ea v3.02); `SignalExecutor`/`SignalBarCollector` source names return 0 logs (obsolete naming).
- Poll endpoint requires `consumer_id`; positions `open_count` null, open = `status != "CLOSED"` (453 stored, 1 OPEN).
- Executor-side logging not visible in API log store; EA health inferred from CONSUMED statuses + positions/sync (last @13:01:10Z).
- No new failure classes; no fixes applied. Carried: XAUUSD/SPX500/USDINDEX/BTCUSD silence, store 2nd compaction if >20MB.

## 17:00Z run (13:00 EDT) — addendum
- **WTI trade closed**: position 249146641 SHORT opened 10:27Z @80.693, CLOSED 2026-08-13T15:15:37Z (4h48m). 0 OPEN positions of 453 stored.
- **Store**: 10.0MB / 29,948 lines @17:01Z (+1.6MB/+4,627 since 14:03Z). Over 10k-line guide, under 20MB action threshold. ~0.5MB/hr growth projects ~17-18MB before 04:00Z cron — borderline; 2nd daily compaction or heartbeat-log cut recommended if >20MB.
- **Engine anomaly explained**: scan summary `signals_generated>0` (WTI 5, USDINDEX 1) with `published=0` is the stale-signal TTL filter (server.go:272-285) dropping re-emitted old breakouts each cycle — designed behavior, not a fault. USDINDEX 16:00Z H1 bar generated 1 signal, suppressed pre-publish (SHORT-only + stale filter).
- All other checks PASS: bars fresh 17:00Z (age 1 min) all 5 symbols; EA polls 5s + sync 15s (k8s logs @17:01Z); pod 8h 1/1 Running 0 restarts; compactor last ran 04:00Z.
- Carried silences unchanged: XAUUSD 5 td, SPX500 9 td, USDINDEX 6 td, BTCUSD 0 ever.
