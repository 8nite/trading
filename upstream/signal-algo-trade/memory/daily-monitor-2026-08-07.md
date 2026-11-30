---
title: daily monitor 2026-08-07
date_modified: 2026-08-07
tags: [daily-monitor, compaction, store-growth, xauusd-silence, optimization-terminal, kubectl-run-note]
related: [LATEST-SUMMARY, daily-monitor-2026-08-06, signals-jsonl-compaction-procedure-2026-06-15, xauusd-signal-ack-gap-2026-06-15]
---

# 2026-08-07 Daily Trade Monitor

System health check run 05:00Z. Full results: `logs/codex-system-debug/LATEST-SUMMARY.md`. Summary of durable findings:

## Status
All core systems healthy: signal-api 1/1 Running, 0 restarts, healthz/readyz 200. Executor-11646892 polling all 5 symbols every ~5s with fresh heartbeats (01:00Z), 0 "non-live symbol" noise. 0 open positions (444 stored, all CLOSED) — no orphaned trades. Optimization loop in deliberate terminal state (run-098, all_done, loop_iteration=5 > MAX 4 by design; cron exits cleanly — do NOT reset state without new data).

## Confirmed: compactor cron now DAILY — 08-06 action item implemented
`signals-compactor` cronjob schedule is now `0 4 * * *` (48d old, last run 62m before check). Result: signals.jsonl normalized to 6.5MB/17,539 lines at 05:00Z (was 13.9MB/37,376 lines yesterday, and 23.3MB 16h post-compaction before the 08-06 manual fix). Store growth (~1.5MB/hr, ~2,650 lines/hr) is now bounded by a daily compaction cycle instead of weekly. bars_total=11,510 across 16 series, retention 5000/series — caps working. Post-compaction growth resumes as expected (17.5k lines ≈ 1h of growth + residual).

## XAUUSD: signal silence continues (0 signals since 08-06T01:52Z EXPIRED)
Executing EA is now ONLINE and polling XAUUSD normally (heartbeat 01:00:04Z, polls every ~5s) — the 08-06 overnight EA-offline root cause is resolved. But zero XAUUSD signals generated since 08-06T01:52Z (~27h). Not necessarily a problem: last XAUUSD bars traded Friday session; signals only fire on 1M close outside dense zone. WATCH: if silence persists into next week's full session, re-check strategy zones (USDINDEX is scanning: 26 breakouts/cycle, 1 signal generated today 04:00Z scan).

## Signals today (2026-08-07 UTC, up to 05:00Z)
- WTI: 1 CONSUMED (02:10Z) — executed and closed (no open positions). Most active symbol, as usual.
- XAUUSD: 0 (silence, see above).
- BTCUSD/SPX500/USDINDEX: 0 consumed. USDINDEX scan at 04:00Z: generated=1, published=0 (H1-vs-M1 poll mismatch carried from 08-05 — unfixed, low priority).

## Second run 14:05Z (daily-trade-monitor.log entry appended)
- Store: 47,255 lines / 18.2MB at 14:01Z, growth ~1.4MB/hr → **projects >20MB by ~15:30Z, before next cron compaction (08-08 04:00Z)** — escalate manual SOP compaction if it breaches. Composition: 23k log_entry (49%), 18k bar_upserted, 3k position_upserted. Executor heartbeat logs (~5s × 5 symbols) are the top growth driver, as found 08-06.
- XAUUSD zones recovered 2→6 (13:04Z→14:00Z), breakouts=1/cycle. Still 0 signals since 08-06T01:52Z EXPIRED (~36h). Executor polling XAUUSD normally. Watch persists.
- USDINDEX/BTCUSD H1-vs-M1 poll mismatch CONFIRMED at code level: `PollLatest` filters on timeframe (`file_store.go:623`), executor polls `timeframe=M1` for all symbols (seen in signal-api request logs), engine publishes USDINDEX/BTCUSD on H1 → H1 signals are structurally un-consumable (all EXPIRED/CANCELLED). Manual fix = EA polls without timeframe or with per-symbol H1. Carried since 08-05, still unfixed.
- WTI pipeline healthy: 42 CONSUMED of 83 in store; today's 07:41Z signal acked in 4.4s, ticket 249050371 OPEN (~6.4h, no orphan).
- SPX500: 5+ trading days silent (last 07-31T15:43Z CONSUMED); engine healthy (zones=14, breakouts=1/cycle) → market not forming qualifying session breakouts; ACTION ITEM, cannot auto-tune.

## Third run 17:10Z (daily-trade-monitor.log entry appended)
- Store breached 20MB (22.1MB/57,108 lines at 17:01Z, as projected by 14:05Z run) → **manual compactor job `signals-compactor-manual-20260807` ran 17:02:45Z**: 57,163→23,939 lines, 23.2MB→8.76MB, backup auto-created, sanity OK, pod restored 17:03:03Z (0 restarts). Recovery verified: bars fresh 17:02Z, engine bars_processed=1001 all symbols, executor polling.
- **WTI generated + executed immediately after compaction**: 17:03:00Z signal SHORT @77.289 → acked 0.67s → ticket 249061305 OPEN @77.297. Proves full pipeline healthy post-compaction.
- XAUUSD silence now ~39h (last 08-06T01:52Z EXPIRED); zones=5 breakouts=1, executor polling normally. WATCH persists.
- SPX500 now 5+ trading days silent (last 07-31T15:43Z) — starvation ACTION ITEM met.
- Recurring finding: store growth ~1.4MB/hr → >20MB breach recurs ~mid-day before 04:00Z cron. Options: second daily cron ~16:00Z or cut EA heartbeat logging (~5s × 5 symbols).

## Notes
- kubectl probe command fix: `kubectl run --rm --overrides=...` is REJECTED by this kubectl ("--rm should only be used for attached containers"). Working pattern: `kubectl run` without `--rm` → `kubectl wait --for=jsonpath='{.status.phase}'=Succeeded` → `kubectl logs` → force-delete pod. This is now baked into the check.
- Positions endpoint key is `count` (444), not `open_count`; derive open positions via `status != "CLOSED"` (0 today).
- Check-instruction drift: expected bar retention is 1000/series in the check text but store runs 5000/series; instructions may need updating (carried from 08-06).
- `/api/v1/logs` supports `since` (RFC3339), not `from`; executor log retention is only ~1.5h post-compaction (oldest ~12:45Z today). PVC probe pods intermittently fail ("/data not found") — use `grep -o` with simple quoting; nested awk/quotes break `--overrides` JSON.
- `/api/v1/signals/history` caps at 100; signals/history per-symbol breakdown works off that window.
