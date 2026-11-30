---
title: daily monitor 2026-11-09 (09:00-05:00)
date_modified: 2026-11-09T09:00:00-05:00
tags: [daily-monitor, executor-healthy, h1-stall-dx, pre-publish-drop-day43, store-ok, wti-flip-8-26]
status: degraded
related: [daily-monitor-2026-11-06, wti-flip-long-2026-10-14, signals-jsonl-compaction-procedure-2026-06-15, daily-monitor-observations]
---

# Daily monitor — 2026-11-09 09:00-05:00 — HEALTHY execution (4/4 ackable acked 1-39s), realized -148.36, 0 OPEN, DX H1 STALL 9h, store OK

## Signals (TODAY 6 rows, all engine sr-breakout-v1)

- SPX500 SHORT M1 00:39Z CONSUMED/acked 39s (ticket 250268731, str 104, since CLOSED -21.22)
- BTCUSD SHORT H1 01:00Z CONSUMED/acked 38s (ticket 250269097, str 79, since CLOSED +62.50)
- WTI LONG M1 09:20Z EXPIRED (str 224 MAJOR, in-session 0300-1100Z — EA miss despite live polls, investigate)
- WTI LONG M1 12:43Z CONSUMED/acked 1s (ticket 250275617, str 162, since CLOSED -71.14)
- WTI LONG M1 13:46Z same-signal_time pair: first pub 13:46:31 EXPIRED + second pub 13:48:00 CONSUMED/acked 1s (ticket 250276604, str 33, since CLOSED -54.06; differing entry prices/fingerprints)
- 50-window (11-03→11-09): WTI 15 / SPX 21 / BTC 7 / DX 5 / XAU 2 (36 CONSUMED / 14 EXPIRED). 0 fingerprint dups; 1 same-signal_time re-publish pair today — pattern persists.
- No starvation: latest/symbol WTI today / BTC today / SPX today / DX 11-06 / XAU 11-05 — all <=2 trading days.

## Execution / positions

- EA ALIVE via pod logs (~523 exec/commands/poll + 48 signals/poll + 37 positions/sync in 9-min tail-2000) + poll found=false; `/consumers` age ~355s last_seen 13:55:37Z = SERVER STALENESS artifact (cf. 10-09/10-22/10-26/11-04/11-06), NOT death. v3.16. SignalExecutor /logs 0 rows (known gap).
- EA polls all 5 symbols M1-only (incl BTCUSD/USDINDEX H1 signals) — timeframe-agnostic server, today's BTC H1 acked fine.
- 624 positions: 0 OPEN / 624 CLOSED, no orphans. Realized today (close_time 11-09) -148.36 on 5 closes: BTC +62.50 / SPX -21.22 / WTI -71.14 / WTI -54.06 / DX -64.44 (DX held ~3d). Bal/eq 5615.53 flat confirms 0 open.
- WTI-flip today 0/2 LONG (-125.20; carried ~8/24 net ~+235 from 11-06 → ~8/26 net ~+109.80).

## Engine / feed

- Engine scans all 5/~30s, zones healthy (10-17). Pre-publish drop DAY ~43: scan-level BTC sig_gen=99/br150, SPX sig_gen=1/br4, WTI sig_gen=3/br10 → ingest/log published=0 zero skips; INTERMITTENT (today's 6 DID publish). WTI session_skipped=437 cumulative = design. XAU br=0 genuine no-breakout.
- Bar ingest live (pod stdout 201s, SignalTrader "Ingest OK (no signal in response)" all 5). Prompt source name `SignalBarCollector` is outdated — correct source is `SignalTrader` (cf. 11-06 note).
- Feed MIXED: SignalTrader "Synth fill (no MT4 ticks)" persists for all 5 live symbols, but completed M1 bars show real OHLC variance (XAU 2.79 range, SPX 3.0, WTI variance, BTC M1 variance) — partial-tick pattern as on 10-14/10-15.
- H1: BTC 13:00Z current-hour GOOD; DX STALLED 9h (latest 05:00Z, gaps 06-13:00Z) — aggregator gap, M1 feed live. M1 fresh all 5 (~1min).

## Infra / store

- Pod 1/1 Running restarts 0 age 10h; compactors Completed (10h/34h/2d10h). No CrashLoop.
- Store 41,451 lines / 13.8M PASS (<20MB guard, compactor trimmed); ~43rd clean day no 13:24Z truncation. /data ~129M with 5 backups (Sep04 16.8M + Nov06-09 ~19-31M each) — prune WATCH.
- No fixes applied (nothing auto-fixable). pvc-size-check pod created for probe, deleted after.

## Addendum — 10:05-05:00 follow-up (15:0xZ)

- NEW since 09:00 run: WTI LONG M1 14:54Z CONSUMED/acked 47.3s (ticket 250277140, str 180 MAJOR, entry 86.845/SL 86.245/TP 88.3975, lots 0.93) → TODAY 7 rows / 6 distinct (5 CONSUMED / 2 EXPIRED). 50-window now WTI 16 / SPX 20 / BTC 7 / DX 5 / XAU 2; 5 same-signal_time dup groups (13:46Z today + 4 older).
- 625 positions: 1 OPEN 250277140 matches 14:54Z ack (+0.37, open 86.778, no orphans); realized today unchanged -148.36 (no new closes). Bal 5615.53 / eq 5615.90.
- EA ALIVE (`/consumers` age 2s FRESH, v3.16 — 09:00-run 355s staleness resolved); 860 exec polls + 76 signal polls + 61 syncs in tail-2000; poll found=false.
- Engine: pre-publish drop DAY ~43 (BTC br150/DX br133/SPX br5/WTI br11 → 0 pub, zero skips; WTI session_skipped=437 design; 14:58:30Z WTI signals=1 risk_skipped=1).
- Bars M1 fresh all 5 (WTI/XAU/SPX flat o=h=l=c synth-suspect; BTC/DX real variance). H1: XAU 14:00Z GOOD / BTC 13:00Z ~2h / WTI 09:00Z ~6h / SPX 06:00Z ~9h / DX 05:00Z ~10h worst.
- Pod 1/1 restarts 0 age 11h; compactors Completed. Store 43,931/14.7M (+2.5k intra-day); /data 127.3M 4 backups — prune WATCH.

## Addendum — 13:02-05:00 follow-up (18:0xZ)

- No new signals since 10:05 run (still TODAY 7 rows; latest WTI 14:54Z CONSUMED) and no new closes (realized today still -148.36). 1 OPEN 250277140 matches ack (now +15.16, was +0.37). No starvation (all 5 <=2 trading days); 5 dup fingerprints in 50-window.
- EA ALIVE (`/consumers` age 6s FRESH, v3.16, bal 5615.53/eq 5630.69); per-1s exec polls + positions/sync live; poll found=false; SignalExecutor /logs empty (known gap).
- Engine scans all 5/~30s; pre-publish drop DAY ~44 (BTC br152/DX br133 → 0, intermittent — today's 7 DID publish); WTI session_skipped=553 (design).
- M1 fresh all 5 (BTC/WTI real variance; XAU/SPX/DX flat synth-suspect). **H1 REGRESSION: DX 05:00Z ~13h worst + WTI 09:00Z ~9h** (was 10h/6h); XAU/BTC/SPX 17:00Z current-hour.
- Pod 1/1 restarts 0 age 14h; compactors Completed. **STORE WARN 52,689/17.7M** (+8.8k/+3M since 10:05, normal ~3k/h; ~45th clean day; /data 133.4M 5 backups — prune WATCH). WTI-flip carried ~8/26 net ~+109.80.
