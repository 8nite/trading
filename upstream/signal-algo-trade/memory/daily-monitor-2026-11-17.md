---
title: Daily monitor 2026-11-17
date_modified: 2026-11-17
tags: [daily-monitor, execution, signal-generation]
status: active
related: [memory/daily-monitor-2026-11-16.md]
---

# Daily monitor 2026-11-17 (09:00 EST run)

Execution STRONG: BTC H1 1/1 acked ~1s. No starvation. H1 stall RESOLVED holding all 5 (3rd day). Store TRIMMED 41,960/14.2M. Dup-publish RESUMED after clean window.

## Signals (TODAY 5 rows / 4 distinct, no starvation)
- BTC SHORT H1 02:00Z CONSUMED sig_20261117T020000_3da5ed1fe4c1, pub 02:00:00.88Z, open 02:00:01Z ticket 250347404 (~1s ack)
- 2x DX LONG H1 08:00Z EXPIRED dup-pair (pub 08:00:01/08:02:12) — dup-publish RESUMES after 0-dup window on 11-16
- DX SHORT H1 10:00Z EXPIRED + DX LONG H1 12:00Z EXPIRED (EA M1-only-poll pattern)
- 50-window: 32 CONSUMED / 18 EXPIRED (WTI 19 / DX 12 / BTC 9 / SPX 5 / XAU 5); 5 dup groups (was 0 yesterday)
- Most-recent/symbol: DX today 12:00Z, BTC today 02:00Z, SPX 11-16, WTI 11-16, XAU 11-15 (Sun evening) — all within 5 trading days

## Engine
- Scans all 5/30s. Zones XAU 3 / BTC 8 / DX 8 / WTI 16 / SPX 11-16 healthy.
- Breakouts BTC 53 / DX 120-121 / SPX 1 / WTI 2 -> signals 0 published 0, zero skips = pre-publish drop persists (intermittent — today's BTC + DX H1s DID publish).
- WTI session_skipped=260 (design). Ingest 201s all 5, ingest-level signals_generated=0/published=0.
- Runbook note (confirmed): source=SignalBarCollector returns 0 logs (stale source name); signals/poll requires consumer_id param.

## EA / positions
- ALIVE: /consumers executor-11646892 age 14s FRESH (not the staleness artifact), EA v3.17, bal 5488.08/eq 5459.47 + live per-1s exec polls + positions/sync in pod tail.
- SignalExecutor /logs empty (known gap). Poll (consumer_id=executor-11646892, incl. per-symbol H1 probes) found=false, no stale ACTIVE.
- 652 positions: 1 OPEN BTC SHORT 250347404 (-29.47, SL 65364.18/TP 63993.34, lots 0.08, sync 14:01:40Z) matches today's ack, no orphans.
- Realized today 0.00 (0 closes). 11-16 full: -196.96 on 5 closes, all red (XAU -20.13 / WTI -62.31 / WTI -29.53 / SPX -29.05 / BTC -55.94).

## Bars
- M1 fresh all 5 (~0-1min, 14:00/14:01Z) but 4/5 flat o=h=l=c (XAU/WTI/SPX flat, DX near-flat 103.68/69) — mixed feed, synth-suspect flats persist; only BTC real variance (65090.33/65014.88/65021.49).
- H1 current-hour 13:00Z ALL 5 — stall RESOLVED holding (3rd day).

## Infra
- Pod 1/1 Running restarts 0 age 10h (~04:00Z redeploy); compactors Completed.
- Store 41,960 lines / 14.2M TRIMMED. /data 127.6M — prune WATCH.

## Actions
1. Pre-publish drop persists (BTC/DX scan br>50 vs pub=0 zero skips) — engine-level investigation MANUAL ACTION.
2. DX H1 expiry unacked = EA M1-only-poll pattern (unchanged).
3. Dup-publish resumed (1 new pair today) — watch.
4. /data prune rotation WATCH.

## Addendum — 13:05 EST run (18:0xZ)
- TODAY now 13 signals (was 7 at 10:03): +5x SPX M1 CONSUMED (15:07 SHORT +39.64 closed, 16:37 SHORT +42.68 closed, 17:00 LONG -23.97 closed, 17:05 SHORT -25.12 closed; 14:43 LONG -27.46 closed) + WTI LONG M1 15:47Z CONSUMED (tkt 250357129 str 161, OPEN -3.96) + DX H1 17:00Z EXPIRED (str 30). 8 CONSUMED / 5 EXPIRED. No starvation, all symbols active today.
- 2 OPEN match today's acks (XAU 14:36 quarantine:true -6.48, WTI 15:47 -3.96), no orphans. Realized today -51.33 on 6 closes. Bal 5436.75/eq 5424.77.
- EA ALIVE: /consumers age 4s FRESH v3.17 + per-1s exec + per-5s signal polls all 5 symbols in pod tail. Poll found=false.
- Engine: scans all 5/30s; pre-publish drop pattern in current window (DX br=122/BTC br=54/SPX br=15 -> 0, zero skips) but intermittent — 13 published today. WTI session_skipped=357 (design).
- H1 current-hour 17:00Z all 5 (stall resolved holding). M1 fresh all 5; BTC/WTI/SPX flat o=h=l=c (synth-suspect), XAU/DX real variance.
- STORE WARN: 55,633 lines / 19.0M (~1M under 20MB guard, +3.7M since 10:03). MANUAL ACTION: structured compaction soon; /data 135.5M 5 backups prune WATCH.
- SignalBarCollector + SignalExecutor /logs sources returned 0 logs (source-name gap; engine summaries + pod tail used instead).
