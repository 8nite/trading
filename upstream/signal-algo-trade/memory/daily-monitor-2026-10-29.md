---
date: 2026-10-29
date_modified: 2026-10-29T13:05:00-04:00
type: daily-monitor
tags: [monitor, signals, execution, wti, btc, spx, xau, pre-publish-drop, h1-stall-resolved, dup-publish, wti-flip-6-12, synthetic-feed, store-warn]
related: [LATEST-SUMMARY, daily-monitor-2026-10-28, wti-flip-long-2026-10-14, xauusd-signal-ack-gap-2026-06-15]
---

# Daily Monitor — 2026-10-29 (09:02 EDT run + 10:06 EDT follow-up + 13:05 EDT run)

## 13:05 EDT run (ses current)

EXECUTION STRONGEST (6/6 ackable TODAY acked 1–44s). No starvation. Realized today −198.91 (5 closes). 1 OPEN matches ack, no orphans. **H1 RESOLVED holds 3rd straight check (~1h all 5)**. Store WARN 18.8M (1.2M from 20MB). Feed 100% synthetic.

### Signals today (50-window @17:02Z: DX 21 / WTI 14 / BTC 8 / XAU 4 / SPX 3; 24 CONSUMED / 26 EXPIRED, 0 ACTIVE post-ack)

| Signal | Result | Ack latency | Ticket / close |
|---|---|---|---|
| BTC LONG H1 17:00Z str 138 | CONSUMED | ~39s (pub 17:00:30.57 → open 17:01:09Z; ack log 17:01:12Z) | 250173143, OPEN −0.58 (NEW since 10:06) |
| DX SHORT H1 16:00Z str 64 dup-pair (pub 16:00:31/16:02:06) | both EXPIRED | — | EA M1-only-poll pattern (NEW) |
| SPX SHORT M1 14:11Z str 125 | CONSUMED | ~1s (pub 14:12:01.87 → open 14:12:01Z) | 250170762, closed −34.00 (NEW) |
| XAU LONG M1 13:37Z str 543 MAJOR | CONSUMED | ~24s | 250170074, closed −16.56 (was OPEN −3.92 at 10:06) |
| DX LONG H1 13:00Z str 9 WEAK dup-pair | both EXPIRED | — | M1-only-poll |
| WTI LONG M1 07:06Z str 271 | CONSUMED | ~34s | 250165478, closed −60.60 |
| BTC SHORT H1 05:00Z str 113 | CONSUMED | ~44s | 250164239, closed −54.87 (was OPEN at 10:06) |
| BTC LONG H1 00:00Z str 70 | CONSUMED | ~6s | 250161372, closed −32.88 |

- No starvation: BTC/DX/SPX/XAU/WTI all today.
- Dup-publish persists: 11 groups in 50-window (today's DX 13:00Z + 16:00Z dup-pairs).

### Engine

- Scans all 5/~30s. Pre-publish drop DAY ~32: 17:00Z sample BTC H1 br=127 sig=1 pub=1 vs DX H1 br=108 sig=0 pub=0, zero skips (intermittent — today's 6 DID publish). Pod-stdout scan sig_gen BTC 81 / DX 61 vs ingest pub 0 with risk_skipped=1 (min_signal_interval 64s) = drop at ingest publish stage.
- WTI session_skipped=432 = design. XAU zones=5 br=1; SPX zones=12-14 br=9.

### EA / positions

- EA ALIVE: per-1s exec polls live (72/200 lines) + 22 signals/poll per 500 lines (all M1, 4 per symbol — M1-only-poll pattern) + positions/sync + ack 17:01:12Z; `/consumers` age 2938s (~49min, last_seen 16:12Z) = SERVER STALENESS artifact, NOT death (cf. 10-09/10-22/10-26/10-27). EA v3.16, bal 5939.65/eq 5939.65. SignalExecutor /logs 0 rows (known gap).
- Bare /poll 400 consumer_id-required = expected; consumer poll pre-ack found=true BTC 17:00Z (exp 17:05:30Z, not stale), post-ack CONSUMED.
- 576 total: 1 OPEN / 575 CLOSED. OPEN matches today's ack, no orphans, none >24h. Realized today −198.91 (5 closes); 10-28 full +113.64.

### Feed / infra

- M1 fresh all 5 (16:59:00Z ~3min) with variance except DX flat 102.01x4 synth-suspect; H1 16:00:00Z ~1h all 5 = current closed hour, RESOLVED holds 3rd straight check (was 10–12h 10-28).
- 100% SYNTHETIC ("Synth fill (no MT4 ticks)" all 8 incl live 5) — NOT MT4 recovery.
- Pod 1/1 Running restarts 0 age 13h; compactors Completed 13h/37h/2d13h.
- Store WARN: 54,665 lines / 18.8M (+9.1k/+3.2M since 10:06, ~3k/h normal; 1.2M from 20MB; ~32nd clean day no 13:24Z truncation, mtime Oct 29 17:02Z fresh). /data 124M (live 18.8M + 5 backups) — prune WATCH.
- WTI-flip 6/12 net +510.26 unchanged (no new WTI closes).

### Actions

1. Pre-publish drop DAY ~32 — investigate ingest publish path.
2. Dup-publish persists (11 groups) — WATCH.
3. H1 RESOLVED holds 3rd check — confirm continues.
4. Store 18.8M WARN — expect 04:00Z compactor trim, no manual compaction.
5. /data 124M prune WATCH. 6) Synthetic feed — MT4 terminal access needed.

Full logs in `logs/daily-trade-monitor.log` (=== 2026-10-29T13:05:00-04:00 ===).

---

## 10:06 EDT follow-up (prior)

EXECUTION STRONGEST (4/4 TODAY acked 8–46s). No starvation. Realized today −93.48 (2 closes). 2 OPEN match acks, no orphans. **H1 stall RESOLVED (~1h lag all 5, was 10–12h)**. Store WARN 15.6M. Feed 100% synthetic.

## Signals today (50-window @10:06Z: DX 21 / WTI 15 / BTC 7 / XAU 4 / SPX 3; 24 CONSUMED / 26 EXPIRED, 0 ACTIVE)

| Signal | Result | Ack latency | Ticket / state |
|---|---|---|---|
| BTC LONG H1 00:00Z str 70 | CONSUMED | ~8s | 250161372, closed −32.88 (~1.5h) |
| BTC SHORT H1 05:00Z str 113 | CONSUMED | ~46s | 250164239, OPEN −2.87 (~9h) |
| WTI LONG M1 07:06Z str 271 MAJOR | CONSUMED | ~37s | 250165478, closed −60.60 SL (~1.8h) |
| DX LONG H1 13:00Z str 9 WEAK dup-pair (pub 13:00:31/13:02:03) | both EXPIRED | — | EA M1-only-poll pattern; was ACTIVE-pending at 09:02 run, expired by design |
| XAU LONG M1 13:37Z str 543 MAJOR | CONSUMED | ~26s | 250170074, OPEN −3.92 (NEW since 09:02 run) |

- No starvation: XAU/WTI/BTC/DX today, SPX 10-28 (1 trading day).
- Dup-publish persists: 11 signal_time fingerprints in 50-window (was 10 at 09:02).

## Engine

- Scans all 5/~30s. Pre-publish drop DAY ~31: BTC H1 br=127 / DX H1 br=107 → sig=0 pub=0, zero skip counters (intermittent — today's XAU M1 + WTI + 2× BTC H1 DID publish). Drop is at ingest publish stage.
- WTI session_skipped=313 = design. XAU zones=5–6 br=1; SPX zones=18 br=7.
- Bar ingest healthy (`SignalTrader` "Ingest OK" all 5 ~per-min). NOTE: prompt source `SignalBarCollector` is superseded — returns 0 rows; correct source is `SignalTrader`. Also: `bars/history` query must URL-encode params (raw `&` inside `bash -c` double quotes silently drops filters → `count: 0` artifact); `--data-urlencode` fixes it.

## EA / positions

- EA ALIVE: `/consumers` age 3s executor-11646892, EA v3.16, bal 6045.08/eq 6038.29 + per-1s exec polls live. SignalExecutor /logs 0 rows (known gap).
- Bare `/poll` without consumer_id → 400 consumer_id-required (expected contract); history shows 0 ACTIVE, no stale.
- 574 total: 2 OPEN / 572 CLOSED. Both OPEN match today's acks, no orphans, none >24h.
- Realized today (close_time 10-29) −93.48: WTI −60.60 + BTC −32.88. 10-28 full +113.64 (3 closes).

## Feed / infra

- M1 fresh all 5 (14:03:00Z ~1min) but 100% SYNTHETIC ("Synth fill (no MT4 ticks)" persists) — NOT MT4 recovery.
- **H1 13:00:00Z ~1h behind all 5 = current closed hour, NORMAL — stall RESOLVED** (was 10–12h 10-28), holding 2nd straight check (09:02 saw 12:00Z ~1h).
- Pod 1/1 Running restarts 0 (age 10h, ~04:00Z redeploy); compactors Completed 10h/34h/2d10h.
- Store WARN: 45,588 lines / 15.6M (+3.2k/+1.1M since 09:02 42,351/14.5M, normal rate; DOWN from 50,723/17.3M 10-28 — compactor trimmed); 31st clean day no 13:24Z truncation. /data ~124M with 5 backups — prune WATCH.
- WTI-flip since 10-14: 6/12 net +510.26 query-verified (today 0/1 red −60.60; prior note 6/12 +507.00 drift is data refresh, same 12 rows).

## Actions

1. Pre-publish drop DAY ~31 — investigate ingest publish path.
2. Dup-publish persists (11 groups) — WATCH.
3. H1 aggregation RESOLVED — confirm holds 3rd check.
4. /data ~124M 5 backups — prune rotation WATCH.
5. Synthetic feed 3rd month — MT4 terminal access needed.

Full logs in `logs/daily-trade-monitor.log` (=== 2026-10-29T09:02:00-04:00 === and === 2026-10-29T10:06:00-04:00 ===). Related: [[wti-flip-long-2026-10-14]] [[xauusd-signal-ack-gap-2026-06-15]] [[daily-monitor-2026-10-28]]
