---
title: daily monitor 2026-08-18
date_modified: 2026-08-18
tags: [daily-monitor, xauusd-resolved, wti-healthy, social-svc-watch, spx500-starvation, usdindex-silence, btcusd-warmup, store-contained]
related: [LATEST-SUMMARY, daily-monitor-2026-08-17, daily-monitor-observations, unified-ea-v3-2026-08-11, deployment-2026-08-11-btcusd-rollback]
---

# 2026-08-18 Daily Trade Monitor

Run at 17:05Z (13:05 EDT). Full entry: `logs/daily-trade-monitor.log`.

## Status — all core systems green; XAUUSD starvation RESOLVED; one new WATCH

signal-api-77dd44497f-sj7qk 1/1 Running 0 restarts (13h). Compactor 04:00Z job completed (signals-compactor-29783760). SignalTrader EA v3 online: ingests all 5 symbols per minute, "Instruments loaded" config reload every 5min (normal). All 5 live symbols' M1 bars fresh ≤2min (16:59–17:00Z @17:01Z). Store **10.2MB / 30,333 lines** — contained below yesterday's 10.4MB/31,646 by the 04:00Z compaction; no action until >20MB.

## XAUUSD 7-day starvation BROKEN — signal generated AND consumed AND closed

- **2026-08-18T12:26Z XAUUSD LONG @4395.05 CONSUMED** — source `api-strategy-engine`, engine sr-breakout v1, strength=690, tier=MAJOR, metadata `collector_id: executor-11646892`.
- Matching position **ticket 249194530 XAUUSD LONG CLOSED @4395.34** (~0.29 spread/slip vs 4395.05). Trade opened and closed same day.
- First XAUUSD signal since 08-06 (all prior 7 signals EXPIRED, never acked — that gap is now closed end-to-end). Engine today: zones=3 breakouts=2 — market finally qualified.
- XAUUSD no longer a starvation; remove from carried list.

## NEW WATCH — social-svc WTI LONG signal active 15h+, never delivered via poll

- **2026-08-18T01:45Z WTI LONG @84.056** (SL 83.9523, TP 84.2634, expires 08-20) — `source: social-svc`, metadata `social_engine=svc-v1, social_atr=0.0691, social_polarity=0.2667, social_volume_ratio=6.154, social_msgs=60`.
- Status ACTIVE (never acked) after 15h. **Poll returns null** with AND without consumer_id — this signal is NOT deliverable through the executor poll path.
- Likely a new/experimental social-sentiment source whose consumption path is not wired to the executor (or intentionally non-trading). Verify whether social-svc signals SHOULD be traded — MANUAL.
- WTI engine pipeline otherwise healthy (yesterday's SHORT CONSUMED + OPEN position closed since; no OPEN now).

## Per-symbol silences (all carried except XAUUSD)

| Symbol | Last signal | Trading days silent | Engine today (17:00Z) |
|---|---|---|---|
| WTI | 2026-08-18 01:45Z social ACTIVE (unexecuted) | 0 engine | zones=15 breakouts=6 session_skipped=615 signals=0 (session filter dominant) |
| XAUUSD | **2026-08-18 12:26Z CONSUMED** | **0 — RESOLVED** | zones=3 breakouts=2 signals=0 |
| USDINDEX | 2026-08-05 CANCELLED | ~9 | H1 zones=13 breakouts=31 signals=0 (pre-publish suppressed; H1 consumption path unverified) |
| SPX500 | 2026-07-31 CONSUMED | ~12 | zones=14-17 breakouts=0 (concept PF~0.50) |
| BTCUSD | 0 signals ever | n/a warmup | H1 bars=422 < 600 bootstrap, zones=13 breakouts=26 signals=0 |

History (API-capped 100): WTI=82, XAUUSD=8, SPX500=5, USDINDEX=5, BTCUSD=0. Last-50 statuses: CONSUMED=40, ACTIVE=1, EXPIRED=7, CANCELLED=2.

## Notes / monitor-method (unchanged from 08-17)
- Log sources: `SignalTrader` (EA) + `api-strategy-engine` live; SignalExecutor/SignalBarCollector return 0. `/signals/history` caps at 100.
- Poll needs `consumer_id=executor-11646892`; positions `open_count` null (open = status != CLOSED).
- Transient XAUUSD WebRequest 5203 @16:32:12Z — single occurrence, next cycle fine (Cloudflare edge, known).

## Actions
None auto-fixed. Carried MANUAL: USDINDEX/BTCUSD H1 consumption verification (MT4-side), SPX500 concept review, BTCUSD 600-bar warmup watch. **NEW MANUAL: social-svc signal consumption path (WTI LONG 01:45Z unacked, not poll-deliverable).** No store compaction needed (compactor 04:00Z containing growth).
