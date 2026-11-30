---
title: daily monitor 2026-08-06
date_modified: 2026-08-06
tags: [daily-monitor, xauusd, executor-gap, store-growth, compaction, wti, ttl-fix]
related: [LATEST-SUMMARY, xauusd-signal-ack-gap-2026-06-15, daily-monitor-2026-08-05, signals-jsonl-compaction-procedure-2026-06-15, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]
---

# 2026-08-06 Daily Trade Monitor

Full run appended to `logs/daily-trade-monitor.log`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running, 0 restarts, image `ttl-publish-time-fix-20260805e` (H1 TTL fix from 08-05 confirmed live). Store auto-fixed this run: 23.3MB/61,394 lines → 7.8MB/21,743 lines via manual compactor job `signals-compactor-manual-20260806` (13:04Z, SOP-validated: backup+MD5+sanity+atomic mv). Post-compaction recovery verified: bars_total=1004 WTI/XAUUSD, engine scanning all 5 symbols, executor polling every 5s. Bar feeds fresh (13:00Z at 13:01Z check). WTI execution verified end-to-end: signal 09:22:09Z → acked 09:22:09.9Z → ticket 249032277 SHORT @74.386 → closed 10:21:49Z by SL 75.004 (profit −4.52).

## XAUUSD: strategy RECOVERED from 12-day silence, but 4/4 signals EXPIRED unconsumed
XAUUSD generated 4 LONG signals overnight (00:37, 01:28, 01:34, 01:52Z; strengths 160/341/370/335 — three well above the historical ≥170 ack threshold from the 06-15 ack-gap analysis). ALL EXPIRED with zero ack. Evidence: EA was not polling during 00:37–01:57Z (any poll within the 5-min TTL would have consumed strength-370 signals). EA config reloads at 08:52Z/08:57Z today. Conclusion: MT4 terminal/EA offline during that overnight window. MANUAL action: verify MT4 terminal connectivity/EA state 00:30–02:00Z; pattern matches open issue xauusd-signal-ack-gap-2026-06-15 (still status: open).

## NEW DURABLE FINDING: store growth rate ~1.5MB/hr — weekly compactor cadence insufficient
Compacted to 7.8MB at 13:04Z; at 13:01Z (16h post-08-05 compaction) it was already 23.3MB (61,394 lines). Growth ≈ 2,650 lines/hr ≈ 1.5MB/hr. Drivers: executor heartbeat log entries (~5s × 5 symbols → ~86k/day) + bar ingests (10 symbols × 1440/day). The SOP's 1.2MB/day baseline is stale. signals-compactor cronjob is weekly (Sun 04:00Z) → file exceeds 20MB flag within ~16h of any compaction. ACTION: change cron to daily (Sun-Sat 04:00Z) or reduce EA heartbeat logging; do NOT use raw tail (SOP forbids).

## Signals today (2026-08-06 UTC)
- WTI: 1 CONSUMED (09:22Z, executed, SL loss −4.52). Cadence below typical 3-6/day; 13:07Z scan generated=1 published=0.
- XAUUSD: 4 EXPIRED (see above).
- USDINDEX: 13:07Z scan generated=1 published=0; last published 08-05T22:45 CANCELLED. H1-vs-M1 poll mismatch still unfixed (executor polls M1 for all symbols; USDINDEX/BTCUSD run H1) — carried from 08-05.
- BTCUSD: 0 signals ever on strong-zones (61 breakouts/cycle, 18 zones, all silently filtered). B1 watch continues.
- SPX500: 4 trading days silent (last 07-31; zones=11 breakouts=0).

## Notes
- `since` param works on /api/v1/logs (RFC3339); `from` does not (400). Store retains logs 1h post-compaction.
- PVC mount probes from busybox pods intermittently fail ("/data not found", no FailedMount event) — unreliable for store inspection; use the compactor job pattern instead.
- Compactor job pruned 1 old backup (kept 4).
