---
date_modified: 2026-08-25
tags: [daily-monitor, bar-feed, mt4-feed, social-svc, signal-active-unacked, store-watch, live-feed-stale]
status: stable
related: [LATEST-SUMMARY, daily-monitor-2026-08-24, unified-ea-v3-2026-08-11]
---

# Daily Monitor 2026-08-25 — ALL 5 live feeds DEAD 26-32h; NEW: social-svc WTI SHORT ACTIVE 12h+ never offered to EA (max_age=300 invisible) + not auto-cancelled; engine silent (0 logs)

**09:06-04:00Z full 9-check sweep:** ALL FIVE live M1 feeds stale — XAUUSD 08-24T10:57Z (26.1h), BTCUSD 04:27Z (32.6h, 24/7), USDINDEX 09:32Z (27.5h), WTI 08:49Z (28.2h), SPX500 06:41Z (30.3h). Worst outage recorded (08-24 was 2-8.7h). SignalTrader v3.10 synth-fills only EURUSD/GBPUSD/USDJPY (live_strategy=false, signals_generated=0, confirmed in pod logs 13:02Z). ZERO live-symbol ingest in entire window. **api-strategy-engine: ZERO logs** (limit=500 window contains only SignalTrader) — engine input-starved since 08-24T08:45Z (last engine signal). EA ALIVE: per-symbol polls all 5 every ~5s + generic poll with max_age_seconds=300, positions/sync 15s, but 0 ack/order/trade messages. EA still re-inits every 5 min exactly (Config loaded/Instruments loaded at :48:xx each cycle) — MT4 terminal instability loop persists.

**NEW FINDING — social-svc WTI SHORT stuck ACTIVE:** sig_20260825T004502_3c47816e9c06 WTI SHORT entry 84.586 SL 84.7138 TP 84.3304, published 08-25T00:45:05Z by source=social-svc (17 of 50 history signals are social-svc), expires 08-27T00:45Z, still ACTIVE with NO ack ~12h later. Generic poll returns found=true, but executor poll (max_age_seconds=300) returns found=false → signal past max_age is NEVER offerable to the EA, yet unlike the 08-21 BTCUSD social signal (auto-CANCELLED "stale entry price / past 300s poll max_age / unofferable") it was NOT cancelled. Investigate: social-svc integration + cancellation path for unofferable ACTIVE signals.

**Positions:** 0 OPEN of 462 (all CLOSED; newest 08-21 WTI 249254025). Store signals.jsonl 15,975 lines / 5.0M (above 10k guide, under 20MB flag; 04:00Z compactor healthy — down from 26.2k/8.3M yesterday pre-compaction). Pods healthy: signal-api-5f86b8f8df-mmzgd 1/1 Running 0 restarts; compactor jobs Completed (last 9h ago).

## Watch list

| Symbol | Status | Note |
|---|---|---|
| XAUUSD | FAIL | bars 08-24T10:57Z (26.1h stale); MT4 not sending |
| BTCUSD | FAIL | bars 08-24T04:27Z (32.6h, 24/7 symbol); worst |
| USDINDEX | FAIL | bars 08-24T09:32Z (27.5h) |
| WTI | FAIL | bars 08-24T08:49Z (28.2h); social ACTIVE signal unacked |
| SPX500 | FAIL | bars 08-24T06:41Z (30.3h) |
| EURUSD/GBPUSD/USDJPY | synth only | fresh 1-min, live_strategy=false |

## Action items

1. **CARRIED CRITICAL:** ALL 5 live feeds dead 26-32h during Tuesday market hours — worst outage recorded. SignalTrader v3.10 only synth-fills FX 3. Engine input-starved → 0 engine signals since 08-24T08:45Z. MANUAL: MT4 terminal access.
2. **NEW:** social-svc WTI SHORT ACTIVE 12h+ never offered (executor max_age_seconds=300 → found=false) and not auto-cancelled (08-21 BTCUSD social cancel precedent exists). Check social-svc → signals store → cancellation path.
3. **CARRIED:** EA re-inits every 5 min exactly — MT4 terminal instability loop.
4. **CARRIED:** WTI 08-24T08:45Z EXPIRED UNCONSUMED; last CONSUMED 08-21T13:48Z.
5. **CARRIED WATCH:** BTCUSD 0 engine signals ever; SPX500 ~24 td silent.
6. **CARRIED:** Store 15,975/5.0M; watch before next 04:00Z compactor.

## UPDATE 17:03-04:00Z (midday re-run) — STATE CHANGE: feeds "fresh" but SYNTH-FILLED for all 8 symbols; engine LIVE on fabricated bars

Delta vs 09:00-13:00Z runs: **feeds no longer stale.** SignalTrader v3.10 now synth-fills ALL 8 symbols (`Synth fill: 1 bar(s) for X (no MT4 ticks)` every 30s) and bars ARE inserted for the 5 live symbols — pod logs 17:01-17:02Z: WTI/SPX500 `bars_inserted=1, live_strategy=true`, EURUSD/GBPUSD/USDJPY `live_strategy=false, inserted=0` (collect-only). Bars/history returns fresh timestamps 16:59-17:00Z for all 5 live symbols (~3min fresh at 17:03Z).

**Engine LIVE again on all 5 symbols** (scan summary every 30-60s, bars_total growing): XAUUSD M1 1210 bars/zones 9/breakouts 1/signals 0; WTI M1 1213/zones 6/breakouts 9/**signals_generated=3, published=0, skipped_no_session=349**; BTCUSD H1 323/zones 1/breakouts 12/signals 0; USDINDEX H1 359/zones 3/breakouts 9/signals 0; SPX500 M1 1244/zones 15/breakouts 1/signals 0. WTI config: `trade_longs=false, trade_shorts=true, session=0300-1100` — run at 17:00Z out-of-window, so 3 generated signals were session-skipped (expected by config; confirm window intent). 0 published signals today from engine.

**CRITICAL CAVEAT:** these are SYNTH bars — real MT4 ticks still absent. Any engine signal generated now would be on fabricated prices. Fresh bar timestamps ≠ MT4 recovery. Recommend gating live trading on real-tick flag until MT4 reconnects.

**Executor:** alive, polls all 5 symbols every ~5s with max_age_seconds=300 (pod log 17:01:11Z), positions/sync 15s. **ACTIVE social WTI sig_20260825T004502 now DISPATCHED to executor 17:00:47Z** ("signal dispatched" consumer=executor-11646892) but age>max_age_seconds=300 → unexecutable; NO ack ~16h, no auto-cancel, expires 08-27. Last ack/order/ticket anywhere: 08-21T13:48Z (WTI 249254025). ZERO trade activity today.

**Store:** signals.jsonl 22,187 lines / 6.9M (grew +5,494 lines since 13:00 run — ingest+dispatch log volume; watch toward 20MB; 04:00Z compactor still healthy). Pods 1/1 Running 0 restarts. Positions 462, 0 OPEN.

### Action items (updated 17:03Z)

1. **CARRIED CRITICAL:** Real MT4 ticks STILL absent; synth-fill covers all 8 symbols now with bars INSERTED (live_strategy=true) → engine computes on fabricated bars. MANUAL: MT4 terminal access. Recommend gating live trading on real-tick flag.
2. **NEW 17:03Z:** social-svc WTI SHORT now proven DISPATCHED (17:00:47Z) but unexecutable (age>max_age_seconds=300) — manual cancel recommended (08-21 precedent). Watch for new social-svc signals doing the same.
3. **CARRIED:** Engine signal starvation since 08-24T08:45Z; 0 published today; WTI signals session-skipped (session=0300-1100 short-only) — confirm WTI session window intent.
4. **CARRIED:** breakouts>0 signals=0 with zero skip counters on BTCUSD(12)/USDINDEX(9)/SPX500(1) — uncounted filter path (confirmation/TP-distance).
5. **CARRIED WATCH:** BTCUSD 0 engine signals ever; SPX500 ~24 td silent.
6. **CARRIED WATCH:** Store 22,187/6.9M +5.5k/4h; monitor toward 20MB.
