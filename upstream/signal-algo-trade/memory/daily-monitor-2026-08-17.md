---
title: daily monitor 2026-08-17
date_modified: 2026-08-17
tags: [daily-monitor, wti-healthy, xauusd-silence, spx500-starvation, usdindex-silence, btcusd-warmup, monitor-method]
related: [LATEST-SUMMARY, daily-monitor-2026-08-14, daily-monitor-observations, unified-ea-v3-2026-08-11, deployment-2026-08-11-btcusd-rollback, signals-jsonl-compaction-procedure-2026-06-15]
---

# 2026-08-17 Daily Trade Monitor

Run at 13:05Z (09:05 EDT). Full entry: `logs/daily-trade-monitor.log`.

## Status — all core systems green, no fixes needed
signal-api-77dd44497f-hk8vp 1/1 Running 0 restarts (7h58m). Compactor cron ran 04:00Z today (signals-compactor-29782320 Completed). SignalTrader EA v3 online: config reloads ~5min, ingests all symbols/min, polls all 5 symbols every ~5s (last @13:02:30Z), position syncs every ~15s. Bars fresh all 5 symbols (12:59Z, age <3min). Store 8.2MB / 24,978 lines (post-04:00Z compaction, ~0.5MB/hr growth).

## WTI pipeline healthy end-to-end — LIVE OPEN POSITION
Last signal **2026-08-17T10:55Z WTI SHORT CONSUMED**, entry 81.819. Matching OPEN position **ticket 249178980 WTI SHORT open_price 81.826 @10:55:01Z** (1 of 455 stored positions). Direct proof EA executed the signal. No global signal starvation.

## Per-symbol silences (all carried, engine logging every minute)
| Symbol | Last signal | Trading days silent | Engine today |
|---|---|---|---|
| WTI | 2026-08-17 CONSUMED | 0 | zones=19 breakouts=12 session_skipped=656 signals=0 (session filter aggressive but firing) |
| XAUUSD | 2026-08-06 EXPIRED | 7 | zones=4 breakouts=0 → market not qualifying |
| USDINDEX | 2026-08-05 CANCELLED | 8 | H1 zones=12 breakouts=30 signals=0 (pre-publish suppressed) |
| SPX500 | 2026-07-31 CONSUMED | 12 | zones=8 breakouts=0 |
| BTCUSD | 0 signals ever | n/a (warmup) | H1 bars=394 < 600 bootstrap, zones=9 breakouts=25 signals=0 |

History window is API-capped at 100 signals (retrieved 07-13→08-17): WTI=83, XAUUSD=7, SPX500=5, USDINDEX=5, BTCUSD=0. Status counts: CONSUMED=57, EXPIRED=41, CANCELLED=2, ACTIVE=0.

## Notes / monitor-method updates
- Log sources: `SignalLoader`/`SignalExecutor`/`SignalBarCollector` return 0 — live sources are `SignalTrader` (EA) + `api-strategy-engine`. **`/signals/history` returns max 100.**
- Poll requires `consumer_id=executor-11646892`; plain poll → `consumer_id is required`. Positions `open_count` is null; open = `status != CLOSED`.
- Executor polls `timeframe=M1` for ALL symbols incl USDINDEX/BTCUSD (H1 strategies). 08-11 claimed server auto-detects H1 (server.go:700-708), but no H1 signal has been consumed since 08-05 to confirm — H1 consumption path still unverified (carried, MT4-side).
- XAUUSD all 7 stored signals EXPIRED never acked (overnight gap) — verify EA XAUUSD risk/entry, carried.

## Actions
None auto-fixed. Carried MANUAL: XAUUSD risk/entry verification, USDINDEX/BTCUSD H1 consumption verification (EA config), watch BTCUSD 600-bar warmup. No store compaction needed.

## Second run 2026-08-17T14:03Z (10:03 EDT) — delta vs 13:05Z
- All statuses unchanged green; full entry appended to `logs/daily-trade-monitor.log`.
- **Engine generated another WTI signal at 13:56Z but `risk_skipped=1`** — healthy duplicate/risk protection while WTI SHORT (ticket 249178980) is still OPEN. Not a fault; confirms risk layer works.
- Engine logs show USDINDEX & BTCUSD correctly on `timeframe=H1`; USDINDEX breakouts=30/signals=0, BTCUSD zones=9/breakouts=25/signals=0 at warmup 395/600 bars.
- 2 transient GET 5203 poll errors @13:34Z (Cloudflare edge) — recovered, no persistence, not flagged.
- Store grew 8.2→8.8MB / 24,978→26,671 lines since morning run (+0.12MB/hr, growth slowing). Still WATCH, no compaction.

## Monitor-method notes (docs drift from prompt)
- `/api/v1/signals/history` caps at **100** (limit=50 returns 50); signal counts by symbol skew to whoever traded most recently (WTI). Do not infer per-symbol health from this cap alone.
- Log sources `SignalBarCollector` and `SignalExecutor` **no longer exist** — use `SignalTrader` (EA) + `api-strategy-engine`.
- Poll endpoint needs `consumer_id=executor-11646892` (and symbol/timeframe/strategy_id/max_age_seconds); plain poll → "consumer_id is required".
- `positions.open_count` is null — open = `status != "CLOSED"`.
## Third run 2026-08-17T17:06Z (13:06 EDT) — delta vs 14:03Z
- All core systems green; no fixes. Full entry: `logs/daily-trade-monitor.log`.
- **Engine published=0 across the entire 1h45m window (15:17–17:02Z)** for all 5 symbols — longest zero-signal stretch since the WTI 10:55Z trade. WTI session_skipped up to 740/cycle (74,692 in window) = TradingSession filter is the dominant limiter. BTCUSD/USDINDEX breakouts>0 with all skip counters 0 → suppressed pre-publish (confirmation/TP/zone logic). XAUUSD/SPX500 zones>0 but breakouts=0.
- **NEW WARN: USDINDEX M1 bar feed stale** — latest bar 16:55Z, ~6min old at 17:01Z; EA USDINDEX ingest last seen 16:57:09Z (4+min gap) while other symbols stayed current. Monitor next cycle; active session (Mon 13:05 EDT), not market-closed.
- **Store growth accelerating:** 8.8→10.4MB / 26,671→31,646 lines since 14:03Z (+0.55MB/hr, up from 0.12MB/hr). Still under 20MB flag; compactor cron 04:00Z daily. WATCH — if growth persists at 0.55MB/hr, 20MB hit ~6AM 08-18, compactor will contain it.
- Signal statuses (last-50 cap): CONSUMED=41 EXPIRED=7 CANCELLED=2 ACTIVE=0. Carried silences updated: XAUUSD 11 td, SPX500 17 td, USDINDEX 12 td, BTCUSD H1 warmup 398/600.
- OPEN WTI SHORT 249178980 still open ~6h, matches last CONSUMED signal — no orphan.
