---
title: Daily Monitor 2026-09-18
date_modified: 2026-09-18T06:05:00Z
tags: [daily-monitor, mt4-outage, synth-fill, executor-alive, trading-resumed-on-synthetic, stable-watch, store-watch, optimization-all-done]
related: [daily-monitor-2026-09-17, LATEST-SUMMARY, signals-jsonl-compaction-procedure-2026-06-15]
---

# Daily Monitor 2026-09-18 (06:02Z run)

## Headline
**All infra UP, STABLE-WATCH. REGIME CHANGE: engine published + executor consumed 5 signals since 2026-09-17T08:30Z (WTI SHORT ×3, BTCUSD SHORT, BTCUSD LONG) and opened 1 LIVE OPEN position (BTCUSD LONG ticket 249683957, +$8.26) — first trading since 09-10. BUT all pricing still SYNTHETIC ("no MT4 ticks", day ~28): trades are being placed on fabricated prices. CRITICAL review needed.**

## Checks (logs/codex-system-debug/LATEST-SUMMARY.md)
| Check | Status | Detail |
|---|---|---|
| k8s pods | PASS | signal-api-8f9fbf4ff-g97zk 1/1 Running 0 restarts 59m; compactors Completed (29828400 60m, 29826960 25h, 29825520 2d1h). |
| signals.jsonl | PASS | 12,896 lines / 4.4M — shrank −496 vs 09-17 (compactor trimmed). Under 50k/20MB flag. bar_retention_bars=5000. |
| Bar ingest XAUUSD | PASS* | bars_total=7236, XAUUSD in strategies, XAU M1 fresh 04:59/05:00:00Z bars (volume 259, spread 19 — still synthetic). All 5 live symbols still synth-filled. |
| Executor stale noise | PASS* | `source=SignalExecutor` 0 rows (known log-shipping artefact). Executor alive: exec/commands/poll ~1s + positions/sync ~15s (last 05:02:14Z). |
| Signal activity | **WARN*** | 1 OPEN position BTCUSD LONG 249683957 sig_20260918T040000, opened 09-18T04:00:41Z @77313.68 SL76146/TP79048 lots 0.05 profit +8.26, age ~1h <24h NOT orphaned — but signal from SYNTHETIC bars. Newest XAUUSD signal still 09-10T22:04 (none since). |
| Optimization cron | PASS* | phase=all_done, cycle 10, loop_iteration=5 (>MAX=4 terminal intentional), last_run_id=run-098, CSV sync 09-17 OK (+793 WTI 135,204 rows). Do NOT reset. |
| Codex debug cron | PASS | Latest dir 20260918-010002 (today 01:00). Runnable. |

## Key facts
- **MT4 real feed DOWN (CARRIED day ~28):** SignalTrader synth-fills ALL 8 symbols "(no MT4 ticks)". Fresh bar timestamps ≠ MT4 recovery. Needs MT4 terminal access.
- **Regime change vs 09-17:** 5 signals published+consumed (WTI SHORT 08:30/13:35/13:48Z 09-17, BTCUSD SHORT 22:00Z 09-17, BTCUSD LONG 04:00Z 09-18) → 1 OPEN position. Yesterday: 0 published since 09-10, 0 OPEN. Pipeline now active end-to-end — on synthetic prices.
- signals_active 86 vs history ACTIVE 0 — TTL artefacts, no pending offerable signal.
- optimization-state.json: all_done intentional — restart only with new data/objectives + deliberate MAX_LOOP_ITERATIONS bump.

## Actions
1. **CRITICAL (new):** review BTCUSD LONG 249683957 — entered from synthetic-bar signal. Decide: gate executor on live_strategy, or accept synthetic trading. May need flatten/close if unintended.
2. MANUAL (carried): MT4 terminal access — real ticks absent ~28 days.
3. MANUAL (carried): restore SignalExecutor log shipping for execution audit.
4. No compaction; no optimization reset; no executor recompile from this machine.