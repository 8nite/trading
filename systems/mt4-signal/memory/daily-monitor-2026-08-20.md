---
date_modified: 2026-08-20
tags: [daily-monitor, store-watch, mt4-synth-fill, social-svc-watch, spx500-starvation, usdindex-h1-consume-gap, btcusd-warmup]
status: stable
related: [LATEST-SUMMARY, daily-monitor-2026-08-19, unified-ea-v3-2026-08-11, signals-jsonl-compaction-procedure-2026-06-15]
---

# Daily Monitor 2026-08-20 — Engine healthy, EA traded WTI 13:40Z (lifecycle verified); MT4 synth-fill persists; store 17.6MB

**08-20 13:00-04:00Z monitor (3rd run): no new trades since 13:40Z WTI SHORT (still OPEN), all core green.** Signal history 50 (capped): WTI 32, XAUUSD 9, USDINDEX 5, BTCUSD 3, SPX500 1; CONSUMED 30, ACTIVE 6, EXPIRED 12, CANCELLED 2 — unchanged from 10:00 run. Engine logging healthy per-30-60s all 5 symbols to 17:04Z. WTI M1 zones=8-9 brk=7 signals_gen=3 pub=0 session_skipped=327 (17:00Z outside 0300-1100Z session = INFO, shorts-only); USDINDEX H1 brk=28 (09:55Z SHORT EXPIRED unacked); BTCUSD H1 warmup 470/600; SPX500 zones=14 brk=1. Position: 1 OPEN WTI SHORT 249233088 @86.372 (13:40Z) matches consumed signal, <24h. social-svc ACTIVE 6 unacked unchanged. Store 52,342 lines / 17.6MB @17:03Z — growth accelerated to ~1.0MB/hr (14.5MB->17.6MB over 3h), may breach 20MB pre-04:00Z compaction; compactor daily active.

**08-20 10:00-04:00Z monitor (2nd run): first trade of day — WTI SHORT 13:40Z full lifecycle.** Signal history: 50 (capped): WTI 32, XAUUSD 9, USDINDEX 5, BTCUSD 3, SPX500 1; CONSUMED 30, ACTIVE 6, EXPIRED 12, CANCELLED 2. **NEW since 09:00 run: WTI SHORT 13:40Z CONSUMED by executor-11646892 -> order_ticket 249233088, "placed by executor", acked_at 13:40:01Z, position OPEN @86.372.** Full signal->ack->position path working again after zero-trade morning. No engine signal starvation.

**Engine logging healthy** all 5 symbols to 14:04Z. WTI M1 zones=11 brk=3 signals_generated=2 (session_skipped=211; 0300-1100Z session, now outside window = INFO not failure; WTI trades shorts only). XAUUSD zones=8 brk=2, SPX500 zones=14 brk=1 (recovered from brk=0), USDINDEX H1 brk=28, BTCUSD H1 467/600 bars warmup.

**MT4 synth-fill persists (carried MANUAL):** "Synth fill: N bar(s) (no MT4 ticks)" still for all 8 symbols via SignalTrader.mq4:536-619 — MT4 terminal NOT delivering OnTick bars; flat synthetic bars cannot form breakout zones, so M1 breakout detection degraded (XAUUSD brk=2, SPX500 brk=1 despite zones present). Despite this, WTI signal generated + consumed today (session-window signal). Prices move server-side.

**social-svc ACTIVE 6 unacked** unchanged: poll(consumer_id=executor-11646892) returns WTI LONG 01:15Z (exp 08-22) + BTCUSD LONG 08-19 00:15 & 20:45, WTI LONG 08-19 00:45, XAUUSD SHORT 08-19 02:45 & 08-20 00:45. EA max_age=300 filtered poll never dispatches — MANUAL: confirm social-svc trading intent + consumer.

**Positions:** 1 open WTI SHORT 249233088 @86.372 (13:40Z, matches consumed signal, <24h, no orphan). Prior XAUUSD LONG 249214911 + SPX500 SHORT 249215064 CLOSED.

**Store: signals.jsonl 43,132 lines / 14.5MB @ 14:02Z** (busybox PVC mount worked this run). Growth slowed to ~0.42MB/hr vs 0.85MB/hr yesterday; still possible to approach 20MB before 04:00Z compaction. Compactor (0 4 * * *) active, ran today (backup 20.4MB pre-compaction).

## Watch list

| Symbol | Status | Note |
|---|---|---|
| WTI | healthy/ACTIVE | TRADED 13:40Z SHORT -> order 249233088 OPEN; session 0300-1100Z |
| XAUUSD | healthy | brk=2 today, no new signal since 08-19 14:11 LONG (consumed) |
| SPX500 | WATCH/retiring | ~21 td silent (last 07-31 CONSUMED); zones 14 brk=1 recovered; PF~0.50 |
| USDINDEX | WATCH | H1 brk=28; 09:55Z signal EXPIRED unacked — H1 consumption gap (MT4 MANUAL) |
| BTCUSD | WATCH | 0 engine signals ever; H1 warmup 470/600 bars |

## Action items

1. **EA traded (NEW GOOD):** WTI SHORT 13:40Z CONSUMED -> order 249233088 OPEN. Lifecycle verified.
2. **MT4 synth-fill (carried):** MT4 terminal not delivering OnTick bars -> flat synthetic bars -> M1 breakout detection degraded. MANUAL: check MT4 terminal connectivity + EA chart tick flow.
3. **social-svc ACTIVE 6 unacked (carried).** MANUAL: confirm trading intent + consumer path.
4. **USDINDEX H1 signal 09:55Z EXPIRED unacked** — H1 consumption path unverified, MT4-side MANUAL (carried since 08-11).
5. **Store WATCH:** 17.6MB/52k lines @17:03Z; growth accelerated ~1.0MB/hr (14.5MB->17.6MB over 3h since 10:00 run); may breach 20MB pre-04:00. Compactor daily active.
6. **BTCUSD warmup** 470/600 H1 bars (WATCH).
7. **SPX500** ~21 td silence, concept retiring (WATCH).

**08-20 09:00-04:00Z monitor (1st run): core green, 0 trades today.** signal-api pod 1/1 Running 0 restarts (9h, recreated ~04:00Z via compactor-adjacent restart, not a crash). Engine logging healthy per-minute on all 5 symbols to 13:02Z. **NEW FLAG: EA posting "Synth fill: N bar(s) (no MT4 ticks)" for ALL 8 symbols every ~60s** — MT4 terminal is not delivering OnTick bars to SignalTrader; EA falls back to flat OHLC=prevClose/vol=0 synthetic bars that cannot form breakout zones. Bars are fresh (12:59-13:00Z) and prices move, so server-side ingest OK, but M1 breakout detection is degraded (XAUUSD brk=1, WTI brk=0, SPX500 brk=0 all day). SignalTrader.mq4:536-619 synthesiser confirmed as source of flat-bar posting.

**Engine signal today: USDINDEX SHORT published 09:55Z -> EXPIRED unacked** (H1 brk=28 all day; H1 consumption path still unverified — MT4-side MANUAL, carried since 08-11). No M1 signals today (market not qualifying: WTI now outside its 0300-1100Z session window = session_skipped=211 expected; XAUUSD/SPX500 breakouts ~0). No starvation — engine generated today.

**No trades today (0 Placed/ACK/CLOSED).** Last consumed engine signals: 08-19 (WTI 08:05 SHORT, WTI 11:53 SHORT, XAUUSD 14:11 LONG -> pos 249214911 @4471.48 CLOSED, SPX500 14:16 SHORT -> pos 249215064 @7721.6 CLOSED). All positions now CLOSED, no orphans, no >24h open.

**social-svc ACTIVE ESCALATES 4->6 unacked:** BTCUSD LONG 08-19 00:15 & 20:45, WTI LONG 08-19 00:45 & 08-20 01:15, XAUUSD SHORT 08-19 02:45 & 08-20 00:45. EA per-symbol max_age_seconds=300 filtered poll never dispatches 10h+ social signals (only unfiltered poll does). MANUAL: decide social-svc trading intent + consumer.

**Signal history (API window, capped):** WTI 31, XAUUSD 9, USDINDEX 6, BTCUSD 3, SPX500 1; CONSUMED 29, ACTIVE 6, EXPIRED 13, CANCELLED 2. Method unchanged: /signals/history limit=50, live log sources SignalTrader + api-strategy-engine, poll needs consumer_id=executor-11646892.

**Store:** signals.jsonl **14,156,563 bytes / 40,159 lines @ 13:02Z** via `kubectl debug node` hostPath (busybox PVC-mount still returns empty dir — kubelet quirk persists). Grown 9.7MB->14.1MB since 08-19; ~0.85MB/hr => WILL breach 20MB action flag before 04:00Z compaction tonight. Compactor (0 4 * * *) active, ran today (backup 20.4MB pre-compaction). WATCH — consider mid-day compaction if >20MB pre-04:00.

## Watch list

| Symbol | Status | Note |
|---|---|---|
| WTI | healthy | Session filter limits to 0300-1100Z; signals 08-19, shutdown outside window |
| XAUUSD | healthy | Consumed 08-19 14:11 LONG; brk=1 today, no signal yet |
| SPX500 | WATCH/retiring | ~20 trading days silent (last 07-31 CONSUMED); zones 5 brk 0; PF~0.50 |
| USDINDEX | WATCH | H1 signal today 09:55Z EXPIRED unacked — H1 consumption gap (MT4 MANUAL) |
| BTCUSD | WATCH | 0 engine signals ever; H1 breadth 466/600 bars, warmup continues |

## Action items

1. **EA synth-fill (NEW):** MT4 terminal not delivering OnTick bars -> flat synthetic bars -> M1 breakout detection degraded. MANUAL: check MT4 terminal connectivity + EA chart tick flow.
2. **social-svc ESCALATING 4->6 unacked ACTIVE.** MANUAL: confirm trading intent + consumer path.
3. **USDINDEX H1 signal today EXPIRED** — H1 consumption path unverified, MT4-side MANUAL (carried since 08-11).
4. **Store WATCH:** 14.1MB/40k lines, ~0.85MB/hr growth; likely >20MB pre-04:00 compaction. Compactor active.
5. **BTCUSD warmup** 466/600 H1 bars (WATCH).
6. **SPX500** ~20 td silence, concept retiring (WATCH).

## Next-check focus

- Confirm whether synth-fill resolves (MT4 terminal fix) — does XAUUSD/WTI brk count recover?
- social-svc ACTIVE count (6) — expiry roll-off vs new arrivals.
- signals.jsonl size at next run — breach risk before 04:00.