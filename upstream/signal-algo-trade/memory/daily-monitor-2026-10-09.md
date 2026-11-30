# Daily Monitor — 2026-10-09

## 09:01-04:00 run (FAILED — infra, no report)
- Cron run exit 1: `Timed out waiting for the background service to start` (opencode harness error, no checks executed). Retry at 10:00 run below. Raw log: logs/daily-trade-monitor-runs/20261009-090147.log.

## 10:02-04:00 run (EA ALIVE, STORE RECOVERED, SPX STARVATION + H1 STALL new flags)
- TODAY 2 signals: WTI SHORT M1 07:26Z CONSUMED/acked ~31s (ticket 249949233, str 241 MAJOR, since CLOSED -58.01) + DX SHORT H1 02:00Z EXPIRED (str 117 STRONG). Most-recent per symbol: WTI today, DX today, BTC 10-08 19:00Z, XAU 10-08 17:09Z, SPX 10-02 14:12Z.
- **SPX STARVATION: no SPX signal for 5 trading days (Mon 10-05..Fri 10-09).** SPX engine shows zones~20 br=0 → breakouts absent, not filtering. ACTION ITEM.
- No NEW dup-publish today; 50-window retains 12 older pairs (10-08/06/05/02/01).
- 0 OPEN, no orphans. Closes TODAY 3: XAU LONG 10-08 ticket 249942078 CLOSED 01:41Z +84.00, BTC SHORT 10-08 ticket 249943069 CLOSED 11:32Z -54.31, WTI today ticket 249949233 CLOSED 12:50Z -58.01. Realized today -28.32. Bal ~5744.65→5714.78, eq 5714.78. Yesterday +59.63/5 closes confirmed.
- **EA ALIVE (corrects yesterday 13:01 "SILENT" read):** pod logs at 14:01Z show 841x per-1s exec/commands/poll + per-5s signals/poll all 5 symbols + positions/sync every ~15s (last 14:01:58Z); 3 acks in 24h healthy. **/consumers last_seen STUCK 12:50:41Z age ~71min = server-side staleness, NOT EA death** — same artifact as yesterday's 55min flag. ACTION ITEM: fix /consumers refresh; use pod-log heartbeats as liveness source. SignalExecutor /logs empty (known gap).
- Poll found=false all variants. Only ACTIVE in history is social-svc DX LONG 10-08 01:15Z (lots 500, age-expired, EA ignores social-svc as designed).
- Engine scans all 5/30s; WTI session_skipped=215 (design). Pre-publish drop DAY 9: BTC H1 br=82 / DX H1 br=74, sig=0, zero skips; intermittent (BTC 10-08 19:00Z published).
- **H1 aggregation STALLED all 5 (6-8h, was continuous yesterday):** XAU 08:00Z, SPX 08:00Z (06:00Z gap), BTC 06:00Z (bars_processed frozen 576), DX 06:00Z (frozen 694), WTI 06:00Z. All M1 fresh 14:00/14:01Z but SYNTHETIC (no MT4 ticks since Aug). ACTION ITEM: investigate aggregator.
- Pod 1/1 Running restarts 0 BUT new pod age 10h — redeployed ~04:00Z (prior age 40d restarts 3). Compactors RECOVERED: 04:00Z run Completed + backups 10-06/07/08; prior Failed-5x streak over.
- **STORE RECOVERED (was CRITICAL DAY 4 0 bytes): /data/signals.jsonl 42,580 lines / 14.7M, mtime Oct 9 14:02Z live-writing; 13:24Z truncation did NOT recur; ~04:00Z restart preserved data via PVC — prior DO-NOT-restart order LIFTED. 1-day watch.**
- Full log in logs/daily-trade-monitor.log.

## Addendum — 13:02-04:00 run (17:0xZ)
- No new signals since morning (latest still WTI 07:26Z CONSUMED). No new dup-publish. SPX starvation DAY 5 persists.
- H1 stall WORSENED: BTC/DX/WTI frozen 06:00Z (~11h), XAU/SPX 08:00Z (~9h); bars_processed frozen (BTC 576/DX 694).
- EA ALIVE (852x exec polls + 77x signal polls + 60x syncs); /consumers last_seen still stuck 12:50:41Z (age 4.2h) — server staleness confirmed.
- Positions unchanged: 537 total, 0 OPEN, realized today -28.32.
- Store 50,336 lines / 17.5M (+2.8M in 3h, ~0.9M/h) — watch toward 20MB; 04:00Z compactor completing with daily backups.
- Pod same (age 13h, restarts 0); compactors all Completed.
