---
date_modified: 2026-07-22
tags: [hsi, futu, opend, bug, data-fetch, cron]
related: [build-2026-07-20]
---

# HSI history fetch stall — 2026-07-14 → 2026-07-22

## Symptom
HSI options cron ran on schedule (every 15min during HKT hours) but produced zero trades for 9 days. Dashboard showed latest trade = 2026-07-13. Signal pipeline exited 3 (`hsi_history_stale`) on every run; fetch step exited 0.

## Root cause
`client.py::hsi_history()` called `request_history_kline("HK.800000", ktype=K_DAY, max_count=days)` WITHOUT `start`/`end`. Futu OpenD's `request_history_kline` without an explicit date window returns a chunk starting from an internal cursor — for this symbol that resolved to ~1 year ago (2025-07-22 → 2025-10-15), NOT the most recent N bars. The merge-upsert in `market_data.py::fetch_hsi_history()` then deduped the stale chunk against the existing parquet (`prior: 2459, fetched: 2459, deduped: 60`), leaving the parquet frozen at 2026-07-10 while fetch exited 0. Signal pipeline's `max_stale_days: 3` guard correctly refused to run.

Confirmed via direct API test:
- `max_count=60, no start/end` → 2025-07-22..2025-10-15 (stale)
- `start='2026-05-23', end='2026-07-22', max_count=60` → 2026-05-26..2026-07-22 (correct, 40 rows)

Options chain fetch was unaffected (`get_option_chain` always takes explicit start/end), which is why OpenD connectivity / HK permission was not the suspect.

## Fix
`src/hsi/client.py::hsi_history()` now always computes `start = today - days`, `end = today` and passes both to `request_history_kline` (plus `max_count` as safety cap). After fix: fetched 2459 → 2467 (8 new trading days, Jul 13–22).

## Defensive guard added
`scripts/fetch_data.py` now emits `hsi_history_fetch_stale` (level=error) if the freshest bar is >4 days old after fetch. Previously a stale fetch exited 0 and only `run_signal.py` flagged staleness — hiding the root cause one step downstream.

## Reusable rule
**Futu `request_history_kline` requires explicit start/end.** Without them, it does NOT return the most recent N bars — it returns from an internal cursor (often stale by ~1y). Any new code using this endpoint must pass start/end computed from "today".

## Files changed
- `src/hsi/client.py` — added start/end to `request_history_kline` in `hsi_history()`
- `scripts/fetch_data.py` — added post-fetch staleness guard + `import pandas as pd`
