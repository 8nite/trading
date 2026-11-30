---
title: Daily Monitor 2026-09-10
date_modified: 2026-09-10T13:05:00Z
tags: [daily-monitor, mt4-outage, synth-fill, signal-starvation, executor-alive, store-watch, exec-queue]
related: [daily-monitor-2026-08-26, LATEST-SUMMARY, signals-jsonl-compaction-procedure-2026-06-15, ea-v314-exec-queue-2026-09-05]
---

# Daily Monitor 2026-09-10 (13:00Z run)

## Headline
**All infra UP; executor ALIVE and polling; real MT4 ticks still absent (all bars synthetic). Engine scans all 5 symbols but published 0 — last published signal 2026-09-09T06:00Z (~31h).** Not 5-day starvation, but watch.

## Checks
| Check | Status | Detail |
|---|---|---|
| Signal History | WARN | 50 in window; latest BTCUSD LONG 2026-09-09T06:00Z CONSUMED (~31h). WTI last 09-08, XAUUSD last 09-03 EXPIRED, SPX500 last 08-28. 0 published today. |
| StrategyEngine | PASS* | All 5 scan ~30s. XAU M1 zones=5 br=1; SPX M1 zones=10 br=0; WTI M1 zones=9 br=5 session_skipped=434 (0300-1100Z out-of-window=design); DX H1 zones=6 br=4; BTC H1 zones=14 br=5. Stdout signals_generated>0 (XAU 1/DX 2/BTC 3) but published=0. |
| Bar Ingest | WARN | `source=SignalBarCollector` returns 0 logs; ingest only visible under SignalTrader as synth fills. Ingest-response signals not verifiable. |
| EA Execution | PASS* | `source=SignalExecutor` = 0 rows, BUT executor-11646892 proven alive: `GET /exec/commands/poll` ~1s + `POST /positions/sync` ~15s, all 200. 0 commands dispatched = nothing to execute. |
| Active Signal | PASS | exec/commands/poll count=0; `/signals/poll?consumer_id=executor-11646892` found=false. None pending. |
| Positions | PASS | 0 open / 475 total all CLOSED; no orphan. |
| Bars (all 5 live) | WARN | M1 latest 2026-09-10T12:59:00Z (~1.5min fresh) for XAU/BTC/DX/WTI/SPX — but SYNTHETIC "no MT4 ticks". H1 also fresh (BTC 11:00, DX/WTI 10:00, XAU/SPX 12:00). |
| Pods | PASS | signal-api 1/1 Running 0 restarts 8h; compactors Completed. |
| Store | WARN | 32,562 lines / 11.0M; compactor ran down from 09-09 40,908/14.0M. Above 10k line guide, under 20MB flag. |

## Key facts
- **MT4 real feed down (CARRIED):** SignalTrader synth-fills ALL 8 symbols "(no MT4 ticks)" (104/170 recent logs). Fresh bar timestamps do NOT indicate MT4 recovery. Engine computing on fabricated prices. Needs MT4 terminal access.
- **Executor log pipeline still broken:** `source=SignalExecutor` absent from `/logs`; liveness only provable via `/exec/commands/poll` + `/positions/sync`. (EA v3.14 exec-queue protocol live per `ea-v314-exec-queue-2026-09-05`.)
- **Zero-publication recurrence:** engine generates candidates (XAU/DX/BTC) but `published=0`; no new signal since 09-09. Same pattern as 2026-06-09 zero-publication note. Inspect confirmation/risk/TP-distance gating if it persists.
- 0 signal-starved the 5-trading-day rule (last published 1 day ago). WTI session filter 0300-1100Z = 31/50 signals, now out-of-window.

## Actions
1. MANUAL: MT4 terminal access — real ticks absent, all bars fabricated.
2. ACTION: watch engine published=0 with signals_generated>0; if no publish in next few days, audit breakout gating path.
3. MANUAL: restore executor log shipping (`source=SignalExecutor`) so execution audit doesn't depend on API probing.
4. ACTION: store 11.0M post-compaction; structured compaction only (preserve >=1000 bars/feed/symbol/TF + active signals/acks/positions; raw tail forbidden).

---

# Re-run 2026-09-10 14:00Z (10:00 local)

## Headline
**BREAKTHROUGH + NEW RISK: engine PUBLISHED and executor EXECUTED 3 signals today (13:30-13:47Z) — the multi-week publication/execution stall is broken. BUT all 3 were generated on SYNTHETIC bars ("no MT4 ticks"), so 3 real MT4 orders were placed on fabricated prices (SPX500 already stopped out).**

## Checks
| Check | Status | Detail |
|---|---|---|
| Signal History | PASS | 3 published+CONSUMED today: XAUUSD LONG 13:30:30Z str160 (ticket 249544582), WTI SHORT 13:33:30Z str139 (249544768), SPX500 LONG 13:47:02Z str116 (249545322). No 5-day starvation. Latest/symbol: XAU-WTI-SPX 09-10, BTCUSD 09-09, USDINDEX 08-20 (~21d). |
| StrategyEngine | PASS | All 5 scan ~30s. XAU M1 z7 br2; SPX M1 z5 br1; WTI M1 z13 br6 session_skipped=434 (0300-1100Z design); DX H1 z6 br4; BTC H1 z14 br5. Current signals=0/published=0 — publish path proven today. |
| Bar Ingest | WARN | `source=SignalBarCollector` = 0 rows; ingest only as SignalTrader synth fills. |
| EA Execution | PASS | executor-11646892 ALIVE + TRADING: 3 tickets today, positions/sync ~15s. `source=SignalExecutor` still 0 rows (log-shipping gap). |
| Active Signal | PASS | exec/commands/poll count=0; signals/poll found=false. |
| Positions | PASS | 2 OPEN matching today's signals: XAUUSD 249544582 LONG @4356.09 (+33.63), WTI 249544768 SHORT @96.86. SPX500 249545322 opened 13:47 closed 13:55 SL 7594.75 = -81.68. 478 total. |
| Bars (all 5) | WARN | Fresh ~1 min (13:59-14:00Z) but SYNTHETIC. |
| Pods | PASS | signal-api 1/1 Running 0 restarts 9h; compactors Completed. |
| Store | WARN | 35,326 lines / 12.0M; above 10k guide, under 20MB flag. |

## Key facts
- **Publication/execution stall BROKEN:** last published signal prior run was 09-09T06:00Z; now 3 signals 13:30-13:47Z, all acknowledged+executed by controller `executor-11646892` (real tickets, positions tracked). Supersedes the 13:00Z "published=0" concern.
- **NEW CRITICAL:** every signal was computed on synth-filled bars; SignalTrader still logs "Synth fill ... (no MT4 ticks)" for all 8 symbols. **Real orders on fabricated prices.** SPX500 LONG hit SL within 8 min (-81.68).
- **USDINDEX starvation watch:** no published signal since 08-20 (~21d, H1 short-only). Could be design; monitor against the 5-trading-day rule.
- Executor log shipping (`source=SignalExecutor`) still absent — liveness only via `/exec/commands/poll` + `/positions/sync`.

## Actions
1. CRITICAL MANUAL: MT4 terminal access — real ticks absent, 3 live orders placed today on synthetic prices. Consider gating live trading on a real-tick flag.
2. ACTION: USDINDEX no signal since 08-20 — confirm design vs. starvation.
3. MANUAL: restore `source=SignalExecutor` log shipping.
4. ACTION: store 35,326 / 12.0M — structured compaction only, watch 20MB.

---

# Re-run 2026-09-10 17:02Z (13:02 local)

## Headline
**Infra all UP; executor-11646892 ALIVE (546 exec-poll hits / 10m) and 1 OPEN position tracked; engine scans all 5 with 0 current signals/publishes. Real MT4 ticks STILL absent (all bars synthetic). No overall starvation, but USDINDEX now ~21 days signal-silent.**

## Checks
| Check | Status | Detail |
|---|---|---|
| Signal History | WARN | 50 window: 27 CONSUMED, 17 EXPIRED, 6 CANCELLED. Latest 09-10T13:47Z SPX500. Per symbol: XAU 13:30, WTI 13:33, SPX 13:47 (all today), BTCUSD 09-09, USDINDEX 2026-08-20 (~21d ≈ 15 trading days → STARVATION). No overall 5-day gap. |
| StrategyEngine | PASS | All 5 ~30s: XAU M1 z6 br2; SPX M1 z11 br3; WTI M1 z11 br15 session_skipped=536 (0300-1100Z design); DX H1 z6 br4; BTC H1 z14 br5. Current signals=0/published=0 (no qualifying breakout); publish path proven today. |
| Bar Ingest | WARN | `source=SignalBarCollector` = 0 rows; ingest only as SignalTrader synth fills. |
| EA Execution | PASS* | `source=SignalExecutor` = 0 rows (log-shipping gap), but 546 hits on `/api/v1/exec/commands/poll` in 10m + `/positions/sync` ~15s all 200. Route is `/api/v1/exec/commands/poll` (bare `/exec/...` = 404; prior notes omitted the prefix). |
| Active Signal | PASS | `/signals/poll?consumer_id=executor-11646892` found=false; exec/commands/poll count=0. |
| Positions | PASS | 1 OPEN XAUUSD 249544582 LONG @4356.09 (13:30:54Z, matches signal). WTI 249544768 + SPX500 249545322 CLOSED today. No orphan. |
| Bars (all 5) | WARN | M1 fresh 16:58–16:59Z (~4min) but SYNTHETIC (22/40 SignalTrader logs "no MT4 ticks"). |
| Pods | PASS | signal-api 1/1 Running 0 restarts 12h; compactors Completed. |
| Store | WARN | 44,196 lines / 15.1M. Under 20MB, above 10k guide. 5 rotated backups in /data (~104M total). |

## Key facts
- **MT4 real feed still down (CARRIED):** synth fills for all 8 symbols; fresh timestamps ≠ recovery. Engine computing on fabricated prices.
- **Executor liveness correction:** exec route is `/api/v1/exec/commands/poll` (with `/api/v1` prefix). Bare `/exec/commands/poll` 404s — the earlier "probe" path was wrong; liveness is real and continuous.
- **USDINDEX starvation:** no published signal since 2026-08-20 (~21d), H1 short-only. Escalate design-vs-starvation check.
- Only 1 position still open (XAUUSD LONG); today's WTI SHORT and SPX500 LONG both closed.

## Actions
1. CRITICAL MANUAL: MT4 terminal access — real ticks absent; engine + execution run on synthetic prices.
2. ACTION: USDINDEX ~21d signal-silent — confirm H1 short-only design vs genuine starvation.
3. MANUAL: restore `source=SignalExecutor` log shipping.
4. ACTION: store 15.1M + ~104M backups — trim old `signals.jsonl.backup.*`, structured compaction only.
