# Daily Monitor — 2026-10-21 (09:00 -04:00)

## Headline

EXECUTION HEALTHY (WTI M1 1/1 acked ~9s, EA alive age 13s).
TODAY 4 engine: WTI LONG M1 08:52Z CONSUMED (since closed -57.10) + 2x DX
H1 12:00Z EXPIRED dup-pair + DX H1 02:00Z EXPIRED (H1 M1-only-poll
pattern). BTC STARVATION hits 6 trading days (last 10-13) — FLAG.
Realized today -57.10. Store TRIMMED 51k→40k. H1 current-hour 4/5
(XAU 10:00Z ~3h partial re-stall). Dup-publish persists (1 pair).
Pre-publish drop DAY 23 (intermittent).

## Signal generation

- 50-window: USDINDEX 27 / WTI 13 / XAUUSD 5 / BTCUSD 3 / SPX500 2;
  29 EXPIRED / 21 CONSUMED / 0 ACTIVE.
- TODAY (4, Wed): WTI LONG M1 08:52Z single-publish CONSUMED str 351
  MAJOR (pub 08:52:31Z, ack 08:52:40Z ~9s, ticket 250069595, closed
  -57.10 in ~2.5h SL) + DX SHORT H1 12:00Z dup-pair both EXPIRED
  (str 148, pub 12:00:31/12:02:04Z) + DX LONG H1 02:00Z EXPIRED
  (str 64, pub 02:00:30Z).
- Latest per symbol: WTI today, DX today → fresh. SPX 10-16 (3 trading
  days, OK). XAU engine 10-15 (4 trading days, 1 from flag; social
  10-16 CONSUMED). BTC 10-13 SHORT H1 CONSUMED (str 63) = 8 calendar /
  6 trading days (10-14,15,16,19,20,21) → STARVATION FLAG (DAY 6).
- Dup-publish persists: 9 pairs in 50-window, 1 pair today (DX 12:00,
  same signal_time dual-publish ~2min apart). Down from 3 pairs
  yesterday.
- WTI-flip: 3/6 green closed LONGs (-55.52 red 10-15, +138.66 / +143.36 /
  +147.71 green, -68.38 red 10-20, -57.10 red today, net +248.73);
  zero LONGs pending.
- Engine scans all 5/~30s. WTI session_skipped=215 = design (13:0xZ out
  of 0300-1100Z window). Pre-publish drop DAY 23: BTC br108-109 /
  DX br98 with signals=0 pub=0 and zero skips (intermittent — today's
  WTI 08:52 + DX 12:00/02:00 DID publish).

## Execution

- EA ALIVE: /consumers age 13s (v3.15, bal 5963.90/eq 5928.04) + per-1s
  exec/commands/poll + positions/sync in pod logs. SignalExecutor /logs
  count=0 = known shipping gap.
- EA polls all 5 symbols M1-only — timeframe-mismatch confirmed,
  explains H1 EXPIRED unacked pattern (0/3 H1 today).
- Poll (consumer_id=executor-11646892) found=false — zero engine ACTIVE
  pending, no stale >30min.
- Realized (close_time 10-21) -57.10 on 1 close (WTI LONG 250069595,
  08:52->11:26 ~2.5h). (10-20) -68.38 on 1 close. Bal 6021.00→5963.90
  (-57.10 exact).
- 1 OPEN, no orphans: BTC SHORT 249974472 (10-13 00:01Z ack, ~205h/
  ~8.5d, -33.60 decayed from -16.41 as BTC rallied, tracked long hold).

## Feed / infra

- M1 fresh all 5 (13:03Z ~1min) with real variance 4/5 (DX flat
  101.68x3 synth-suspect episode). "Synth fill (no MT4 ticks)" persists
  all 8 — mixed feed (partial ticks + synth-fill logging unchanged).
- H1 current-hour 4/5 (BTC/DX/WTI/SPX 12:00Z); XAU PARTIAL RE-STALL at
  10:00Z ~3h behind (was continuous yesterday) — WATCH.
- Pod 1/1 restarts 0 age 9h (~04:00Z redeploy). Compactors Completed
  9h/33h/2d9h (Failed streak over).
- Store 39,837 lines / 13.3M (DOWN from 51,477/17.3M, compactor
  trimmed). 19th clean day no 13:24Z truncation. /data 125.3M, 5
  backups + live — prune WATCH.
- Note: prompt's pvc-size-check override uses container name "c" which
  fails strategic-merge-patch (volume never mounts, /data missing).
  Must match pod container name (used pvc-size-check2 pattern).

## Actions

- BTC STARVATION 6 trading days — investigate regime/params (ACTION ITEM).
- Pre-publish drop DAY 23 — investigate pre-publish filter with no counter.
- WATCH: XAU H1 partial re-stall; XAU engine 4 trading days (1 from
  flag); /data prune rotation; DX M1 flat episode; BTC SHORT ~205h
  tracking; dup-publish persists (1 pair today); WTI-flip 3/6.

Full log: `logs/daily-trade-monitor.log` (=== 2026-10-21T09:00:00-04:00 ===).

## Addendum — 10:02 -04:00 follow-up (14:01-14:04Z)

No new signals in ~1h since morning run. TODAY still 4 engine
(WTI 08:52Z CONSUMED + DX 12:00Z dup-pair EXPIRED + DX 02:00Z
EXPIRED). No new closes (realized today still -57.10, 1 close).
1 OPEN BTC SHORT 249974472 (~206h, eq drift -2.44 on BTC rally).
EA alive (/consumers age 13s, v3.15, bal 5963.90/eq 5925.60) +
per-1s polls + syncs; poll all-5 found=false.

- Pre-publish drop DAY 23 persists + NEW scan-level proof from
  pod stdout: BTC `signals_generated=71` br109 / WTI
  `signals_generated=2` br7 at scan, yet same-cycle bar-ingest
  lines report `signals_generated=0/signals_published=0` for ALL
  symbols with zero skip counters. Drop is between scan and
  ingest publish. Intermittent (today's 4 DID publish earlier).
- H1 current-hour 4/5; XAU gap persists (09/10/13:00Z present,
  11+12:00Z missing) — partial re-stall WATCH.
- M1 fresh all 5 (14:02Z, real variance 4/5; 14:03Z flat =
  forming bar, normal). DX M1 tight-range episode continues.
- BTC starvation 6 trading days (last 10-13) — FLAG persists.
  XAU engine 4 trading days (1 from flag).
- Store 42,872 lines / 14.4M (UP +3k/+1.1M in 1h, normal pace,
  <20MB). 19th clean day no truncation. /data 126M prune WATCH.
- Pod 1/1 restarts 0 age 10h; compactors Completed.

Full log: `logs/daily-trade-monitor.log` (=== 2026-10-21T10:02:00-04:00 ===).

## Addendum — 13:04 -04:00 follow-up (17:01-17:04Z)

EXECUTION HEALTHY, FEED BEST in days. 2 NEW signals since 10:02 run:
BTC LONG H1 16:00Z CONSUMED str 107 (pub 16:00:31Z, ticket 250076664,
ack ~51s) + XAU LONG M1 16:42Z CONSUMED str 449 MAJOR (pub 16:42:30Z,
ticket 250078097, ack ~53s). TODAY now 6 engine (4 morning + 2 new).

- **BTC STARVATION BROKEN** (LONG 16:00Z CONSUMED/acked). NO starvation
  on any symbol: XAU/BTC/DX/WTI today, SPX 10-16 within 5 trading days.
- 1 NEW close: BTC SHORT 249974472 (10-13 ack) closed 10-21 14:43Z
  -47.39, held ~8.6d/~207h, ended red on BTC rally. Realized today
  -104.49 on 2 closes (WTI -57.10 + BTC -47.39). Bal 5963.90->5916.34,
  eq 5909.70.
- 2 OPEN, no orphans: XAU LONG 250078097 (-2.48) + BTC LONG 250076664
  (-1.31), both match today's acks, sync alive 17:02:32Z.
- EA alive (/consumers age 13s, v3.15) + per-1s polls + per-5s signal
  polls; poll all-5 found=false. SignalExecutor /logs 0 (known gap).
- Pre-publish drop DAY 23 persists (BTC br109 / DX br98-99 sig0 pub0
  zero skips; WTI session_skipped ~335 = design). Intermittent —
  today's 2 DID publish.
- No NEW dup-publish (still 9 pairs in 50-window, 1 pair today DX 12:00).
- M1 fresh all 5 (17:02Z, real variance 4/5, DX flat-tight
  synth-suspect). **H1 current-hour ALL 5 (16:00Z) — XAU gap backfilled,
  partial re-stall RESOLVED.**
- Pod 1/1 restarts 0 age 13h; compactors Completed.
- Store WARN: 51,498 lines / 17.4M (UP +8.6k/+3.0M in ~3h, ~2.9k/h
  elevated but <20MB). 20th clean day no truncation. /data 129.3M
  with 4 backups + live — prune WATCH.
- WTI-flip unchanged 3/6 net +248.73.

Full log: `logs/daily-trade-monitor.log` (=== 2026-10-21T13:04:00-04:00 ===).
