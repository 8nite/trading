---
title: StockAnalyst prices job — queue-clog fix
date_modified: 2026-07-29
tags: [stockanalyst, prices, polygon, bugfix, cron, dashboard, data-quality]
status: active
related: [INDEX, build-2026-07-20, k8s-deploy-2026-07-22]
---

# StockAnalyst daily prices job — queue-clog fix (2026-07-29)

## Symptom
Dashboard Stocks page showed quotes with dates from Jan 2026 or empty for liquid tickers (NVDA, GOOG, GOOGL, CALM, DECK, RMD). The daily prices job at `~/financial-assistance/stockAnalyst` was running 4h12m every day and exiting code 1. Only 5/4748 symbols had fresh quotes; 15,966 "successful" symbols hadn't been refreshed in >90 days.

## Root cause (4 compounding bugs in `src/services/symbolAssignmentService.ts` + `historicalSyncService.ts` + `prices.ts` + `polygonPriceProvider.ts`)

1. **Failure-priority inversion** — `getSymbolsNeedingData` added `failurePenalty = failedCount * 24h` to a symbol's priority score. Persistent failures accumulated ever-higher priority, permanently clogging the top-1000 queue with 999 junk tickers Polygon's free tier doesn't cover (OTC/pink-sheet/foreign ordinaries: `BCAC`, `NWSLL`, `GAM-PB`, `GBNXY`, `GDV-PH`, etc.). Real tickers never got reached.

2. **Empty results not recorded** — `historicalSyncService.sync` empty-result branch only incremented a local counter; never called `recordFailedSync`. So `failedCount` stayed at 0 for tickers that had returned empty for months. Even a correct priority scheme couldn't deprioritize them.

3. **Timeout was a no-op** — `prices.ts` used `Promise.race([sync, setTimeout-reject])`. The reject only set `process.exitCode=1`; `sync()` kept running (timers/fetches kept the event loop alive). Process actually exited 4h+ later when sync finished, with the stale exit code 1.

4. **429s swallowed** — `polygonPriceProvider.ts` caught all errors and returned `[]`, so the sync loop's rate-limit detector (`error.status === 429`) never fired, and the "fail-fast after 3 consecutive 429s" logic never triggered.

## Fix (4 files, all in `~/financial-assistance/stockAnalyst/src/`)

| File | Change |
|---|---|
| `services/symbolAssignmentService.ts` | Replaced failure-bonus with **exponential backoff**: `2^failedCount` days (capped 30). Symbols inside their backoff window are SKIPPED entirely. Priority is now purely age-based (`msSinceUpdate`). Failures never add priority. New `skippedByBackoff` counter in the assignment log. |
| `services/historicalSyncService.ts` | Empty-result branch now calls `recordFailedSync` (so backoff can kick in). Loop checks `signal?.aborted` at the top of each iteration and breaks cleanly. `sync()` signature gained optional 3rd arg `signal?: AbortSignal`. |
| `jobs/prices.ts` | Replaced fake `Promise.race` timeout with a real `AbortController`: timer calls `controller.abort()` after 30 min, the sync loop sees it and stops, process can actually exit. `clearTimeout` in `finally`. |
| `datasources/prices/polygonPriceProvider.ts` | Catch block rethrows on `status === 429` (or message includes "429"); other errors still return `[]`. Lets the sync loop's rate-limit detector fire and trigger fail-fast. |

## User-asked behavior — "if quota or rate limit, work other batches next run"

Now satisfied end-to-end:
- **Rate limit hit** → polygon provider throws 429 → sync loop detects it → `consecutiveRateLimits++` → at 3 consecutive, breaks ("fail fast") and exits. Untouched symbols stay at top of next run's queue.
- **30-min hard cap** → AbortController fires → sync stops mid-queue → process exits cleanly. Untouched symbols stay at top of next run's queue.
- **Individual failures** → `recordFailedSync` → backoff skips them for `2^N` days → queue opens up for real tickers.

## Cron status (verified)
- `30 17 * * *` (17:30 ET daily) — `cd /home/herbert/financial-assistance/stockAnalyst && ... ./scripts/run-all-cron.sh` — scheduled, will fire today.
- No stuck `data/run-all.lock`. No rogue `cli.js` processes.
- `run-all-cron.sh` rebuilds TS then runs `node dist/cli.js all` (parallel via `Promise.allSettled`). Other 4 subjobs (`symbols`, `fundamentals`, `statements`, `reports`) were already completing in <2 min; only `prices` was broken.
- Dashboard `push-stocks.sh` runs independently at `0 19 * * *` and reads SQLite `documents(type='prices')` via `MAX(date) DESC` per symbol — once prices job reaches real tickers, dashboard reflects it same day.

## Verification (2026-07-29 16:00 UTC, post-fix)
- `npm run build` clean (TS strict).
- Forced-batch smoke test: `PRICE_SYMBOLS=NVDA,GOOG,AAPL,MSFT,CALM,DECK,RMD` → 6/7 success (54 candles), DECK hit transient 429, **exit 0**.
- Queue smoke test: `PRICE_BATCH_SIZE=6` → 6 junk tickers (SGPIY etc.) returned DELAYED → all recorded as failures (`failedCount` 0→1/2). **exit 0**.
- Subsequent queue log: `skippedByBackoff: 8` — backoff is actively excluding previously-failed symbols.
- `symbols` job (one of the 5 `all` subjobs): unaffected, exits 0.
- `SGPIY` metadata after smoke test: `{"lastUpdated":"2026-07-29T16:04:58Z","failedCount":2}` → 4-day backoff active.

## Expected recovery timeline
- **Today (Jul 29)** 17:30 ET cron: queue still has ~471 never-attempted + oldest has_success symbols at the top. At 15s/symbol × ~1000 cap = ~4h. Each DELAYED response now records a failure → tomorrow they're backed off. Real tickers in the queue get fresh data.
- **Tomorrow (Jul 30)** onward: queue is clean of persistent junk; runs are fast; ~1000 symbols refreshed per day; ~16 days to cycle through the 15,966 very-stale "successful" symbols.
- Polygon free-tier throughput (5 req/min ≈ 12s floor) is the long-term ceiling; `PRICE_REQUEST_DELAY_MS=15000` is appropriately conservative.

## Key gotcha for future sessions
- **`recordFailedSync` sets `lastUpdated = now`**: this is intentional — the backoff window is measured from the *last attempt*, not from the last success. Don't "fix" this to use last-success or backoff math breaks.
- **`recordSuccessfulSync` resets `failedCount = 0`**: required so a symbol that recovers after transient failures immediately drops its backoff.
- **Backoff cap is 30 days**: a symbol that fails 5+ times consecutively is retried once a month, not never. Tune `MAX_BACKOFF_DAYS` if that's too patient/impatient.
- **Polygon "DELAYED" status ≠ rate limit**: it means the ticker isn't covered by the free plan (OTC/foreign/preferred/warrants). Returns 200 with empty `results`. Does NOT count against the 5/min quota. Only true 429s do.
