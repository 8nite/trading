---
date_modified: 2026-11-20
tags: [daily-monitor, execution, ordersend-130, pre-publish-drop, store]
status: active
related: [LATEST-SUMMARY]
---

# Daily monitor — 2026-11-20 09:00-05:00

No starvation (all symbols ≤1 trading day). 5/5 ackable CONSUMED zero-latency; 1 OPEN BTC SHORT matches ack; realized today +17.80 (5 closes).

## New vs 11-19

- ACTIVE USDINDEX SHORT H1 14:00Z (str 69) attempted zero-latency but **OrderSend failed 130** (invalid stops: entry 103.66, SL 103.9312, TP 103.3888) — broker reject, expect EXPIRE ~14:05Z. ACTION: review DX H1 SL/TP distance vs broker stops-level.
- DX 12:00Z LONG H1 signal_time pair (pub 12:00:01/12:02:07, both EXPIRED) — H1 M1-only-poll pattern; 0 dup fingerprints in 50-window (clean by fingerprint).
- Pre-publish drop persists intermittent (BTC br=60/SPX br=15/XAU br=11, sig=0, zero skips; today's 9 DID publish). WTI session_skipped=262 = design.
- SignalBarCollector /logs source returns 0 rows — stale name, use SignalTrader.
- Bars: M1 fresh 13:59Z all 5 with real variance (not flat); H1 13:00Z all 5 current closed hour (stall RESOLVED holding).
- Pod 1/1 restarts 0 age 10h; compactors Completed. Store WARN 48,495/17.4M (down from 19.4M); /data ~159M 5 backups — prune WATCH.
- EA v3.17 alive (`/consumers` age 3s FRESH, bal 5285.10/eq 5308.90). SignalExecutor /logs empty = known gap (only SignalTrader + api-strategy-engine sources exist).

Full log: `logs/daily-trade-monitor.log` (`=== 2026-11-20T09:03:30-05:00 ===`).

## Addendum — 10:05-05:00 run (midday check, no 09:00 rerun needed)
- TODAY now 14+ rows: NEW since 09:00 run — XAU LONG M1 14:40Z CONSUMED (tkt 250398332, str 497) + XAU 14:41Z false_breakout CLOSE + SPX LONG M1 14:32Z CONSUMED (tkt 250398187, str 78) + 2x DX H1 12:00Z LONG dup-pair EXPIRED + WTI 12:46Z CONSUMED (tkt 250396743, since CLOSED -27.37).
- **683 positions: 1 OPEN BTC SHORT 250384539 (~21h, +30.85) matches 11-19 ack, no orphans; realized today +54.67 on 8 closes** (SPX +38.96/+40.19, XAU +45.65/-11.61/-1.91/-1.41, WTI -27.37, SPX -27.83).
- EA ALIVE (`/consumers` age 1s FRESH, v3.17, bal 5321.97/eq 5352.79); poll found=false (requires `?consumer_id=` param). SignalExecutor /logs empty (known gap).
- Engine all 5/30s; pre-publish drop intermittent (BTC br=60/DX br=94-95/SPX br=20/XAU br=13 → 0, zero skips — today's DID publish); WTI session_skipped=262 (design), risk_skipped=1 intermittent (position-cap).
- M1 fresh 15:00Z all 5 but 3/5 flat (XAU/BTC/DX synth-suspect; WTI/SPX real variance). H1 14:00Z all 5 current closed hour (resolved holding).
- Pod 1/1 restarts 0 age 11h; compactors Completed. **STORE WARN: 52,409 lines / 18.8M (+3.9k/+1.4M since 09:00, 1.2M from 20MB guard); /data 156.6M 5 backups — expect 04:00Z trim, else MANUAL compaction.**
- **DUP-PUBLISH RESUMED: 3 DX H1 pairs in 50-window** (11-20 12:00Z, 11-19 04:00Z, 11-17 08:00Z) after 0-dup clean window 11-19 midday — watch.

## Addendum — 13:02-05:00 run (evening check, strongest day +303.87, STORE BREACH 23.6M)
- TODAY 22 rows in 50-window (18 CONSUMED / 4 EXPIRED): SPX 11 + XAU 7 + DX 3 + WTI 1; BTC last 11-19 18:00Z (1 trading day, H1 cadence normal). No starvation (all ≤1 trading day). Latest: SPX 17:47Z CONSUMED str 93, XAU 14:51Z, WTI 12:46Z str 264, DX 14:00Z EXPIRED, BTC 11-19.
- **690 positions: 0 OPEN / 690 CLOSED, no orphans; realized today +303.87 on 16 closes** (SPX run +38/+30/+40/+43/+42/-33, XAU +45.65/-11.61/-1.91/-1.41, WTI -27.37, BTC SHORT +45.62). Last close SPX 17:50Z ~10min before check. Bal/eq 5571.14.
- EA ALIVE via live per-1s exec polls (960/2000) + 82 signal polls + 71 syncs at 18:01Z, v3.17; `/consumers` age 622s = SERVER STALENESS artifact NOT death (same as 10-09/10-22); poll found=false. SignalExecutor /logs empty (known gap). DX H1 EXPIRED = M1-only-poll pattern.
- Engine all 5/30s; pre-publish drop intermittent (200-scan: 1 published SPX 17:48Z + 7 risk_skipped=1 position-cap; br 13-96 → 0 zero skips); WTI session_skipped=380-381 (design). Bars M1 fresh 18:00Z all 5 but 100% FLAT SYNTH (feed 100% synth, no MT4 ticks); H1 17:00Z all 5 current-hour (resolved holding).
- Pod 1/1 restarts 0 age 14h; compactors Completed. **STORE FAIL: 64,850 lines / 23.6M EXCEEDS 20MB guard by 3.6M (up from 18.8M midday); /data 161.4M 5 backups incl stale Sep — MANUAL structured compaction queued, prune rotation WATCH.**
- **DUP-PUBLISH low: 2 DX H1 signal_time groups in 50-window** (11-20 12:00Z + 11-19 04:00Z), 0 dup fingerprints (improved from 3 pairs midday).
- Full log: `logs/daily-trade-monitor.log` (`=== 2026-11-20T13:02:00-05:00 ===`).
