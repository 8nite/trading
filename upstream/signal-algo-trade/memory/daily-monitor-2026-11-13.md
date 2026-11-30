---
title: daily monitor 2026-11-13 (09:00 EST)
date_modified: 2026-11-13
tags: [daily-monitor, execution, h1-stall, store]
status: active
related: [memory/daily-monitor-2026-11-12.md]
---

# Daily monitor 2026-11-13 (09:00 EST run)

Execution STRONGEST tier: 3/3 ackable acked in ~0.3-2s. Store breach CLEARED (20.8M -> 16.2M).
H1 stall REGRESSION all 5 (6-10h) after yesterday's near-resolution.

## Signals (TODAY 4 rows, no starvation)
- WTI LONG M1 11:28Z CONSUMED str 439 ack ~2s, tkt 250322352, OPEN +43.06
- WTI LONG M1 08:09Z CONSUMED str 134 ack ~0.3s, tkt 250320610, since CLOSED -62.32
- BTC SHORT H1 04:00Z CONSUMED str 29 ack ~1s, tkt 250318603, OPEN -11.33
- DX SHORT H1 03:00Z EXPIRED str 14 (H1 unacked pattern)
- 50-window: 35 CONSUMED / 15 EXPIRED, 0 ACTIVE. By sym WTI 21 / BTC 9 / SPX 9 / DX 7 / XAU 4.
- No NEW dup-publish (today's 4 single-published); 4 older groups (11-09..11-11) in window.
- Odd artifact: XAU 11-12 18:45:02Z empty direction, str null, EXPIRED (engine/test row, not social).

## Engine
- Scans all 5/30s. Zones BTC 7 / DX 10 / WTI 13-14 / SPX 12-13 / XAU 5.
- Breakouts BTC 160 / DX 136 / WTI 10 / XAU 1 / SPX 0 -> 0/0, zero skips = pre-publish drop DAY ~50 (intermittent).
- WTI session_skipped=272 (design).

## EA / positions
- ALIVE: /consumers age 0s, v3.16, bal 5622.98/eq 5654.71; 872x exec + 82x signal polls + 63x syncs per 2000 pod-log lines.
- SignalExecutor /logs empty (known gap). Poll found=false.
- 647 positions: 2 OPEN match acks, no orphans. Realized today +24.19 (3 closes).

## Bars
- M1 fresh all 5 (~1-2min) but flat-OHLC episodes (no real MT4 ticks).
- H1 STALLED all 5, 6-10h — REGRESSION (DX 04:00Z ~10h worst; XAU 06:00Z ~8h; WTI/BTC 07:00Z ~7h; SPX 08:00Z ~6h). BTC missing 06:00Z bar.

## Infra
- Pod 1/1 restarts 0 age 10h; compactors Completed.
- Store 46,853 lines / 16.2M (was 59,229/20.8M breach). /data ~153M, 5 backups — prune WATCH.

## Addendum — 10:02-05:00 run (15:02Z): no new signals/closes, ack latency confirmed, H1 stall 7-11h, store WARN 17.4M

No new signals or closes since 09:00 run (TODAY still 4 engine rows). Ack latency verified from acknowledged_by: WTI 11:28Z ~1.8s (250322352, OPEN +73.75 improved from +43.06), WTI 08:09Z ~0.3s (250320610, CLOSED -62.32), BTC 04:00Z ~0.7s (250318603, OPEN -0.93 improved from -11.33). Poll found=false with and without consumer_id. /consumers age 4s FRESH (bal 5622.98/eq 5695.80). 647 positions: 2 OPEN match acks, no orphans. Realized today +24.19 (3 closes); 11-12 full +44.27 (8 closes). Pre-publish drop DAY ~50 (scan BTC sig_gen=106/DX=79 vs ingest pub=0, zero skips). M1 fresh all 5 with real variance 3/5 (WTI/DX/SPX real, XAU/BTC flat). **H1 STALLED all 5, 7-11h REGRESSION** (DX 04:00Z ~11h worst, XAU 06:00Z ~9h, BTC/WTI 07:00Z ~8h, SPX 08:00Z ~7h best). Pod 1/1 age 11h restarts 0; compactors Completed. **STORE WARN 50,206/17.4M; ~52nd clean day; /data 150.9M 4 backups prune WATCH.** Full: logs/daily-trade-monitor.log === 2026-11-13T10:02:00-05:00 ===.
## Actions
1. H1 stall regression — confirm fill next run.
2. Pre-publish drop DAY ~50 — record.
3. /data prune rotation WATCH.
4. WTI-flip today 1/2 (08:09 -62.32 closed, 11:28 +43.06 open).
