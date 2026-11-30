---
date: 2026-10-27
date_modified: 2026-10-27T09:05:00-04:00
type: daily-monitor
tags: [monitor, signals, execution, wti, btc, dx, dup-publish, pre-publish-drop, h1-stall, wti-flip-5-9]
related: [LATEST-SUMMARY, daily-monitor-2026-10-26, wti-flip-long-2026-10-14, xauusd-signal-ack-gap-2026-06-15]
---

# Daily Monitor — 2026-10-27 (09:00 EDT run)

EXECUTION STRONGEST in days (4/4 ackable acked 0.5s–50s). No starvation. Realized today -4.08. Store trimmed. H1 stall 5–7h persists. Feed still synthetic.

## Signals today (6 rows / 5 distinct, 50-window: WTI 16 / DX 22 / BTC 4 / SPX 3 / XAU 5; 22 CONSUMED / 28 EXPIRED)

| Signal | Result | Ack latency | Ticket |
|---|---|---|---|
| WTI LONG M1 11:24Z str 328 MAJOR | CONSUMED | ~50s | 250138913 (OPEN +34.34) |
| WTI LONG M1 10:27Z str 129 | CONSUMED | ~0.5s | 250137589 (closed -63.85) |
| BTC SHORT H1 06:00Z str 65 | CONSUMED | ~4s | 250133410 (closed +59.77) |
| 2x DX LONG H1 01:00Z str 177 dup-pair | both EXPIRED | — | EA M1-only-poll pattern |

- No starvation: WTI/BTC/DX today, SPX 10-26, XAU 10-23 (2 trading days silent, no flag).
- Dup-publish: 11 fingerprints in 50-window.

## Engine

- Scans all 5/30s. Pre-publish drop DAY ~29: BTC H1 br=122 / DX H1 br=104 / SPX M1 br=1 → signals=0, zero skip counters (intermittent — today's BTC H1 DID publish). WTI br=7 session_skipped=215 = design. XAU br=0 zones=6.
- Ingest path healthy (`SignalTrader` "Ingest OK (no signal in response)" between publishes).

## EA / positions

- EA ALIVE: /consumers age 14s, v3.15, bal 6078.96 / eq 6113.3; 847x exec polls + 82x signal polls + 61x syncs / 15min. SignalExecutor /logs source empty (known gap).
- Poll (with consumer) found=false. 567 positions: 566 CLOSED / 1 OPEN (WTI 250138913 matches ack, no orphans).
- Realized today -4.08 (BTC +59.77, WTI -63.85). 10-26 full +93.25 (WTI +151.90, SPX -58.65).
- WTI-flip: 5/9 net +478.40 (was 5/8 +542.25).

## Feed / infra

- M1 fresh all 5 (~1–2min). H1 STALLED all 5, 5–7h (XAU 08:00Z best, BTC/DX/WTI 06:00Z worst).
- "Synth fill (no MT4 ticks)" all 8 symbols — synthetic feed since Aug.
- Pod 1/1 restarts 0 (age 9h); compactors Completed. WATCH: transient liveness/readiness probe failures ~19min prior, recovered.
- Store 38,675 lines / 13.1M TRIMMED; ~29th clean day no 13:24Z truncation. /data 115.4M, 5 backups — prune WATCH.

## Actions

1. Pre-publish drop DAY ~29 — investigate publish path.
2. Dup-publish persists (H1 pairs unacked — EA M1-only-poll).
3. H1 stall 5–7h — slow aggregator.
4. /data prune rotation WATCH. 5) Synthetic feed — MT4 terminal access needed.

Full log in `logs/daily-trade-monitor.log`. Related: [[wti-flip-long-2026-10-14]] [[xauusd-signal-ack-gap-2026-06-15]]

## Addendum — 13:05 EDT run

EXECUTION STRONG (3/3 acked). Realized today -58.12 (3 closes). 0 OPEN. H1 stall improved to ~2h. Store WARN 47k/15.8M. Pod redeployed ~15:44Z.

### Signals today (5 rows / 4 distinct)
- WTI LONG M1 11:24Z CONSUMED str 328, ack ~49s, ticket 250138913, closed -54.04 (~3.2h)
- WTI LONG M1 10:27Z CONSUMED str 129, ack ~0.5s, ticket 250137589, closed -63.85 (~12min)
- BTC SHORT H1 06:00Z CONSUMED str 65, ack ~3s, ticket 250133410, closed +59.77 (~4.2h)
- 2x DX LONG H1 01:00Z EXPIRED dup-pair str 177 (EA M1-only-poll: 80 signal polls all M1, zero H1)
- No starvation (WTI/BTC/DX today, SPX 10-26, XAU 10-23). Dup fingerprints 11 in 50-window.

### Engine / ingest / EA
- Scans all 5/30s. Pre-publish drop DAY ~29: BTC br=122 / DX br=104 / SPX br=3 → signals=0 pub=0 zero skips (intermittent). WTI session_skipped 1167-1168 = design. No published=1 in last 200.
- Bar ingest PASS (SignalTrader "Ingest OK (no signal in response)"; correct source is SignalTrader, not SignalBarCollector). Synth fill all 8 (no MT4 ticks).
- EA ALIVE via pod logs: 824x exec polls (live per-1s 17:03Z) + 82x signal polls + 63x syncs. SignalExecutor /logs 0 rows (known gap). Poll with consumer found=false. /consumers age 3316s (16:07Z) = SERVER STALENESS artifact, not death.

### Positions / feed / infra
- 567 total, 0 OPEN / 567 CLOSED. Realized -58.12 (was -4.08 at 09:00 run; + WTI -54.04 close 14:34Z). No orphans. Bal 6024.92/eq 6024.92 v3.16.
- M1 fresh all 5 (17:01Z ~2-4min). H1 all 15:00Z ~2h behind (improved from 5-7h, backfilled). 100% SYNTHETIC.
- Pod 1/1 restarts 0 age 79m (redeploy ~15:44Z); compactors Completed. Store 47,118/15.8M WARN (up +8.4k/+2.7M, <20MB); /data 118.1M 5 backups — prune WATCH. ~30th clean day no 13:24Z truncation.
- WTI-flip: today 0/2 red → 5/11 net ~+360.5 (was 5/9 +478.40).

Related: [[wti-flip-long-2026-10-14]] [[xauusd-signal-ack-gap-2026-06-15]]
