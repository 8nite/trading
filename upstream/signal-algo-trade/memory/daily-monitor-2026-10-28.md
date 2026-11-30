---
date: 2026-10-28
date_modified: 2026-10-28T13:04:00-04:00
type: daily-monitor
tags: [monitor, signals, execution, wti, btc, pre-publish-drop, h1-stall, dup-publish, wti-flip-6-12, consumers-staleness, signaltrader-rename]
related: [LATEST-SUMMARY, daily-monitor-2026-10-27, wti-flip-long-2026-10-14, xauusd-signal-ack-gap-2026-06-15]
---

# Daily Monitor — 2026-10-28 (13:03 EDT run, ses_e7c8ba31)

EXECUTION HEALTHY (2/2 TODAY acked fast). No starvation. Realized today +175.35 (BTC +28.85 / WTI +146.50), 0 OPEN. H1 stall 10–12h REGRESSION. Store WARN 17.3M. Feed 100% synthetic.

## Signals today (50-window: WTI 16 / DX 21 / BTC 5 / XAU 5 / SPX 3; 23 CONSUMED / 27 EXPIRED)

| Signal | Result | Ack latency | Ticket / close |
|---|---|---|---|
| BTC LONG H1 02:00Z str 0620ee | CONSUMED | ~12s | 250147824, closed +28.85 (~6.4h) |
| WTI LONG M1 08:35Z str e83bd5 | CONSUMED | ~18s | 250151291, closed +146.50 (~7.2h) |

- No starvation: WTI/BTC today, DX 10-27, SPX 10-26, XAU 10-23 (3 trading days silent max, 2 days from flag).
- Dup-publish: 11 groups in 50-window (computed directly from history; disagrees with concurrent 13:00 cron run's interim "0 dup" note — fingerprint/window definitions differ, this count stands).

## Engine

- Scans all 5/30s. Pre-publish drop DAY ~30: BTC H1 br=123 / DX H1 br=104 → signals=0 pub=0, zero skip counters (intermittent — today's BTC H1 DID publish). Pod-stdout scan shows sig_gen 78/59 vs /logs signals=0: drop is at ingest publish stage, not scan filtering.
- XAU M1 zones=6 br=0; SPX M1 zones=7 br=2 sig=0; WTI br=12 session_skipped=338 = design.
- Bar ingest healthy (`SignalTrader` "Ingest OK (no signal in response)" between publishes). NOTE: prompt source `SignalBarCollector` returns 0 logs — source was renamed `SignalTrader`; future prompts should query `SignalTrader`.

## EA / positions

- EA ALIVE: live per-1s exec polls + syncs in pod tail, EA v3.16. SignalExecutor /logs source empty (known gap). Poll with consumer found=false, no stale.
- `/consumers` age 4443s (~74min, last_seen 15:47Z) = SERVER STALENESS artifact, NOT death (cf. 10-09 / 10-22 / 10-26 / 10-27 patterns) — live polls prove EA alive.
- 569 total, 0 OPEN, no orphans. Both TODAY CONSUMED match CLOSED positions. Bal 6200.27 / eq 6200.27.

## Feed / infra

- M1 fresh all 5 (17:01Z ~1–2min): XAU/WTI/SPX real OHLC variance; BTC flat 80428.48 + DX flat 102.23 synth-suspect. 100% SYNTHETIC (no MT4 ticks since Aug).
- H1 STALLED all 5, 10–12h REGRESSION during active hours (BTC 07:00Z ~10h, DX 05:00Z ~12h worst) — investigate aggregator.
- Pod 1/1 Running restarts 0 (age 13h, ~04:00Z redeploy); compactors Completed.
- Store WARN: 50,723 lines / 17.3M (+12k/+4.2M in ~24h normal rate, ~2.7M from 20MB); 30th clean day no 13:24Z truncation — expect 04:00Z compactor trim. /data 118.3M — prune WATCH.
- WTI-flip: 6/12 net ~+507.00 (was 5/11 +360.5 per 10-27 addendum; today's WTI LONG +146.50 green). Correction applied to log line that read 6/10 +624.90 (wrong baseline).

## Actions

1. Pre-publish drop DAY ~30 — investigate ingest publish path (scan sig_gen nonzero, pub 0).
2. H1-aggregation stall 10–12h REGRESSION — investigate aggregator.
3. `/consumers` last_seen staleness — server refresh bug persists.
4. Dup-publish persists (11 groups) — WATCH.
5. XAU 3 trading days silent — 2 days from flag, WATCH. 6) /data prune rotation WATCH. 7) Synthetic feed — MT4 terminal access needed.

Full log in `logs/daily-trade-monitor.log` (=== 2026-10-28T13:03:00-04:00 ===). Related: [[wti-flip-long-2026-10-14]] [[xauusd-signal-ack-gap-2026-06-15]] [[daily-monitor-2026-10-27]]
