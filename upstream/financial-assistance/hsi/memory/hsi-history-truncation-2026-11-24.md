---
title: HSI history truncation 2026-11-15→24 + depth guard
date_modified: 2026-11-24
tags: [hsi, data-pipeline, history, backfill, guard]
status: active
related: [hsi-pnl-reconcile-s1-cap-2026-11-20, hsi-profitability-levers-2026-11-14, hsi-history-fetch-stall-2026-07-22]
---

# History truncation (2026-11-24 fix)

## Symptom (live, 9 days)
- `hsi_history.parquet` collapsed 2542 (11-15 retrain) → 45 rows (09-21→11-24).
- Every run logged `ta_insufficient_history` (45 < 60) + 8× `predict_no_features`
  → `model=0.5` neutral; TA degraded. Blend ran blind ~11-15→11-24
  (final ~0.47–0.50 HOLD for the wrong reason).

## Root cause
- `data/` is gitignored → lost on the monorepo squash move; fresh parquet
  bootstrapped with `history_days: 60` (~45 trading days), never re-backfilled.
- `fetch_hsi_history` merge-upsert is correct — it just preserves whatever file
  exists. No depth check anywhere, so a short file silently poisons features.

## Fix (2026-11-24)
1. `backfill_history.py --years 10` → 2460 rows (2016-11-24→2026-11-24),
   Futu 45 preserved (keep-first). Verified: feats 2341 rows, model live
   (7d 0.952→capped 0.68), TA −0.54 BEAR, blend HOLD honest (relative-cancel).
2. `config/settings.yaml` `history_days: 60 → 365` — fresh bootstrap yields
   ~250 rows (covers ma120/trend_slope_60); Futu caps at ~1y anyway.
3. `scripts/run_signal.py`: `MAX_STALE_DAYS 3 → 5` (restore 11-20 Chung Yeung
   fix, lost in squash) + `MIN_HISTORY_ROWS 150` depth guard (abort 3 with
   backfill hint; 150 = 120 bars + 28d target floor) + removed duplicate
   `detail = ... no-trade band` line.
4. Regime filter block was intact (grep missed on case); verified live
   `regime_model_scale healthy (IC=+0.535, n=510)`.

## Verify
- `fetch_data.py --days 365`: merge prior 2460 / fetched 2460 / deduped 247 → 2460 kept.
- `run_signal.py --no-telegram`: no `predict_no_features`, no `ta_insufficient_history`.
- `pytest tests/test_regime.py`: 6 pass. Full suite: 74 pass, 1 pre-existing fail
  (`test_val_hsi_003_pessimistic_slippage_sweep`, documented 11-14, untouched).
