# Daily Monitor — 2026-10-12 (09:03 -04:00)

## Headline
EXECUTION HEALTHY, store RECOVERED holding. TODAY 3 signals: BTC LONG H1 CONSUMED/acked ~47s (ticket 249962114, now OPEN -37.64) + DX LONG H1 dup-pair EXPIRED. SPX STARVATION 6 trading days (last 10-02).

## Signal generation
- 50-window: DX 26 / WTI 12 / BTC 5 / XAU 3 / SPX 4; 23 CONSUMED / 27 EXPIRED.
- Dup-publish persists: 12 pairs in window incl. today's DX 01:00Z (pub 01:00:31/01:02:31).
- Engine scans all 5/~30s. WTI session_skipped=327 = design. BTC H1 br=83 / DX H1 br=76, sig=0, zero skips = pre-publish drop DAY 11.
- SPX br=0 zones=7 → starvation is breakouts-absent, not filtering.

## Execution
- EA ALIVE: /consumers age 6s fresh (v3.15) + per-1s exec polls + position syncs in pod stdout. SignalExecutor /logs empty = known gap.
- Poll (consumer_id) found=false. 1 OPEN matches today's CONSUMED (no orphans, <24h). Realized today 0.00.

## Feed / infra
- M1 fresh all 5 but SYNTHETIC flat (no MT4 ticks since Aug — unchanged).
- H1 STALLED all 5 (BTC 11:00Z ~2h … DX 04:00Z ~9h, none current-hour).
- Pod 1/1 restarts 0 age 9h (~04:00Z redeploy). Compactors Completed, cron healthy.
- Store 37,317 lines / 13.0M live-writing; daily 04:00Z backups present. No action.

## Actions
- SPX 6-day starvation — regime/param review.
- Pre-publish drop DAY 11 — investigate.
- H1 aggregator stall — investigate.
- Watch: dup-publish pattern, store growth toward 20MB.

Full log: `logs/daily-trade-monitor.log` (=== 2026-10-12T09:03:00-04:00 ===).

## Addendum — 10:03 -04:00 run

- TODAY now 4 signals: NEW WTI SHORT M1 13:03Z EXPIRED unacked (str 81) — EA miss on matching
  timeframe; hypothesis BTC OPEN position-cap block (held since 01:01Z) or EA-side filter.
  Retained stdout (~35min) too short to verify EA polling at 13:02-13:07Z window.
- No NEW dup-publish (12 pairs in window incl. today's DX 01:00Z pair). SPX starvation 6 trading days.
- Engine unchanged: pre-publish drop DAY 11 (scan sig_gen BTC=55/DX=43 → published=0).
- NEW: XAUUSD M1 14:00Z shows real OHLC variance (O/H/L/C spread, vol 368) — first in days;
  others flat SYNTHETIC. Possible partial MT4 tick resumption for XAU — confirm next run.
- H1 stall WORSENED all 5 (3-10h; DX worst 04:00Z ~10h frozen bars_processed 699).
- 1 OPEN BTC LONG 249962114 (-30.92, ~13h, not orphaned). 0 closes today, realized 0.00.
  Bal 5714.78, eq ~5684. EA ALIVE (/consumers 7s + 833 exec / 76 signal polls per 2000 lines).
- Store 40,084 lines / 13.4M live-writing; backups 10-09/10/11/12 present; no action.
- Full log: `logs/daily-trade-monitor.log` (=== 2026-10-12T10:03:00-04:00 ===).

## Addendum — 13:03 -04:00 run

- No new signals since 10:03 run (still TODAY 4). All findings carried forward.
- H1 stall WORSENED intra-day 4/5: DX 04:00Z ~13h frozen (bars_processed 699), WTI 05:00Z ~12h,
  XAU 09:00Z ~8h, BTC 11:00Z ~6h. SPX IMPROVED to 14:00Z ~3h (was 08:00Z ~6h).
- 1 OPEN BTC LONG 249962114 decayed -30.92 → -43.98 (~16h held, <24h, not orphaned).
  0 closes today, realized 0.00. Bal 5714.78 / eq 5669.33. EA ALIVE (/consumers age 4s).
- Store GREW +8k/+2.7M since 10:03 run → 48,259 lines / 16.1M (~2.7k lines/h elevated;
  ~4h from 20MB at this pace). 4th clean day, no 13:24Z truncation. Compactors Completed.
  WATCH: confirm 04:00Z compactor trims tonight, else MANUAL structured compaction.
- Pre-publish drop DAY 12 (scan sig_gen BTC=55/DX=43 → published 0). SPX starvation 6 trading days.
  Poll found=false all 5. Pod same (age 13h, restarts 0).
- Full log: `logs/daily-trade-monitor.log` (=== 2026-10-12T13:03:00-04:00 ===).
