---
date_modified: 2026-09-10T17:05:00Z
tags: [summary, handoff, daily-monitor, compaction, store-watch, mt4-synth-fill, live-feed-dead, social-svc, signal-active-unacked, monitor-method, unified-ea-v3, executor-offline, synetic-price-trading]
status: stable
related: [daily-monitor-2026-09-10, daily-monitor-2026-08-26, daily-monitor-2026-08-25, daily-monitor-2026-08-24, daily-monitor-2026-08-21, unified-ea-v3-2026-08-11, deployment-2026-08-11-btcusd-rollback, signals-jsonl-compaction-procedure-2026-06-15, daily-monitor-observations]
---

# LATEST — 2026-09-10 17:02Z — INFRA UP; executor alive (546 exec-poll hits/10m) with 1 OPEN XAUUSD; engine scans all 5, 0 current publishes; real MT4 ticks STILL absent (all bars synthetic); USDINDEX ~21d signal-silent; store 44,196/15.1M

**09-10 17:02Z monitor (current):** All checks run. signal-api 1/1 Running 0 restarts 12h; compactors Completed. Signal history 50 window: 27 CONSUMED/17 EXPIRED/6 CANCELLED; latest 09-10T13:47Z SPX500 — no overall 5-day starvation. Per symbol: XAUUSD/WTI/SPX500 today (13:30/13:33/13:47, all CONSUMED), BTCUSD 09-09, **USDINDEX 2026-08-20 (~21d ≈ 15 trading days = STARVATION flag; H1 short-only, confirm design)**. Engine all 5 ~30s: XAU M1 z6 br2; SPX M1 z11 br3; WTI M1 z11 br15 session_skipped=536 (0300-1100Z design); DX H1 z6 br4; BTC H1 z14 br5; current signals=0/published=0 (publish path proven today). **Executor-11646892 PROVEN alive: 546 hits `/api/v1/exec/commands/poll` in 10m + `/positions/sync` ~15s, all 200. NOTE route has `/api/v1` prefix — bare `/exec/commands/poll` 404s (prior monitor probe path was wrong).** Positions: 1 OPEN XAUUSD 249544582 LONG @4356.09 (13:30:54Z, matches signal); WTI 249544768 + SPX500 249545322 CLOSED today; no orphan. Active signal none. Bars M1 fresh 16:58–16:59Z but **SYNTHETIC** (22/40 SignalTrader logs "no MT4 ticks"). `source=SignalExecutor` still 0 rows (log-shipping gap). Store **44,196 lines / 15.1M** (under 20MB, above 10k guide) + 5 rotated backups ~104M in /data. Full: memory/daily-monitor-2026-09-10.md; logs/daily-trade-monitor.log === 2026-09-10T13:02:00-04:00 ===. Actions: MT4 terminal access (real ticks absent); USDINDEX design-vs-starvation; restore SignalExecutor log shipping; trim store backups.

# PREVIOUS — 2026-09-10 14:00Z — PUBLICATION + EXECUTION STALL BROKEN: 3 signals published AND executed today (XAU 13:30Z, WTI 13:33Z, SPX 13:47Z); BUT all on SYNTHETIC bars ("no MT4 ticks") = real orders on fabricated prices; 2 positions OPEN; store 35,326/12.0M

**09-10 14:00Z re-run monitor (current):** 3 signals published and CONSUMED today — XAUUSD LONG 13:30:30Z str160 ticket 249544582, WTI SHORT 13:33:30Z str139 ticket 249544768, SPX500 LONG 13:47:02Z str116 ticket 249545322 — executor-11646892 alive and trading (positions/sync ~15s). This BREAKS the multi-week publication/execution stall (prior last publish 09-09T06:00Z). **NEW CRITICAL: every signal was computed on synth-filled bars; SignalTrader still logs "Synth fill ... (no MT4 ticks)" for all 8 symbols → 3 real MT4 orders placed on fabricated prices; SPX500 LONG hit SL in 8 min (-81.68).** 2 OPEN positions matching today's signals: XAUUSD 249544582 LONG @4356.09 (+33.63), WTI 249544768 SHORT @96.86; 478 total. Engine all 5 scanning ~30s (XAU M1 z7 br2; SPX M1 z5 br1; WTI M1 z13 br6 session_skipped=434 design; DX H1 z6 br4; BTC H1 z14 br5); current signals=0/published=0 because today's 3 already fired. Active signal none. Bars fresh 13:59-14:00Z but SYNTHETIC. `source=SignalExecutor` still 0 rows (log-shipping gap; liveness via exec/positions APIs). USDINDEX no signal since 08-20 (~21d; H1 short-only) — watch. Pods signal-api 1/1 Running 0 restarts; store 35,326 lines/12.0M (under 20MB flag). Full: memory/daily-monitor-2026-09-10.md; logs/daily-trade-monitor.log === 2026-09-10T10:00:00-04:00 ===. Actions: MT4 terminal access (real ticks absent; gate live trading on real-tick flag?), restore SignalExecutor log shipping, USDINDEX design-vs-starvation check.

# PREVIOUS — 2026-09-10 13:00Z — ALL INFRA UP; EXECUTOR ALIVE + POLLING; real MT4 ticks STILL absent (all bars synthetic); engine generates but publishes 0; last published signal 2026-09-09T06:00Z

**09-10 13:00Z monitor:** All checks run. signal-api 1/1 Running 0 restarts; store compactor ran (40,908/14.0M → 32,562 lines/11.0M). **Executor-11646892 ALIVE** — `/exec/commands/poll` every ~1s + `/positions/sync` every ~15s all 200 (note: `source=SignalExecutor` still returns 0 rows; liveness only via exec/positions APIs). Engine scans all 5 (~30s): XAU M1 zones=5 br=1, SPX M1 zones=10 br=0, WTI M1 zones=9 br=5 session_skipped=434 (0300-1100Z out-of-window=design), DX H1 zones=6 br=4, BTC H1 zones=14 br=5; **stdout signals_generated>0 (XAU 1/DX 2/BTC 3) but published=0** — no published signal since 2026-09-09T06:00Z (~31h). Signal history latest BTCUSD LONG 09-09T06:00Z CONSUMED; WTI last 09-08; XAUUSD last 09-03 EXPIRED; SPX500 last 08-28. Active signal NONE (exec poll count=0, signals/poll found=false). Positions 0 open / 475 all CLOSED. **Bars M1 fresh 2026-09-10T12:59:00Z (~1.5min) for all 5 live symbols BUT SYNTHETIC "no MT4 ticks" (104/170 SignalTrader logs) — do NOT read as MT4 recovery.** MT4 terminal access still required. Full: memory/daily-monitor-2026-09-10.md; logs/daily-trade-monitor.log === 2026-09-10T09:00:00-04:00 ===.

# PREVIOUS — 2026-08-26 17:01Z — PUBLISHER + ENGINE RECOVERED; EXECUTOR EA STILL DEAD (only failure point); 0 engine signals since 08-24; store growing fast; real MT4 ticks still absent

**09-06 03:15Z exec-queue go-live (server): signal-api `mt4-execqueue-20260905` deployed — remote execution queue live (`POST /exec/commands` admin, `GET /exec/commands/poll` consumer, `POST /exec/results`, `GET /exec/commands`, `exec_poll_seconds:1` in /config). Verified: empty poll 200, SL-less MARKET_BUY 400. EA v3.14 packaged (`releases/mt4/unified-ea/v3.14-exec-queue/`, md5 d4a9ccae) — MT4 terminal compile+attach is the remaining user step. Attached EA still reports v3.13. Full note: memory/ea-v314-exec-queue-2026-09-05.md.**

**08-26 17:01:46Z monitor (evening): SignalTrader ingests all 5 live symbols (fresh M1 17:00:00Z, live_strategy=true, synth-filled "no MT4 ticks"), engine scans all 5 every ~30s — both RECOVERED since 13:49Z. EXECUTOR = ZERO SignalExecutor logs in last 500 (no poll heartbeats; last ack 08-21T13:48Z ticket 249254025) → the single remaining failure point; signals cannot execute.** 17:01Z cycles: XAUUSD M1 zones=6 br=0; SPX500 M1 zones=17 br=0; WTI M1 zones=10 br=9 sig=0 session_skipped=476 (0300-1100Z, 17:00Z out of window — design); USDINDEX H1 zones=1 br=9 sig=0; BTCUSD H1 zones=1 br=12 sig=0. **CONFIRMED INTENTIONAL (was OBSERVE):** BTCUSD/USDINDEX on H1 (`*_h1.pine` files), XAUUSD long-only, USDINDEX short-only, WTI short-only + 0300-1100Z session — all documented pine config, no regression. 0 engine signals today; 2 social WTI ACTIVE unacked (00:15Z @80.464, 08-25T00:45Z @84.586) — poll(executor,max_age=300)=found=false; auto-cancel unimplemented. Positions 0 OPEN (462 total, all CLOSED). Store **35,054 lines / 11.4M** (+~6k/+4.8M in ~4h — fastest growth of outage; 20MB flag watch). Pods 1/1 0 restarts; compactors Completed. Details: memory/daily-monitor-2026-08-26.md; full: logs/daily-trade-monitor.log === 2026-08-26T17:01:46Z ===.

**08-26 14:01Z monitor (midday re-run): MT4 FULL-SILENCE (13:04Z) REPLACED by partial recovery — SignalTrader v3.11 re-inited 13:49:32Z, bootstrapped 600 bars, ingests all 5 live symbols ~per minute, synth-fills all 8 (`Synth fill ... no MT4 ticks`). Engine ACTIVE per ~60s all 5 symbols but on FABRICATED bars.** 0 engine signals since 08-24T08:45Z (~1.5 days). 14:01Z cycles: WTI M1 zones=10 breakouts=9 signals=0 **session_skipped=357** (session=0300-1100Z, out of window); USDINDEX H1 zones=1 breakouts=9 signals=0; BTCUSD H1 zones=1 breakouts=12 signals=0 (zero skip counters — uncounted confirmation/TP path); XAUUSD M1 zones=6 breakouts=0; SPX500 M1 zones=3 breakouts=0. Bars fresh-timestamped 14:00:00Z but SYNTHETIC — do NOT read as MT4 recovery. Executor trade-silent (no heartbeat/ack/ticket in last 200 logs; last trade 08-21 ticket 249254025); EA re-init loop every ~5 min persists. 2 ACTIVE social WTI SHORTs unacked >13.75h (08-26T00:15Z @80.464 + 08-25T00:45Z @84.586) past max_age=300 → unexecutable, auto-cancel still unimplemented. 0 OPEN positions. Store 26,935 lines / 8.8M (+~4.7k since 08-25T17:03Z; above 10k guide, under 20MB flag). Pods 1/1 0 restarts. Details: memory/daily-monitor-2026-08-26.md.


**08-25 17:03-04:00Z monitor (midday re-run): feeds NO LONGER stale — SignalTrader synth-fills ALL 8 symbols (bars inserted, live_strategy=true) and engine scans all 5 live symbols every 30-60s (live_strategy=true, bars_inserted=1).** Morning's 26-33h stale state replaced by synthetic freshness — **do NOT read PASS bar timestamps as MT4 recovery; any engine signal today is on fabricated prices.** WTI: signals_generated=3, published=0, session_skipped=349 (session=0300-1100 UTC; 17:00Z out-of-window — short-only session config, confirm intended). BTCUSD(12)/USDINDEX(9)/SPX500(1)/XAUUSD(1) breakouts>0 signals=0 with zero skip counters (uncounted filter path, carried). Executor polls all 5 symbols each 5s (max_age_seconds=300); ACTIVE social WTI sig_20260825T004502 **dispatched 17:00:47Z** but age>max_age → unexecutable, no ack ~16h, expires 08-27. Last ack/order 08-21T13:48Z. Store 22,187 lines / 6.9M (grew +5.5k/4h — ingest+dispatch logs; watch to 20MB). Pods 1/1 0 restarts. Details: memory/daily-monitor-2026-08-25.md.

**08-25 09:06-04:00Z monitor: ALL 5 live feeds stale — XAUUSD 26.1h / BTCUSD 32.6h (24/7) / USDINDEX 27.5h / WTI 28.2h / SPX500 30.3h.** SignalTrader v3.10 synth-fills only EURUSD/GBPUSD/USDJPY (live_strategy=false, signals_generated=0). ZERO live-symbol ingest in window. api-strategy-engine ZERO logs (input-starved since 08-24T08:45Z, last engine signal). EA alive (polls 5 symbols every ~5s + max_age_seconds=300, sync 15s) but 0 acks/orders; re-inits every 5 min (MT4 instability loop). Store 15,975 lines / 5.0M (compactor healthy). Pods 1/1 0 restarts.

**08-21 10:00-04:00Z monitor: WTI SHORT 13:48Z -> order 249254025 @86.25 OPEN (first trade of day, zero-latency ingest execution verified).** Signal history 50 (capped): WTI 31, XAUUSD 10, USDINDEX 5, BTCUSD 3, SPX500 1; CONSUMED 28, EXPIRED 17, CANCELLED 5, ACTIVE 0. signal-api pod 1/1 Running 0 restarts — NEW deploy rev107 @13:35Z image `mt4-fix-20260821` (rollout, not crash). Engine logging per-60s for WTI + SPX500 only; XAUUSD/BTCUSD/USDINDEX idle — bars stale.

**Trade today:** WTI SHORT 13:48Z "Ingest for WTI: executed 1 signal(s) from response (zero-latency)" -> "Order placed. Ticket=249254025 WTI SHORT Lots=0.07 Entry=86.250 SL=86.844 TP=84.692" — full lifecycle verified. Prior WTI 249233088 CLOSED.

**Feed outage (CARRIED CRITICAL):** ALL 5 live symbol M1 feeds dead 26-32h (XAUUSD 26.1h/BTCUSD 32.6h/USDINDEX 27.5h/WTI 28.2h/SPX500 30.3h) as of 08-25T13:01Z — worst outage recorded. SignalTrader v3.10 only synth-fills EURUSD/GBPUSD/USDJPY. Engine input-starved → 0 engine signals since 08-24T08:45Z. MANUAL: MT4 terminal access.

**NEW 08-25: social-svc WTI SHORT stuck ACTIVE unacked:** sig_20260825T004502 WTI SHORT 84.586 published 00:45:05Z by social-svc, expires 08-27, ACTIVE with no ack ~12h. Executor poll (max_age_seconds=300) → found=false, so never offerable; unlike 08-21 BTCUSD social signal it was NOT auto-cancelled. Investigate social-svc integration + unofferable-ACTIVE cancellation path.

**MT4 synth-fill persists (carried MANUAL):** `Synth fill: N bar(s) (no MT4 ticks)` for 3-5 synth symbols (SignalTrader.mq4:536-619) — M1 breakout detection degraded.

**Engine:** ZERO api-strategy-engine logs (limit=500 window = SignalTrader only) — input-starved since 08-24T08:45Z, silent not broken.

**Store:** signals.jsonl **15,975 lines / 5.0M** — above 10k guide, under 20MB flag; compactor daily 04:00Z active (healthy).

## Watch list

| Symbol | Status | Note |
|---|---|---|
| XAUUSD | SYNTH-WARN | bars fresh 17:00Z but synth-filled; engine live, 0 signals |
| BTCUSD | SYNTH-WARN | bars fresh 17:00Z but synth-filled; engine live (H1), 0 signals |
| USDINDEX | SYNTH-WARN | bars fresh 17:00Z but synth-filled; engine live (H1), 0 signals |
| WTI | SYNTH-WARN | bars fresh 17:00Z but synth-filled; engine live, breakouts session-skipped (0300-1100); social ACTIVE unacked |
| SPX500 | SYNTH-WARN | bars fresh 17:00Z but synth-filled; engine live, 0 signals |
| EURUSD/GBPUSD/USDJPY | collect only | fresh 1-min synth, live_strategy=false |
| **EXECUTOR EA** | **FAIL** | **ZERO logs in last 500 — offline since last ack 08-21T13:48Z; cannot execute signals; MT4 terminal access required** |

## Action items

1. **CARRIED CRITICAL (17:01Z):** Real MT4 ticks STILL absent — all bars synth-filled; engine computes on FABRICATED prices. Recommend gating live trading on real-tick flag until MT4 reconnects. MANUAL: MT4 terminal access.
2. **EXECUTOR OFFLINE = single remaining failure point (17:01Z):** publisher/ingest/engine recovered since 13:49Z, but ZERO SignalExecutor/poll logs in last 500 → even a fresh engine signal cannot execute. Last ack 08-21T13:48Z. Needs MT4 terminal access.
3. **CARRIED:** social-svc WTI SHORTs sig_20260826T001503 (00:15Z @80.464) + sig_20260825T004502 (@84.586) ACTIVE unacked, past max_age=300 → unexecutable; auto-cancel path unimplemented; manual cancel recommended (08-21 BTCUSD precedent).
4. **CARRIED:** Engine signal starvation since 08-24T08:49Z (2 trading days); WTI breakouts session-skipped post-1100Z by design (0300-1100Z config). USDINDEX/BTCUSD breakouts>0 signals=0 with zero skip counters — uncounted filter path (confirmation/TP-distance) still open.
5. **CONFIRMED (resolved OBSERVE):** BTCUSD/USDINDEX H1 + per-symbol direction/session configs are intentional (strategy `.pine` files) — no regression.
6. **Store WATCH (escalated):** 35,054 lines / 11.4M, +~6k/+4.8M in ~4h (ingest+dispatch logs); under 20MB flag; compactor 04:00Z; compaction must preserve >=1000 bars/symbol/timeframe + active signals/acks/positions (no raw tail -5000).

## Monitor-method (verified 08-17/08-21, unchanged)

`/signals/history` limit=50; live log sources are `SignalTrader` (EA v3.04 renamed from SignalExecutor/SignalBarCollector) + `api-strategy-engine`; poll needs `consumer_id=executor-11646892` -> 08-21 found=false (none ACTIVE); positions `open_count` null via jq, 1 OPEN listed (WTI 249254025); store size via busybox PVC mount `/data/signals.jsonl` works (08-20/08-21 runs); kubelet PVC-mount empty-dir quirk intermittently returns via `kubectl debug node` hostPath to `/var/lib/rancher/k3s/storage/pvc-<id>_algotrade_signal-api-data`.

## Long-history validation (B3, 2026-08-21)

New: `memory/long-history-verdict-2026-08-21.md` — re-validated the 5 live MT4
strategies over 10-20y of daily yfinance data (GC=F, CL=F, ^GSPC, DX-Y.NYB,
BTC-USD) via a simple daily-python port of the live S&R zone-breakout rules
(`scripts/long_history/`). Verdicts (full history): **XAUUSD edge holds** (PF
1.365); **WTI/SPX500/USDINDEX degrade** (PF 1.04-1.14, thin over the long run);
**BTCUSD fails** (PF 0.773). Prefix-truncation invariance PASS (no lookahead).
Live Pine files sha256-identical before/after (untouched). Recommendations
only — no auto live changes. Harness re-runnable offline from cache; 429/renamed
fetch faults handled with backoff + actionable errors + intact cache.

## Next-check focus

- **URGENT (17:01Z 08-26):** Publisher + engine RECOVERED since 13:49Z (synth-filled bars fresh 17:00Z, engine scans all 5 per ~30s) — but **EXECUTOR EA OFFLINE (ZERO SignalExecutor logs in last 500; last ack 08-21T13:48Z) = the single failure point**; even a fresh signal cannot execute. 0 engine signals since 08-24T08:49Z. 2 social WTI ACTIVE unacked (>17h & >40h) → unexecutable, manual cancel recommended (08-21 precedent). H1/direction/session configs confirmed intentional. Store 35,054/11.4M growing fast (+~6k/+4.8M in ~4h) — watch to 20MB. Details: memory/daily-monitor-2026-08-26.md.
- social-svc WTI SHORTs — acked/expired/cancelled by 08-27/08-28? Watch the unofferable-ACTIVE cancellation gap (auto-cancel path still unimplemented).
- Executor EA — poll heartbeats resume? ANY SignalExecutor log at all? If still zero, escalate: MT4 terminal access mandatory.
- Check for any NEW engine signals on synth bars — if published while MT4 disconnected, flag fake-price trades.
- signals.jsonl — 35,054 lines/11.4M, growing fastest of outage; keep under 20MB flag (04:00Z compactor healthy).