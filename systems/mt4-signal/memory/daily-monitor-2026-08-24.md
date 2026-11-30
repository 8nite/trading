---
date_modified: 2026-08-24
tags: [daily-monitor, xauusd, bar-feed, store-watch, mt4-feed, health-check, signal-expired-unconsumed, live-feed-regression]
status: stable
related: [LATEST-SUMMARY, daily-monitor-2026-08-21, unified-ea-v3-2026-08-11]
---

# Daily Monitor 2026-08-24 — 13:00Z REGRESSION: ALL 5 live feeds stale (XAUUSD 2.2h/WTI 4.3h/USDINDEX 3.6h/SPX500 6.4h/BTCUSD 8.7h); WTI SHORT 08:49Z EXPIRED unconsumed; no trades, 0 open

**13:04Z full 9-check sweep (daily monitor):** ALL FIVE live symbols' M1 bars stale — XAUUSD 10:57Z (2.2h), WTI 08:49Z (4.3h, REGRESSION vs 05:03Z fresh), USDINDEX 09:32Z (3.6h), SPX500 06:41Z (6.4h, REGRESSION), BTCUSD 04:27Z (8.7h). Feed restoration seen at 05:10Z (XAUUSD minutely, BTCUSD/USDINDEX hourly) did NOT hold — by ~13:00Z every live feed went dark. SignalTrader v3.04 now synth-fills only EURUSD/GBPUSD/USDJPY (non-live collect symbols); zero live-symbol M1 ingestion (1x XAUUSD backfill 10:58Z only). WTI engine STOPPED 08:49Z. **WTI SHORT published 08-24T08:49Z EXPIRED UNCONSUMED** — EA polled WTI every 60s across its 5-min window (consumer_id=executor-11646892, confirmed in API access log) but never acked → order not placed (suspected order-reject/price-drift on MT4 side). 0 POST /signals/ack in last 24h. 0 open positions (462 all CLOSED incl. prior WTI 249254025). USDINDEX H1 engine alive: zones=3 brk=9 sig=0 sustained, all skip counters 0 (filter pattern, no session/risk skip). Signal history: WTI 27/XAUUSD 11/BTCUSD 6/USDINDEX 5/SPX500 1; CONSUMED 23/EXPIRED 19/CANCELLED 8. Store signals.jsonl 15,662 lines / 5.1M (DOWN from 24.1k/8.0M after 04:00Z compactor). Pods healthy 1/1 0 restarts. MANUAL: MT4 terminal access needed for live feeds + WTI order-reject investigation.

**08-24 05:10Z health check (full 7-check sweep):** signal-api 1/1 Running 0 restarts (pod 59m). XAUUSD minutely restored — bars_total 1,063, last_bar 05:03Z, scans every minute, 3 zones. WTI + SPX500 healthy minutely (last 05:03Z). **NEW: BTCUSD + USDINDEX now receive ~hourly bars only** — BTCUSD last_bar 03:00Z (bars_total 321 ≈ 13.4 days hourly; scans stalled), USDINDEX last_bar 04:00Z (351). Strategies scan but see no new M1 closes. **No open positions** (462 store positions all CLOSED). Latest signal WTI SHORT CONSUMED 08-21T13:48Z; nothing since (no ACTIVE). Store signals.jsonl 15,662 lines / 5.1M — above 10k guide, well under 20MB flag; trending +1.6k lines/day; compactor daily healthy. Executor online — polls XAUUSD/BTCUSD 200 OK + positions/sync every cycle.

**XAUUSD RESTORED (vs 08-21 FAIL):** bars minutely fresh since ~08-23/24 (was zero since 08-20 17:15Z). MT4-side repair evidently happened between 08-21 and 08-24 — no signal-api change needed. Pipeline proven: bars flow → strategy scans → signals possible.

**BTCUSD/USDINDEX partially restored:** from zero ingests (08-21) to ~hourly bars (08-24) — still not minutely, so M1 strategies effectively dormant. Same root cause class: MT4 terminal feed config.

**Optimization:** phase=all_done terminal (loop_iteration=5 > MAX=4, run-098, deliberate exit coded 08-23T06:00Z — "Exiting without invoking opencode"). Day 15 observed. Do NOT reset without new data/objectives.

**Checks quirk:** EA logs post under log source `SignalTrader`, not `SignalExecutor` (health-check doc drift — adjust future checks).

## Watch list

| Symbol | Status | Note |
|---|---|---|
| XAUUSD | FAIL/REGRESSED | minutely restored at 05:03Z, then dead by 10:57Z (2.2h stale at 13:04Z); was HEALTHY |
| WTI | FAIL/REGRESSED | fresh at 05:03Z, last bar 08:49Z; last signal SHORT 08:49Z EXPIRED unconsumed |
| SPX500 | FAIL/REGRESSED | fresh at 05:03Z, last bar 06:41Z; ~22 td signal silent |
| USDINDEX | FAIL | hourly-only, last 09:32Z stale; H1 engine brk=9 sig=0 |
| BTCUSD | FAIL | hourly-only, last 04:27Z (8.7h); M1 strategy dormant, 0 signals ever |

## Action items

1. **CARRIED MANUAL (MT4 terminal):** ALL 5 live feeds stale at 13:04Z (regression from 05:10Z minutely restore — restore did not hold). SignalTrader v3.04 feeds only EURUSD/GBPUSD/USDJPY (collect-only). Verify EA per-symbol feed config + whether MT4 terminal dropped connection to all live symbols.
2. **NEW MANUAL (MT4 terminal):** WTI SHORT 08-24T08:49Z EXPIRED unconsumed — EA polled WTI every 60s during window but never acked → check EA order placement / order-reject / price-drift logs at MT4 terminal.
3. Store WATCH: down to 15,662 lines / 5.1M after 04:00Z compactor; no manual compaction (structured only, preserve ≥1000 bars/series + signals/acks/positions/logs).
4. Info: executor log source is `SignalTrader`; poll confirmed every 60s at :28s via API access log (consumer_id=executor-11646892).