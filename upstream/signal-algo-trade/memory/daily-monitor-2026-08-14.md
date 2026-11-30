---
title: daily monitor 2026-08-14
date_modified: 2026-08-14
tags: [daily-monitor, wti-healthy, xauusd-silence, spx500-starvation, store-growth]
related: [LATEST-SUMMARY, daily-monitor-2026-08-13, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15, unified-ea-v3-2026-08-11]
---

# 2026-08-14 Daily Trade Monitor

Run at 14:02Z (10:02 EDT). Full entry: `logs/daily-trade-monitor.log` (two runs today: 09:01Z + 14:02Z).

## Status
All core systems healthy: signal-api-7ff5f457b-57nld 1/1 Running 0 restarts (10h, no crash — deployment-age). Compactor cron ran 04:00Z. SignalTrader EA (v3.02) ingests all 5 symbols every minute, polls every 5s, syncs positions every ~15s (last @14:01:03Z). Bars fresh (1-3 min) all symbols. Store 9.1MB / 26,832 lines (re-accumulating ~0.5MB/hr post-04:00Z compaction).

## WTI pipeline healthy end-to-end (continues)
Last signal 2026-08-13T18:03Z WTI SHORT CONSUMED (acked 0.4s), trade 249146641 closed 08-13T15:15:37Z. 41/50 signals in window CONSUMED. 0 open positions of 453 stored. No global starvation.

## Per-symbol silences (all carried, engine healthy)
- **XAUUSD: 6 trading days** (last 08-06T01:52Z EXPIRED). Zones=6 breakouts=1/cycle — market not qualifying. All 7 XAUUSD signals in store EXPIRED never acked — MANUAL: verify EA XAUUSD risk/entry config.
- **SPX500: 10 trading days** (last 07-31T15:43Z CONSUMED). Zones=14 breakouts=1/cycle, no skips.
- **USDINDEX: 7 trading days** (last 08-05 CANCELLED). H1 zones=14 breakouts=29/cycle, signals=0. 13:00Z H1 bar generated 1 signal, suppressed pre-publish (SHORT-only + stale-signal TTL filter, server.go:272-285 — designed behavior).
- **BTCUSD: 0 signals ever** (H1, bars=370 < 600 bootstrap — warmup continues, WATCH).

## Store growth recurrence (WARN — recurring)
26,832 lines / 9.1MB @14:02Z (+1.4k lines since 09:01Z). Under 20MB flag but > 10k-line guide. ~0.5MB/hr → ~16MB projected before 08-15 04:00Z cron. Recommendation (carried): 2nd daily compaction ~16:00-20:00Z only if >20MB; heartbeat-logging cut would slow recurrence. Raw `tail` compaction forbidden.

## Notes
- EA log source is `SignalTrader`; `SignalExecutor`/`SignalBarCollector` return 0 logs (obsolete naming).
- Poll endpoint requires `consumer_id` (executor-11646892); plain poll returns `{"error":"consumer_id is required"}`. Positions `open_count` is null — open = `status != "CLOSED"`.
- Engine scan summary `signals_generated>0` with `published=0` = stale-signal TTL filter dropping re-emitted old breakouts — designed, not a fault (confirmed 08-13).
- No new failure classes; no fixes applied.
