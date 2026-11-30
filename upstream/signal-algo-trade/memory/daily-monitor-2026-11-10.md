---
title: daily monitor 2026-11-10 (09:00-05:00)
date_modified: 2026-11-10T09:05:00-05:00
tags: [daily-monitor, executor-healthy, h1-stall-dx, pre-publish-drop-day45, store-ok, wti-flip-review]
status: degraded
related: [daily-monitor-2026-11-09, wti-flip-long-2026-10-14, signals-jsonl-compaction-procedure-2026-06-15, daily-monitor-observations]
---

# Daily monitor — 2026-11-10 09:00-05:00 — HEALTHY execution (3/3 acked 2s/11s/2s), realized -84.67, 0 OPEN, DX H1 STALL 12h, store OK

## Signals (TODAY 3 rows, all CONSUMED, all single-published)

- BTCUSD SHORT H1 06:00Z CONSUMED/acked ~2s (ticket 250284134, str 82 STRONG, since CLOSED +49.96 ~3.2h)
- WTI LONG M1 10:47Z CONSUMED/acked ~11s (ticket 250287201, str 257 MAJOR, since CLOSED -48.55)
- WTI LONG M1 13:29Z CONSUMED/acked ~2s (ticket 250288464, str 151 MAJOR, since CLOSED -61.82 in ~5min)
- 50-window (11-04→11-10): WTI 18 / SPX 17 / BTC 7 / DX 6 / XAU 2 (35 CONSUMED / 15 EXPIRED). 5 dup fingerprints in window, none today.
- No starvation: WTI/BTC today, DX/SPX 11-09, XAU 11-05 = 2 trading days silent (WATCH, 3 from flag; engine XAU zones=2 br=1 → genuine thin).

## Execution

- 3/3 ackable acked fast (best latency in days). EA ALIVE via live per-1s exec polls + per-5s signal polls + position syncs in pod tail 14:00:5xZ; `/consumers` last_seen 13:34:22Z age 1650s = SERVER STALENESS artifact (known 10-09/10-22/10-26/11-04/11-06 pattern), NOT death. v3.16. SignalExecutor /logs 0 rows (known gap).
- Poll found=false all 5 M1 + BTC/DX H1 (with consumer) — no stale signal.

## Positions

- 629 total: 0 OPEN / 629 CLOSED, no orphans. All 3 of today's CONSUMED match closed tickets.
- Realized today -84.67 (4 closes: WTI -61.82 / WTI -48.55 / BTC SHORT +49.96 / BTC LONG -24.26). 11-09 full -202.39 (6 closes). bal/eq 5476.83; delta vs 11-09 5615.53 = -138.70 exact (-84.67 + late-11-09 WTI -54.03).

## Engine / feed / infra

- Engine scans all 5/30s. Pre-publish drop DAY ~45: BTC H1 br=155 / DX H1 br=133 / WTI br=13 / SPX br=2 / XAU br=1 → signals=0 published=0, zero skip counters (intermittent — today's 3 DID publish). WTI session_skipped=271 = design.
- SignalBarCollector source returns 0 logs (renamed SignalTrader per 10-28); SignalTrader tail shows synth-fill only. Publish path proven by today's 3.
- M1 fresh all 5 (~1-2min) but 4/5 flat o=h=l=c (only WTI real variance) — synth-suspect, no MT4 ticks.
- H1: XAU/SPX 13:00Z current-hour OK; WTI 12:00Z ~2h; BTC 10:00Z ~4h; DX 02:00Z ~12h worst (stall persists, DX regression).
- Pod 1/1 Running restarts 0 age 10h; compactors Completed (04:00Z trim worked).
- Store 42,933 lines / 14.7M (DOWN); ~46th clean day no 13:24Z truncation. /data 124.3M prune WATCH.

## WTI-flip review

- WTI LONG 5 straight red closes: 11-09 -71.14/-54.06/-54.03 + today -61.82/-48.55 (net -289.60). Carried ~8/27 net ~+55.77 minus today 0/2 -110.37 ≈ ~8/29 net ~-54.60 — flip edge now net-negative. User decision needed on LONG bias.

## Actions

- WATCH XAU silence (2 trading days); WATCH /data prune; WTI-flip LONG-bias decision for user.
- Full log in logs/daily-trade-monitor.log === 2026-11-10T09:02:00-05:00 ===.

## Addendum — 10:00-05:00 run (15:00Z)

- TODAY now 7 rows (was 3): NEW WTI LONG M1 14:04Z CONSUMED/acked ~28s (ticket 250289048, str 195 MAJOR, still OPEN +67.80) + SPX LONG M1 14:40Z CONSUMED/acked ~27s (ticket 250289312, str 104, since CLOSED -22.22 in ~2min fast SL). 2/2 ackable acked. 50-window 0 dup fingerprints — first fully clean window (was 5).
- 1 OPEN WTI LONG matches today's ack, no orphans. Realized today -106.89 (5 closes: 4 red + BTC SHORT +49.96 green); bal 5454.61 (delta -22.22 exact vs morning) / eq 5522.41.
- Pre-publish drop DAY ~46. DX H1 RECOVERED (02:00Z 12h stall → 14:00Z current-hour); BTC H1 ~5h worst, WTI ~3h, SPX ~2h (regression from current-hour). M1 fresh all 5, only WTI real variance.
- XAU silence 3 trading days (WATCH, 2 from flag). Store 45,692/15.6M WARN but normal. Pod 1/1 age 11h. EA ALIVE age 9s v3.16, poll found=false.
- WTI-flip: 14:04Z LONG still OPEN +67.80; no new WTI closes since morning tally (~8/29 net ~-54.60). User LONG-bias decision still pending.

## Addendum — 13:01-05:00 run (18:01Z)
- TODAY now 8 rows (was 7): NEW 2x DX LONG H1 17:00Z EXPIRED dup-pair (pub 17:00:30/17:02:03, str 149, EA M1-only-poll pattern) + SPX SHORT M1 16:57Z CONSUMED/acked ~17s (ticket 250291159, str 122, since CLOSED -26.11 at 17:10Z).
- No starvation: SPX/WTI/BTC/DX today, XAU 11-05 = 3 trading days (WATCH, 2 from flag).
- Dup-publish: 4 groups/50-win incl today's new DX 17:00Z pair. 50-win: 36 CONSUMED / 14 EXPIRED.
- Engine scans all 5/~30s; 18:00-18:01Z: BTC br=155/sig_gen=101, DX br=134/sig_gen=77, WTI br=26/sig_gen=9 (session_skipped~390 design), SPX br=8/sig_gen=3, XAU br=1 — ingest pub=0 zero skips = pre-publish drop DAY ~46 (intermittent, today's 8 DID publish).
- EA ALIVE via live per-1s polls in pod tail (v3.16); /consumers age ~51min last_seen 17:10:06Z = SERVER STALENESS artifact, NOT death. SignalExecutor /logs 0 (known gap). Poll found=false.
- Positions 632 total, 0 OPEN, no orphans. 7 closes close_time today realized +5.59 (WTI +138.59 offsets 4 reds; SPX -26.11/-22.22, BTC +25.70 net).
- Bars: M1 fresh all 5 (17:59Z ~2min) with real variance 5/5 (feed healthy). H1: SPX/DX/WTI 17:00Z + XAU 16:00Z fresh; BTC H1 STALLED 10:00Z ~8h (single-symbol stall, WATCH).
- Pod 1/1 age 14h restarts 0; compactors Completed (latest 14h ago). STORE WARN 54,090/18.6M (+8.4k/+3M in ~3h, 1.4M from 20MB guard — WATCH next trim).
- WTI-flip: 14:04Z LONG closed +138.59 (was OPEN +67.80 at 10:00 run); tally update pending full recompute.
- Full log in logs/daily-trade-monitor.log === 2026-11-10T13:01:00-05:00 ===.
