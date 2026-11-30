# Daily Monitor — 2026-10-20 (09:00 -04:00)

## Headline

EXECUTION HEALTHY (WTI 1/1 M1 acked ~0s instant, EA alive age 6s).
TODAY 4 engine: WTI LONG M1 11:44Z CONSUMED (since closed -68.38) + 2x DX
H1 EXPIRED dup-pairs (11:00Z + 06:00Z, H1 M1-only-poll pattern). BTC
STARVATION hits 5 trading days (last 10-13) — FLAG. Realized today -68.38.
Store TRIMMED 52k→40k. H1 stall RESOLVED (all current-hour). Dup-publish
RESUMES (3 pairs). Pre-publish drop DAY 22 (intermittent).

## Signal generation

- 50-window: USDINDEX 24 / WTI 14 / XAUUSD 6 / BTCUSD 4 / SPX500 2;
  25 CONSUMED / 25 EXPIRED / 0 ACTIVE.
- TODAY (4, Tue): WTI LONG M1 11:44Z dup-pair (second pub 11:46:02Z
  CONSUMED str 243, ticket 250056697, open 11:46:01Z ~0s ack, closed
  -68.38 in ~36min; first pub 11:44:31Z EXPIRED) + DX LONG H1 11:00Z
  dup-pair both EXPIRED (str 84, pub 11:00:31/11:02:01Z) + DX SHORT H1
  06:00Z dup-pair both EXPIRED (str 83, pub 06:00:30/06:02:15Z).
- Latest per symbol: WTI today, DX today → fresh. SPX 10-16 (2 trading
  days, OK). XAU 10-16 (2 trading days, OK). BTC 10-13 SHORT H1
  CONSUMED (str 63) = 7 calendar / 5 trading days (10-14,15,16,19,20)
  → STARVATION FLAG (meets 5-day rule).
- Dup-publish RESUMES after 1 clean day (10-19): 3 pairs today (WTI
  11:44, DX 11:00, DX 06:00), same signal_time dual-publish ~2min apart.
- WTI-flip: 3/5 green closed LONGs (-55.52 red 10-15, +138.66 / +143.36 /
  +147.71 green, -68.38 red today); zero LONGs pending.
- Engine scans all 5/~30s. WTI session_skipped=220 = design (13:0xZ out
  of 0300-1100Z window). Pre-publish drop DAY 22: scan summaries show
  BTC br103/sig_gen67 + DX br93/sig_gen52 → ingest pub 0 with zero
  skips (intermittent — today's H1 signals DID publish at 06:00/11:00).

## Execution

- EA ALIVE: /consumers age 6s (v3.15, bal 6021.00/eq 6029.10) + 841x
  per-1s exec polls + 77x signals/poll + 62x positions/sync in last 2000
  pod-log lines. SignalExecutor /logs count=0 = known shipping gap.
- EA polls all 5 symbols M1-only (incl BTCUSD/USDINDEX H1 strategies) —
  timeframe-mismatch confirmed, explains H1 EXPIRED unacked pattern.
- Poll (consumer_id) found=false — zero engine ACTIVE pending, no stale.
- Realized (close_time 10-20) -68.38 on 1 close (WTI LONG 250056697,
  11:46->12:22 ~36min). (10-19) +147.71 on 1 close (WTI LONG 250039852,
  08:44->16:21 ~7.6h). Bal 6089.38→6021.00 (-68.38 exact).
- 1 OPEN, no orphans: BTC SHORT 249974472 (10-13 00:01Z ack, ~169h,
  +8.77 improved, tracked long hold).

## Feed / infra

- M1 fresh all 5 (13:00:00Z ~1-2min) with real OHLC variance 5/5 —
  best feed, tick resumption holding. Zero "Synth fill" lines in last
  2000 pod logs.
- H1 current-hour all 5 (12:00Z) — stall RESOLVED (was 3-5h yesterday).
- Pod 1/1 restarts 0 age 9h (~04:00Z redeploy). Compactors Completed
  9h/33h/2d9h (Failed streak over).
- Store 39,569 lines / 13.3M (DOWN from 51,918/17.5M, compactor
  trimmed). 17th clean day no 13:24Z truncation. /data 124.7M, 5
  backups + live — prune WATCH.

## Actions

- BTC STARVATION 5 trading days — investigate regime/params (ACTION ITEM).
- Pre-publish drop DAY 22 — investigate pre-publish filter with no counter.
- Dup-publish RESUMES (3 pairs) — track; BTC SHORT ~169h tracking;
  /data prune rotation; WTI-flip 3/5.

Full log: `logs/daily-trade-monitor.log` (=== 2026-10-20T09:00:00-04:00 ===).

## Addendum — 10:03-04:00 run (14:03Z)
- NEW DX SHORT H1 14:00Z ACTIVE (str 171 MAJOR, pub 14:00:32Z, exp 14:05:32Z, dispatched 4x, ack pending at 14:03 check) — TODAY now 7 engine signals. WATCH: 5th straight H1 EXPIRE vs CONSUMED.
- BTC STARVATION 5 trading days (last 10-13) confirmed; pre-publish drop DAY 22-23 (BTC br103-104 -> 0, XAU br1 -> 0, zero skips).
- CORRECTION to 09:00 run: synth-fill lines DO persist at 14:02Z for all 5 live symbols (not zero) — mixed feed (variance + synth logging).
- Bars M1 14:01Z fresh all 5; H1 13:00Z current-hour all 5 (stall resolved). 1 OPEN BTC SHORT ~182h -8.67; realized today -68.38 (WTI LONG). Store 42,518/14.3M; /data 125.7M.
- Full log: `logs/daily-trade-monitor.log` (=== 2026-10-20T10:03:00-04:00 ===).

## Addendum — 13:02-04:00 run (17:02Z)
- No new signals in ~3h since 10:03 run — TODAY still 7 engine (06:00 x2 + 11:00 x2 + 11:44 x2 + 14:00 x1). 14:00Z DX SHORT H1 (was ACTIVE) now EXPIRED unacked = 5th straight H1 EXPIRE, M1-only-poll pattern holds.
- BTC STARVATION 5 trading days FLAG persists (last 10-13); pre-publish drop DAY 23 (BTC br104/sig_gen67 + DX br93/sig_gen52-53 -> pub 0, zero skips; BTC risk_skipped=1 intermittent).
- EA ALIVE age 8s (v3.15, bal 6021/eq 6004.44) + 837x exec polls + 82x signal polls + 63x syncs; poll found=false, 0 ACTIVE, no stale.
- 1 OPEN BTC SHORT 249974472 ~185h -16.41 (decayed from -8.67); no orphans. Realized today -68.38 (1 close), 10-19 +147.71. WTI-flip 3/5 green net +305.83.
- Bars M1 17:00Z fresh all 5 (~2min) real variance 5/5; H1 16:00Z current-completed (stall RESOLVED 2nd day). Synth-fill RESUMED for all 8 incl live 5 (32/50 trader logs) — mixed feed persists.
- Pod 1/1 restarts 0 age 13h; compactors Completed. Store WARN 51,477/17.3M (+9k/+3M since 10:03, ~3k/h elevated, near 20MB); 18th clean day no 13:24Z truncation confirmed post-window; /data 128.8M prune WATCH.
- Full log: `logs/daily-trade-monitor.log` (=== 2026-10-20T13:02:00-04:00 ===).
