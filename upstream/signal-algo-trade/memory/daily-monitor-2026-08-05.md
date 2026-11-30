---
title: daily monitor 2026-08-05
date_modified: 2026-08-05
tags: [daily-monitor, wti, usdindex, timeframe-mismatch, executor, signal-starvation]
related: [LATEST-SUMMARY, daily-monitor-observations, xauusd-signal-ack-gap-2026-06-15, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]
---

# 2026-08-05 Daily Trade Monitor

Full run appended to `logs/daily-trade-monitor.log`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running, 0 restarts (rolled 21:13Z — syncs ADMIN_API_KEY secret, previous workaround no longer needed). Store compacted 21:15Z by manual compactor 20260805: 18,062 lines / 6.5MB. Bar feeds fresh for XAUUSD/BTCUSD/WTI/SPX500 (22:36Z). Executor heartbeating every 5s, config reloaded 18:32 EDT.

## Signals (last 100)
- WTI: 38 CONSUMED / 50 EXPIRED (M1) — healthy flow. Last CONSUMED 16:45:01Z → position 249017573 SHORT @74.462 opened 16:45:03Z (execution verified, ~+0.2 profit, SL 75.047/TP 72.895).
- SPX500: 5 CONSUMED, last 07-31 (3 trading days silent; zones=4, breakouts=0).
- XAUUSD: 3 EXPIRED ever, last 07-24 (12 days — starvation continues; zones=3 breakouts=0).
- USDINDEX: 4 signals today, ALL EXPIRED/CANCELLED — see mismatch below.
- BTCUSD: 0 signals ever (H1 strong-zones since 08-02; 60 breakouts/cycle silently filtered).

## NEW DURABLE FINDING: H1 strategy vs M1 executor poll mismatch
Executor polls `/signals/poll` with `timeframe=M1` for ALL 5 symbols (verified in API access logs). But `USDINDEX_v2026-06-27-h1.pine` and `BTCUSD_v2026-08-02-strong-zones.pine` run **H1**; published H1 signals therefore never match the executor's M1 poll → every USDINDEX signal expires unconsumed (observed 14:14–14:16Z today, matches prior CANCELLED-at-14:00Z pattern from 07-07). Same mechanism will block BTCUSD once it ever emits a signal.

**Fix needed:** executor (or server symbol spec it loads) must poll `timeframe=H1` for USDINDEX and BTCUSD. Config lives in the MT4 executor EA / server symbol spec — not fixable from this monitor prompt. Logged as action item.

## Notes
- ~30s of executor 503s at 21:13:42Z = the API pod rollout window; recovered, no impact.
- USDINDEX bar feed stops at 5pm ET close (last 20:56Z) — expected; DX reopens 8pm ET.
- BTCUSD 60 breakouts → 0 signals with risk/session/dup counters all 0: silent internal filter (MinTP / body confirm) needs investigation in strong-zones pine.
