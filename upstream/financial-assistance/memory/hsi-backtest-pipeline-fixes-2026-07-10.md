---
date_modified: 2026-07-10
tags: [hsi, options, backtest, model, leakage, embargo, data-volume, yfinance, retrain, forward-testing, features]
related: [[hsi-testing-phase-relaxation-2026-07-10]], [[hsi-options-fixes-2026-07-06]], [[hsi-multi-signal-decision-2026-06-06]]
---

# HSI Backtest/Model Pipeline Fixes — 2026-07-10

Fixed three methodological issues in the model/backtest pipeline that made
validation unreliable, then added a scheduled retrain + feature review for
forward testing. Root cause of "model has no edge" was largely an artifact of a
tiny, leakage-prone validation set.

## Bugs found + fixes

### Bug 1 — tiny dataset (Futu caps HK.800000 history at ~1 year)
`fetch_data.py` defaulted to `--days 365`; Futu OpenD returns at most ~246 daily
bars for HSI regardless of max_count (a 3650-bar request hung trying to page).
Result: 186 usable feature rows → val_n=38. The code itself admitted AUC was
noise at that size ("a single flipped label swings AUC 0.9 -> 0.1").
**Fix**: new `scripts/backfill_history.py` pulls ^HSI (10y, 2459 rows) from
yfinance and MERGE-FILLS the parquet (existing Futu rows preserved — they have
real turnover; yfinance only fills older dates). yfinance Close matches Futu to
the cent on overlaps. Backfilled to 2459 rows → val_n=480. yfinance was already
in the venv (no new dep).

### Bug 2 — full-replace fetch truncated history
`market_data.fetch_hsi_history` did `to_parquet` (full-replace), so a small
`--days` window would SHRINK history. Latent truncation risk.
**Fix**: merge-upsert (read existing, concat new, dedup by date keep-last). The
daily cron now refreshes the tail cheaply with `data.history_days: 60` while the
backfill is preserved. Added `data.history_days` config knob.

### Bug 3 — no train/val embargo (label leakage)
Forward labels look up to 28 days ahead, so train labels near the split boundary
peeked into the val price window (train/val not independent).
**Fix**: `_time_split(df, val_frac, embargo=horizon)` drops `horizon` rows
between train and val (purged/embargoed CV, López de Prado). Applied in
`model.py:fit` AND `backtest.py` walk-forward folds.

### Bug 4 (minor) — vol_ratio dropped turnover-less rows
Backfilled (yfinance) rows have turnover=0 → vol_ratio NaN → dropped by dropna.
**Fix**: `features.py` makes `vol_ratio_5_20` NaN/inf-safe with fillna(1.0).

## Trustworthy backtest result (10y, embargoed)

Production single-split (val_n=480): 3d AUC 0.552, 7d 0.541, 28d 0.539 usable;
14d rejected (0.422). All calibrated (Platt sigmoid).

Walk-forward 5-fold (n_val=1596 total): 3d 0.519, 7d 0.548, 14d 0.539,
**28d 0.611** (only clearly-usable). Edge improves with more training data
(latest fold strongest). Per-fold std is real but the signal exists.

INTERPRETATION: the model has weak-but-real directional edge, best at 28d. The
earlier "no edge / 0% hit rate" finding was an artifact of (a) tiny adversarial
val window and (b) the backtest_config counterfactual spanning only the early-July
V-rally regime. Real edge exists but is modest — not enough to lean on heavily.

## Key live implication (from feature_review.py)

Live options are DTE [4,11]; usable model horizons are [3,7,28]. predict_for_dte
interpolates, so DTE 4-11 options are driven mostly by the WEAK 3d/7d models. The
STRONGEST model (28d, AUC 0.61) is UNUSED live. Two options for forward testing:
(a) widen live DTE up toward 28 to engage the best model (more theta), or
(b) improve short-horizon features. Top features: ma60_dist, vol_60d, dist_hi_20,
vol_20d (28d is volatility-driven).

## Scheduled retrain + feature review (crontab)

- `scripts/hsi-retrain-cron.sh` — weekly Sun 04:00 EDT. Age-gated by
  `strategy.retrain_every_days` (14): no-op on the off week, `train_model.py
  --force` when due. No gateway dependency (trains offline on the parquet).
  Verified: the age-gate correctly skips when models are fresh.
- `scripts/feature_review.py` — monthly 1st 04:30 EDT. Read-only digest:
  per-horizon usability/AUC, permutation feature importance on the embargoed val
  set, and the DTE->model alignment warning.
- crontab: 127 -> 134 lines (5 original HSI entries preserved + 2 new).

## Files changed
- `src/hsi/market_data.py` — fetch_hsi_history merge-upsert.
- `src/hsi/model.py` — `_time_split` embargo param; fit passes embargo=horizon.
- `src/hsi/features.py` — vol_ratio_5_20 NaN-safe.
- `scripts/backtest.py` — walk-forward embargo.
- `scripts/fetch_data.py` — `--days` default from `data.history_days`.
- `config/settings.yaml` — added `data.history_days: 60`.
- `scripts/backfill_history.py` (new) — yfinance ^HSI merge-fill backfill.
- `scripts/hsi-retrain-cron.sh` (new) — age-gated weekly retrain.
- `scripts/feature_review.py` (new) — monthly review digest.
- `data/raw/hsi_history.parquet` — backfilled 246 -> 2459 rows (backup at
  /tmp/hsi_history_backup_246.parquet).
- `data/models/*.joblib` — retrained on 10y with embargo.

## Verification
- py_compile clean on all changed/new .py.
- backtest.py runs on 10y; retrain cron age-gate verified (skip on fresh models).
- feature_review.py runs, emits importance + DTE-alignment warning.
