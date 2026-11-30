---
title: Daily Monitor 2026-09-17
date_modified: 2026-09-17T05:10:00Z
tags: [daily-monitor, mt4-outage, synth-fill, executor-alive, stable, store-watch, optimization-all-done]
related: [daily-monitor-2026-09-10, LATEST-SUMMARY, signals-jsonl-compaction-procedure-2026-06-15]
---

# Daily Monitor 2026-09-17 (05:08Z run)

## Headline
**All infra UP, STABLE — 6 PASS + 1 caveat. Executor ALIVE polling all 5 symbols every ~1s. Real MT4 ticks still absent (all bars synthetic, day ~27). Engine scans all 5 but 0 published since 2026-09-10. Loop iteration 5 terminal intentional (optimization all_done).**

## Checks (logs/codex-system-debug/LATEST-SUMMARY.md)
| Check | Status | Detail |
|---|---|---|
| k8s pods | PASS | signal-api 1/1 Running 0 restarts 57m (daily compactor recycle); compactors Completed (29826960 60m, 29825520 25h, 29824080 2d1h). |
| signals.jsonl | PASS | 13,392 lines / 4.5M — shrank -1,247 vs 09-16 (compactor trimmed). Well under 50k/20MB flag. bar_retention_bars=5000. |
| Bar ingest XAUUSD | PASS* | bars_total=8451, XAUUSD in strategies, XAU M1 last_bar 05:00:00Z (fresh, synthetic). BTCUSD/USDINDEX H1 confirmed intentional (`*_h1.pine`). WTI session_skipped=252 (0300-1100Z design). |
| Executor stale noise | PASS* | `source=SignalExecutor` 0 rows (log-shipping gap, known artefact). Executor alive: exec/commands/poll ~1s + signals/poll all 5 symbols (incl XAUUSD, max_age_seconds=300) + positions/sync ~15s, all 200. |
| Signal activity | PASS | 0 OPEN / 479 total CLOSED, no orphan. Newest CONSUMED XAUUSD LONG 09-10T22:04; no new publish since (7d). signals_active 81 = TTL artefacts. |
| Optimization cron | PASS* | phase=all_done, cycle 10, loop_iteration=5 (>MAX=4 terminal intentional), last_run_id=run-098, CSV sync 09-16 OK (+993 WTI). Do NOT reset. |
| Codex debug cron | PASS | Latest dir 20260917-010001 (today 01:00). Runnable. |

## Key facts
- **MT4 real feed DOWN (CARRIED day ~27):** SignalTrader synth-fills ALL symbols "(no MT4 ticks)". Fresh bar timestamps do NOT mean MT4 recovery. Needs MT4 terminal access.
- Engine scan summaries consistent: XAU M1 z4 br1, SPX M1 z11 br2, WTI M1 z7 br0, BTC H1 z18 br9 sig6, USDINDEX H1 z6 br4 sig2 — all published=0 (correct filter on fabricated series).
- signal/position store healthy. No compaction needed.
- optimization-state.json: all_done intentional — restart only with new data/objectives + deliberate MAX_LOOP_ITERATIONS bump.

## Actions
1. MANUAL (carried): MT4 terminal access — real ticks absent ~27 days; synthetic keeps healthz green but live signals not real-market.
2. MANUAL: restore SignalExecutor log shipping (execution audit depends on API probing).
3. No compaction; no optimization reset; no executor recompile possible from this machine.