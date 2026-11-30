---
date_modified: 2026-11-05T09:05:00-05:00
tags: [daily-monitor, executor-healthy, h1-stall, wti-flip-7-18, pre-publish-drop-day38, store-warn]
status: degraded
related: [daily-monitor-2026-11-04, wti-flip-long-2026-10-14, signals-jsonl-compaction-procedure-2026-06-15, daily-monitor-observations]
---

# Daily monitor — 2026-11-05 09:00-05:00 — HEALTHY execution (3/3 acked 1s/15s/40s), realized +179.46, 1 OPEN matches ack, H1 STALL persists (SPX 9h worst), store WARN

## Signals (TODAY 4 rows: 3 engine + 1 social)

- WTI LONG M1 08:15Z CONSUMED/acked 14.8s (ticket 250238383, str 190, since CLOSED +153.46 in ~3.8h)
- BTCUSD SHORT H1 08:00Z CONSUMED/acked 1.0s (ticket 250238131, str 63, since CLOSED +52.26 in ~4.7h)
- USDINDEX SHORT H1 04:00Z EXPIRED (str 7 WEAK)
- XAUUSD LONG M1 03:15Z social-svc CONSUMED/acked 40s (ticket 250235202, since CLOSED -26.26)
- 50-window: WTI 9 / BTC 13 / DX 15 / XAU 3 / SPX 10 (35 CONSUMED / 15 EXPIRED). 0 dup fingerprints; today all single-published. 11-04 had 12 rows incl WTI 10:40Z + DX 03:00Z same-signal_time pairs.
- No starvation: latest/symbol all ≤1 trading day (WTI/BTC/DX/XAU today, SPX 11-04 16:04Z).

## Execution / positions

- EA ALIVE via /consumers age 13s (v3.16, bal 5749.61/eq 5743.24) + per-1s exec polls + 3 acks. SignalExecutor /logs empty (known gap). Poll found=false (note: bare poll errors, consumer_id required).
- 602 positions: 1 OPEN BTC LONG 250231832 (11-04 22:00Z ack, -6.37 ~16h, not orphaned). Realized today +179.46 (3 closes). 11-04 full -190.57 (9 closes).
- WTI-flip 7/18 net +373.66 query-verified (today 1/1 +153.46).

## Engine / feed

- Engine scans all 5/30s. Pre-publish drop DAY ~38 (BTC H1 br=144 / DX H1 br=127 sig=0 zero skips; intermittent — today's H1 DID publish). WTI session_skipped=272 (design). XAU zones=6 / SPX zones=10 br=0 (genuine no-breakout).
- SignalTrader Ingest OK; synth-fill persists non-live symbols (no MT4 ticks, known).
- M1 fresh all 5 (~1-2min); real variance 3/5 (XAU/BTC/SPX), DX flat 101.61 + WTI flat 88.593 synth-suspect.
- **H1 STALL persists**: XAU 13:00Z current-hour ✓; DX 12:00Z ~2h; WTI 09:00Z ~5h (gaps); BTC 08:00Z ~6h; SPX 05:00Z ~9h worst (bars missing 06-13Z).

## Infra / store

- Pod 1/1 Running restarts 0 age 10h; compactors Completed.
- Store WARN 45,550 lines / 15.6M (+2.3k/+0.6M vs 11-04, normal rate); ~36th clean day no 13:24Z truncation. /data 143M with 5 daily backups — prune WATCH.

## Actions

- H1 aggregator lag (SPX 9h, BTC 6h, WTI 5h) — investigate. /data prune rotation pending. Pre-publish drop DAY ~38 intermittent.
- Full: logs/daily-trade-monitor.log === 2026-11-05T09:00:00-05:00 ===.

## Addendum — 10:03-05:00 run (15:03Z)

- TODAY now 9 rows / 8 distinct (+5 since 09:00 run): WTI 14:42Z CONSUMED ack ~43s (tkt 250242569, closed -55.08 in ~12min) + XAU 14:33Z CONSUMED ack ~43s (tkt 250242320, closed -21.20 in ~7min) + WTI 14:13Z CONSUMED instant-ack (tkt 250242067, closed -56.72 in ~19min) + WTI 14:10Z signal_time dup-pair both EXPIRED (dup-publish persists, 1 pair today; fingerprint dups 0/50). All engine sr-breakout-v1.
- 3 new closes all red (-56.72/-21.20/-55.08 = -133.00) → realized today (close_time 11-05) +46.46 on 6 closes; bal 5749.61→5616.61 tracks exactly. 11-04 full verified -190.57 on 9 closes.
- 1 OPEN BTC LONG 250231832 (-23.39, ~17h, decayed from -6.37) matches 11-04 22:00 ack — no orphans. EA alive (/consumers age 14s, per-1s polls live); poll found=false.
- Engine: pre-publish drop DAY ~38 (scan sig_gen BTC 95/DX 72 vs ingest pub 0). WTI br=11 session_skipped=272 design; SPX zones=3 br=0.
- Bars: M1 fresh all 5 (~2-3min); XAU/WTI real variance, BTC/DX/SPX flat synth-suspect. H1: XAU 14:00Z fresh (only current-hour); DX 12:00Z ~3h; WTI 09:00Z ~6h; BTC 08:00Z ~7h; SPX 05:00Z ~10h worst.
- Pod 1/1 age 11h restarts 0; compactors Completed. Store WARN 48,727/16.7M (+3.2k/+1.1M, normal rate); /data 144.1M (Nov03/04/05 backups 30M+ anomalous) — prune WATCH.
- WTI-flip 7/20 net +261.86 (0/2 red since 09:00 run). SPX 1 trading day silent (last 11-04) — watch.
- Full: logs/daily-trade-monitor.log === 2026-11-05T10:03:30-05:00 ===.

## Addendum — 13:01-05:00 run (18:01Z)

- TODAY now 17 rows / 15 distinct (+8 since 10:03 run): SPX afternoon burst — 17:36Z SHORT str70 CONSUMED 4.6s (tkt 250245752, closed +58.26 in ~24min) + 17:02Z SHORT str100 CONSUMED 4.5s (tkt 250245414, closed +49.78) + 16:40Z SHORT str94 CONSUMED 0.8s (tkt 250244984, closed +36.26) + 16:36Z LONG str69 CONSUMED 2.4s (tkt 250244769, closed -28.02) + 16:33Z SHORT str92 EXPIRED + 16:09Z LONG str44 CONSUMED 3.1s (tkt 250244342, closed +64.05) + 15:23Z signal_time dup-pair (first EXPIRED, second CONSUMED 44.1s tkt 250243611, closed +41.86). SPX 1-day watch RESOLVED.
- Statuses today: 12 CONSUMED / 5 EXPIRED (SPX 16:33 str92, SPX 15:23 first-pub, WTI 14:10Z x2 str129 both EXPIRED out-of-session design, DX 04:00Z str7 WEAK). 50-window 35C/15E, 0 fingerprint dups; 2 same-signal_time pairs today (SPX 15:23 split-decision, WTI 14:10 double-miss).
- Execution STRONGEST: 12/12 ackable acked; /consumers age 28s FRESH (not stale) v3.16; 873x exec polls + 82x signal polls + 61x syncs; poll found=false. SignalExecutor /logs empty (known gap).
- Positions: 611 total, 0 OPEN (BTC LONG 250231832 closed -31.93 at 15:10Z) — no orphans. Realized today (close_time 11-05) +236.72 on 13 closes (8 green incl 5 SPX afternoon + WTI +153.46 + BTC SHORT +52.26; 5 red). Bal 5616.61→5806.87 tracks (+190.26).
- Engine: pre-publish drop DAY ~38 (BTC br=145/DX br=128/SPX br=13 → signals=0 pub=0 zero skips; intermittent — today's 16 DID publish). WTI session_skipped~390 design.
- Bars: M1 fresh all 5 (~1-2min) but 100% flat SYNTHETIC (no MT4 ticks since Aug). **H1 RECOVERED to ~2h residual** (BTC/DX 16:00Z; was 7-10h at 10:03) — confirm aggregator recovery holding.
- Pod 1/1 age 14h restarts 0; compactors Completed. Store WARN 57,613/19.9M borderline (+8.9k/+3.2M normal); ~37th clean day; /data 147.3M prune WATCH; compactor due 04:00Z.
- WTI-flip today 1/3 LONG (+153.46/-56.72/-55.08) → ~7/22 net ~+150 (was 7/20 +261.86) — afternoon 0/2 slide, watch.
- Full: logs/daily-trade-monitor.log === 2026-11-05T13:01:00-05:00 ===.
