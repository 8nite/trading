---
title: daily monitor 2026-11-06 (09:00-05:00)
date_modified: 2026-11-06T09:00:00-05:00
tags: [daily-monitor, executor-healthy, h1-stall, wti-flip-8-24, pre-publish-drop-day39, store-warn]
status: degraded
related: [daily-monitor-2026-11-05, wti-flip-long-2026-10-14, signals-jsonl-compaction-procedure-2026-06-15, daily-monitor-observations]
---

# Daily monitor — 2026-11-06 09:00-05:00 — HEALTHY execution (4/4 ackable acked 0.9-10s), realized +10.98, 0 OPEN, H1 STALL 2-7h REGRESSION, store WARN

## Signals (TODAY 5 rows, all engine sr-breakout-v1)

- WTI LONG M1 11:56Z CONSUMED/acked 0.9s (ticket 250262383, str 98, since CLOSED -61.68)
- WTI LONG M1 10:02Z CONSUMED/acked 1.0s (ticket 250261101, str 22, since CLOSED +146.50)
- BTCUSD SHORT H1 06:00Z CONSUMED/acked 1.0s (ticket 250257334, str 21, since CLOSED -54.35)
- USDINDEX LONG H1 03:00Z EXPIRED (str 105, EA M1-only-poll pattern)
- SPX500 LONG M1 01:06Z CONSUMED/acked 10.0s (ticket 250250686, since CLOSED -19.49)
- 50-window: WTI 12 / SPX 20 / BTC 8 / DX 8 / XAU 2 (35 CONSUMED / 15 EXPIRED). 0 fingerprint dups; 4 same-signal_time pairs in window (SPX 11-05 15:23Z, WTI 11-05 14:10Z + 11-04 10:40Z, DX 11-04 03:00Z) — today all single-published clean.
- No starvation: latest/symbol WTI 11-06 / BTC 11-06 / DX 11-06 / SPX 11-06 / XAU 11-05 14:33Z — all ≤1 trading day.

## Execution / positions

- EA ALIVE via pod logs (331x per-1s exec polls + 32x signal polls + 25x syncs / last-2000 tail) + poll found=false; `/consumers` age 4927s last_seen 12:39Z = SERVER STALENESS artifact (cf. 10-09/10-22/10-26/11-04), NOT death. v3.16. SignalExecutor /logs 0 rows (known gap).
- 617 positions: 0 OPEN / 617 CLOSED, no orphans. Realized today (close_time 11-06) +10.98 on 4 closes. Bal/eq 5841.90 via /consumers.
- WTI-flip today 1/2 LONG (+146.50/-61.68 net +84.82; prior ~7/22 net ~+150 → ~8/24 net ~+235 pending query-verify).

## Engine / feed

- Engine scans all 5/30s. Pre-publish drop DAY ~39 (BTC H1 br=148 / DX H1 br=131 sig=0 pub=0 zero skips in last-60; intermittent — today's 4 DID publish). WTI br=7-8 session_skipped~273 = design. SPX zones=13 br=5 sig=0; XAU zones=5 br=0 genuine no-breakout.
- SignalTrader ingest OK (prompt source `SignalBarCollector` returns 0 — renamed to `SignalTrader`).
- M1 fresh all 5 (~1-2min); real variance 4/5 (XAU/BTC-flat-suspect, DX/WTI/SPX real). BTC M1 flat 75783.8x4 synth-suspect.
- **H1 STALL 2-7h REGRESSION** (was ~2h residual 11-05): DX 07:00Z ~7h worst, WTI/SPX 08:00Z ~6h, XAU 11:00Z ~3h, BTC 12:00Z ~2h.

## Infra / store

- Pod 1/1 Running restarts 0 age 10h; compactors Completed (2d10h/34h/10h).
- Store WARN 46,197 lines / 16.1M (+under 20MB guard, ~38th clean day no 13:24Z truncation). /data 154M with 5 daily backups (28-31M Nov03-06) — prune WATCH.

## Actions

- Pre-publish drop DAY ~39 — investigate ingest publish stage.
- H1 stall regression — aggregator root cause.
- /data prune rotation pending. Confirm 04:00Z compactor trims.
- Feed: BTC flat episode — confirm MT4 ticks.
- Full: logs/daily-trade-monitor.log === 2026-11-06T09:00:00-05:00 ===.

## Addendum — 2026-11-06 10:03-05:00 (follow-up run)

- NEW since 09:00 run: WTI LONG M1 14:43:31Z CONSUMED ack ~26s (ticket 250264329, str 86 STRONG, 1.5-2M lots 0.97) → TODAY now 6 rows / 6 distinct (5 CONSUMED / 1 EXPIRED: DX H1 03:00Z EXPIRED M1-only-poll).
- **0 dup fingerprints in 50-window — first fully clean window since 11-02.** Today all single-published.
- No starvation (XAU last 11-05, all 5 ≤1 trading day).
- 618 positions: 1 OPEN (WTI 250264329 +19.89, matches ack, no orphans); realized today still +10.98 (4 closes, 14:43 not closed).
- EA ALIVE via /consumers age 5s (v3.16, bal 5841.9/eq 5862.76); poll found=false. SignalExecutor /logs empty (known gap).
- Engine scans all 5/30s; pre-publish drop DAY ~40 (BTC br=148/DX br=131 → pub 0, zero skips, intermittent — today's 6 DID publish). WTI session_skipped=273 (design).
- M1 fresh all 3 (~1min) with REAL variance (XAU 4049.93-4050.76, WTI 89.614-89.744, SPX 7420-7434.25 range). H1 STALLED all 5, 3-8h (DX 07:00Z ~8h worst, WTI/SPX 08:00Z ~7h, XAU 11:00Z ~4h, BTC 12:00Z ~3h).
- Pod 1/1 Running restarts 0 age 11h; compactors Completed. Store WARN 49,624/17.5M (+3.4k/+1.4M intra-day normal, 2.5M below 20MB); ~39th clean day; /data 154.9M prune WATCH.
- WTI-flip today closed 1/2 (+146.50/-61.68 net +84.82; 14:43 OPEN pending) → ~8/24 net ~+235 carried.
- Full: logs/daily-trade-monitor.log === 2026-11-06T10:03:00-05:00 ===.

## Addendum — 2026-11-06 13:00-05:00 (midday run)

- NEW since 10:03 run: SPX LONG M1 15:47Z CONSUMED ack ~36s (ticket 250264979, str 80, since CLOSED -11.85 in ~18min) + SPX SHORT M1 15:29Z EXPIRED (str 101) → TODAY now 8 rows / 8 distinct (6 CONSUMED / 2 EXPIRED: DX 03:00Z + SPX 15:29Z).
- No starvation (latest SPX 15:47Z / WTI 14:44Z / BTC 06:00Z / DX 03:00Z / XAU 11-05 14:33Z, all ≤1 trading day). 50-window 36 CONSUMED / 14 EXPIRED; 4 same-signal_time dup pairs in window (11-04/11-05 older), 0 NEW dup today — today single-published clean.
- 619 positions: 1 OPEN WTI LONG 250264329 matches 14:44 ack (~3.3h, -37.05 swung from +19.89, no orphans); realized today -0.87 on 5 closes (was +10.98 at 10:03); bal 5830.05/eq 5784.94 via /consumers (down from 5841.9/5862.76).
- EA ALIVE via /consumers age 11s v3.16 + 843x per-1s exec polls + 82x signal polls + 63x syncs; poll found=false. SignalExecutor /logs empty (known gap).
- Engine scans all 5/30s; pre-publish drop DAY ~40 (BTC br149/DX br131 → pub0 zero skips, intermittent — today's 8 DID publish). WTI session_skipped~390 = design.
- M1 fresh all 5 (~1-2min); REAL variance WTI/XAU/DX, flat SYNTH-suspect BTC (75657x4) + SPX (7395.78x4). H1 mixed: SPX/WTI 17:00Z current-hour GOOD, BTC 15:00Z ~3h, XAU 11:00Z ~7h, DX 07:00Z ~11h worst REGRESSION.
- Pod 1/1 Running restarts 0 age 14h; compactors Completed. Store FAIL 59,892/21.3M EXCEEDS 20MB (first breach since 10-29; +10.3k/+3.8M since 10:03 normal ~3.4k/h); ~40th clean day no 13:24Z truncation; /data 158.7M 5 backups — prune WATCH. MANUAL structured compaction queued (raw tail FORBIDDEN).
- Full: logs/daily-trade-monitor.log === 2026-11-06T13:00:00-05:00 ===.
