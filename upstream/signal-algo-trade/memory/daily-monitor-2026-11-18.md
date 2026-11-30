---
title: Daily monitor 2026-11-18
date_modified: 2026-11-18
tags: [daily-monitor, execution, signal-generation]
status: active
related: [memory/daily-monitor-2026-11-17.md]
---

# Daily monitor 2026-11-18 (10:05 EST run)

Execution HEALTHY: WTI M1 CONSUMED with matching OPEN position. No starvation (all <=1 day). H1 RESOLVED holding 4th day all 5. Store WARN 49,470/17.5M (normal rate, under guard).

## Signals (TODAY 3 rows, no starvation)
- WTI LONG M1 10:03Z CONSUMED sig_20261118T100300_59747fa7fd99 str 245, pub 10:03:01Z, position OPEN ticket 250367199 (lots 0.44)
- DX LONG H1 09:00Z EXPIRED str 13 + DX LONG H1 07:00Z EXPIRED str 73 (EA M1-only-poll pattern)
- 50-window: 32 CONSUMED / 18 EXPIRED (WTI 13 / DX 14 / SPX 10 / BTC 7 / XAU 6); 4 dup groups, none today (single-published)
- Most-recent/symbol: WTI today 10:03Z, DX today 09:00Z, SPX 11-17, BTC 11-17, XAU 11-17 — all within 1 day

## Engine
- Scans all 5/30s. Zones XAU 5 / BTC 4 / DX 8 / WTI 14 / SPX 7 healthy.
- Breakouts BTC 58 / DX 100 / SPX 12 / WTI 6 / XAU 1 -> signals 0 published 0, zero non-session skips = pre-publish drop persists (intermittent — today's WTI + DX H1s DID publish).
- WTI session_skipped=255 (design, 15:01Z out of 0300-1100Z window). Ingest "OK (no signal in response)" all 5 = quiet minute, not failure.
- Runbook note (re-confirmed): source=SignalBarCollector returns 0 logs (stale name, use SignalTrader); bare signals/poll 400s, requires ?consumer_id=.

## EA / positions
- ALIVE: /consumers executor-11646892 age 6s FRESH, EA v3.17, bal 5359.15/eq 5351.92 + per-1s exec polls + positions/sync in pod tail.
- SignalExecutor /logs empty (known gap). Poll (consumer_id) found=false, no stale ACTIVE.
- 662 positions: 2 OPEN match acks (BTC SHORT 250359764 ~20h -2.18 + WTI LONG 250367199 fresh -5.02), no orphans.
- Realized today 0.00 (0 closes). 11-17 full: -128.93 on 9 closes.

## Bars / pods / store
- M1 fresh all 5 (~0-1min, 15:00/15:01Z); real variance 4/5, SPX500 M1 single-bar FLAT 7363.6x4 (synth-suspect, watch).
- H1 14:00Z all 5 = current closed hour — stall RESOLVED holding 4th day.
- Pod 1/1 Running restarts 0 age 11h; compactors Completed.
- Store WARN 49,470/17.5M (+7.5k/+3.3M normal rate, under 20MB guard, expect 04:00Z trim); /data 130.8M with 4 backups (11-15..11-18) — prune WATCH.

Full log: logs/daily-trade-monitor.log === 2026-11-18T10:05:00-05:00 ===.

---

# Daily monitor 2026-11-18 (13:05 EST run, addendum)

Execution STRONGEST: 5/5 ackable CONSUMED acked sub-second (0.4-0.8s). No starvation (all <=1 day). H1 RESOLVED holding all 5 current-hour. Store FAIL 60,478/21.5M OVER 20MB guard — MANUAL compaction queued.

## Signals (TODAY 8 rows, no starvation)
- SPX SHORT M1 16:18Z CONSUMED sig_20261118T161700_400234cae04d str 102, pub 16:18:00Z, ack 16:18:00Z (~0.4s) ticket 250370835 (since CLOSED -29.37)
- SPX SHORT M1 16:17Z EXPIRED str 88 (1-min-apart pair with 16:18Z — NEW dup-publish, EA grabbed second)
- SPX LONG M1 15:57Z CONSUMED str 67, ack ~0.8s ticket 250370691 (since CLOSED -27.72)
- SPX SHORT M1 15:25Z CONSUMED str 70, ack ~0.5s ticket 250370456 (since CLOSED +28.64)
- SPX SHORT M1 15:03Z CONSUMED str 97, ack ~0.7s ticket 250370302 (since CLOSED +42.68)
- WTI LONG M1 10:03Z CONSUMED str 245, ack ~0.4s ticket 250367199 (since CLOSED -27.19 at 16:29Z ~6.4h)
- DX LONG H1 09:00Z EXPIRED str 13 + DX LONG H1 07:00Z EXPIRED str 73 (EA M1-only-poll pattern)
- 50-window: 33 CONSUMED / 17 EXPIRED (SPX 13 / WTI 13 / DX 12 / BTC 6 / XAU 6); 3 older dup groups + 1 NEW today (SPX 16:17/16:18)
- Most-recent/symbol: SPX today 16:18Z, WTI today 10:03Z, DX today 09:00Z, BTC 11-17 19:00Z, XAU 11-17 14:37Z — all within 1 day

## Engine
- Scans all 5/30s. Zones SPX 10 / WTI 10 / DX 9 / BTC 5 / XAU 5-6 healthy.
- Breakouts DX 100 / BTC 58 / SPX 23 / WTI 12 / XAU 1 -> signals 0 published 0, zero non-session skips = pre-publish drop persists (intermittent — today's 8 DID publish).
- Scan-level signals_generated DX 62 / BTC 27 / SPX 8 / WTI 2 / XAU 0 (pod stdout) vs ingest signals_generated=0/published=0.
- WTI session_skipped=352-355 (design, 18:0xZ out of 0300-1100Z window). No risk_skipped.
- Runbook note (re-confirmed): source=SignalBarCollector returns 0 logs (stale name, use pod stdout); bare signals/poll 400s, requires ?consumer_id=; SignalExecutor /logs empty (known shipping gap).

## EA / positions
- STRONGEST: 5/5 acked 0.4-0.8s. /consumers executor-11646892 age 9s FRESH, EA v3.17, bal 5346.19/eq 5365.65 + 1014 poll lines in 2000-tail (947 executor-11646892).
- Poll (consumer_id) found=false, no stale ACTIVE; 0 ACTIVE in 50-window.
- 666 positions (+4 since 10:00 run): 1 OPEN BTC SHORT 250359764 (~23h, unrealized +19.37, matches 11-17 ack), no orphans.
- Realized today -12.96 on 5 closes (4x SPX + 1x WTI, all landed this run — morning runs showed 0 closes).

## Bars / pods / store
- M1 fresh all 5 (~1-2min, 17:59/18:00Z); real variance 4/5, DX M1 FLAT 103.78x4 (synth-suspect, watch).
- H1 17:00Z all 5 = current closed hour — stall RESOLVED holding.
- Pod 1/1 Running restarts 0 age 14h; compactors Completed x4 (latest 14h ago 04:00Z).
- Store FAIL 60,478/21.5M OVER 20MB guard (+11k/+4M since 10:00 run, ~1.3M/h normal rate but over guard); /data 134.8M with 6 files (live + 5 backups incl 30.2M today) — MANUAL structured compaction (preserve >=1000 bars/feed + active signals/acks/positions; raw tail forbidden), prune rotation WATCH.

Full log: logs/daily-trade-monitor.log === 2026-11-18T13:05:00-05:00 ===.
