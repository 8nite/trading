---
date_modified: 2026-08-21
tags: [daily-monitor, mt4-synth-fill, store-watch, wti-healthy, mt4-fix-20260821, redeploy-20260821]
status: stable
related: [LATEST-SUMMARY, daily-monitor-2026-08-20, unified-ea-v3-2026-08-11, signals-jsonl-compaction-procedure-2026-06-15]
---

# Daily Monitor 2026-08-21 — EA TRADED WTI 13:48Z (zero-latency ingest execution); signal-api redeployed mt4-fix-20260821; XAUUSD/BTCUSD/USDINDEX bars still stale

**08-21 10:00-04:00Z monitor: WTI SHORT 13:48Z -> order 249254025 @86.25 OPEN (first trade of day, full lifecycle + zero-latency ingest execution verified).** Signal history 50 (capped): WTI 31, XAUUSD 10, USDINDEX 5, BTCUSD 3, SPX500 1; CONSUMED 28, EXPIRED 17, CANCELLED 5, ACTIVE 0. signal-api pod 1/1 Running 0 restarts — NEW deploy rev107 @13:35Z image `mt4-fix-20260821` (rollout, not crash). Engine logging per-60s for WTI + SPX500 only (XAUUSD/BTCUSD/USDINDEX idle — bars stale). Position 1 OPEN — WTI SHORT 249254025 @86.25 matches consumed signal, <24h, no orphan. Store 18,068 lines / 6.0M.

**08-21 17:00-04:00Z monitor: WTI SHORT 249254025 still OPEN @86.25 (3.2h, <24h, no orphan).** Signal history 50 (capped) unchanged mix (WTI 31/XAUUSD 10/USDINDEX 5/BTCUSD 3/SPX500 1; CONSUMED 28, EXPIRED 17, CANCELLED 5, ACTIVE 0). NO starvation — WTI today 13:48Z consumed. Engine healthy per-30-60s WTI (zones=10 brk=19 sig=0 session_skipped=418 [0300-1100Z window]) + SPX500 (zones=7 brk=0 sig=0); NO XAUUSD/BTCUSD/USDINDEX engine logs (bars still stale). Bars: WTI 17:00Z, SPX500 17:00Z fresh; XAUUSD/BTCUSD/USDINDEX all 16.4h stale (00:34Z). Pod 1/1 Running 0 restarts. Active signal none. Store **24,103 lines / 8.0M** (~1MB/hr growth resumed; compactor daily 04:00Z active).

**Trade today:** WTI SHORT 13:48Z "Ingest for WTI: executed 1 signal(s) from response (zero-latency)" -> "Signal received: WTI id=sig_20260821T134800_b898baea333a action=OPEN dir=SHORT entry=86.24 SL=86.844 TP=84.692 source=ingest-response" -> "Order placed. Ticket=249254025 Symbol=WTI Dir=SHORT Lots=0.07 Entry=86.250 SL=86.844 TP=84.692". Full lifecycle verified. (Prior day's WTI 249233088 now CLOSED.)

**Engine (WTI + SPX500 only):** WTI M1 zones=16-17 brk=14 sig=0 session_skipped=298 (14:0xZ outside 0300-1100Z shorts-only window = expected INFO; brk 14->sig 0 within window is known param pattern). SPX500 M1 zones=14-18 brk=0 sig=0. NO engine logs for XAUUSD/BTCUSD/USDINDEX — bars not arriving (stale 00:34Z), engine idle for those 3. carried MT4-side MANUAL.

**Bars stale XAUUSD/BTCUSD/USDINDEX (CARRIED CRITICAL):** all 3 latest 08-21T00:34Z — 13.5h stale, market open (BTC 24/7). SignalTrader v3.04 only synth-fills EURUSD/GBPUSD/USDJPY/SPX500/WTI; those 3 not sent at all (documented in AGENTS.md health-check log). MANUAL: MT4 terminal access needed. WTI + SPX500 bars fresh to 14:00Z.

**MT4 synth-fill persists (carried MANUAL):** "Synth fill: N bar(s) (no MT4 ticks)" for the 5 synth symbols — MT4 terminal not delivering OnTick bars (SignalTrader.mq4:536-619). WTI still generated + traded within session despite flat bars.

**social-svc:** not re-audited this run (no ACTIVE in current 50-window; 0 ACTIVE).

**Store:** signals.jsonl **18,068 lines / 6.0M** (busybox PVC mount works). Above 10k-line guide, well under 20MB flag. Compactor daily 04:00Z ran today (23.9k/7.7M -> 18.1k/6.0M). WATCH only.

## Watch list

| Symbol | Status | Note |
|---|---|---|
| WTI | healthy/ACTIVE | TRADED 13:48Z SHORT -> order 249254025 @86.25 OPEN; session 0300-1100Z |
| XAUUSD | WATCH/FAIL | bars stale 00:34Z (13.5h) — MT4 not sending; engine idle |
| BTCUSD | WATCH/FAIL | bars stale 00:34Z (13.5h) — 24/7 symbol; engine idle |
| USDINDEX | WATCH/FAIL | bars stale 00:34Z (13.5h) — MT4 not sending; engine idle |
| SPX500 | WATCH/retiring | ~22 td silent (last 07-31 CONSUMED); zones 15-18 brk=0; PF~0.50 |

## Action items

1. **CARRIED CRITICAL:** XAUUSD/BTCUSD/USDINDEX bars 13.5h stale — SignalTrader v3.04 not sending those 3; engine cannot generate signals for them. MANUAL: MT4 terminal access (documented AGENTS.md 08-21 health check).
2. **NEW GOOD:** WTI SHORT 13:48Z -> order 249254025 OPEN; zero-latency ingest execution verified. No fix needed.
3. **NEW INFO:** signal-api redeployed rev107 13:35Z image mt4-fix-20260821 (0 restarts) — likely MT4-fix attempt; WATCH for bar restore on XAUUSD/BTCUSD/USDINDEX.
4. **CARRIED:** WTI session_skipped=298 persistent (0300-1100Z window, outside = expected INFO); brk 14->sig 0 within-window param pattern.
5. **Store WATCH:** 18,068 lines / 6.0M (10:01Z) -> **24,103 / 8.0M (17:01Z)**, compactor daily 04:00Z active, ~1MB/hr growth pre-compaction. Under 20MB action flag.

## Monitor-method (verified 08-17, unchanged)

`/signals/history` limit=50; log sources now `SignalTrader` (EA v3.04 renamed from SignalExecutor/SignalBarCollector) + `api-strategy-engine`; poll needs `consumer_id=executor-11646892` -> found=false (none active); positions open_count null via jq but 1 OPEN listed; store size via busybox PVC mount works.
