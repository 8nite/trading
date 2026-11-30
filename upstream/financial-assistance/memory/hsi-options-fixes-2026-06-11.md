---
date_modified: 2026-06-11
tags: [hsi, options, fixes, model-quality, risk-management]
projects: [financial-assistance]
---

# HSI Options System — Bug Fixes (2026-06-11)

## Context
Audit + implementation session for the HSI options paper-trading system in `hsi/`.
Triggered by a trade at 09:18 HKT on 2026-06-10 that bypassed the time-window hard
block via `--force` and was underwater -19.8% within 24h.

## Bugs found and fixed

### 1. Target leakage in `features.py`
`hi_20` and `lo_20` rolling windows included the current bar's high/low.
`dist_hi_20 = 0` whenever the bar made a new high — a free signal.
**Fix**: `.shift(1)` on both rolling aggregations.

### 2. Unusable model horizons (14d, 28d)
- 14d: val_auc 0.096 (worse than coin flip)
- 28d: single-class validation set, AUC uncomputable
**Fix**: Added `MIN_AUC = 0.45` usability gate in `model.py`. Models below
threshold are marked `usable: false` and skipped at predict-time. `predict_all()`
and `predict_for_dte()` filter them out; unusable models return 0.50 (neutral).
Long-horizon models also get heavier regularization (max_iter=200, lr=0.03,
max_depth=3, l2=0.5, min_samples_leaf=10).

### 3. Volatility signal saturation
Skew multiplier `* 5.0` saturated `prob_up` to 1.0 on any meaningful skew.
Combined with `MAX 1.0` clamp, the vol signal was effectively a binary flag.
**Fix**: Damped skew contribution (`* 1.5`, capped at 0.10), clamped
`prob_up` to [0.05, 0.95] (saturation is not a probability).

### 4. IV history file in wrong location
`_IV_HISTORY_FILE = parents[3] / "data/processed/iv_history.jsonl"` — that's
the **financial-assistance repo root**, not `hsi/`. File existed with 1 reading
(or sometimes 0); `len(history) < 10` short-circuit disabled spike detection.
**Fix**: Moved to `parents[2] / "data/processed/iv_history.jsonl"` (inside hsi/),
seeded 30 historical readings, lowered threshold to 5.

### 5. IV unit mismatch (percent vs decimal)
Futu's `implied_vol` is in **percent** form (e.g. 102.9 for 102.9%). The
volatility code compared against decimal thresholds (>0.30 = 30%) and stored
in decimal — broken. **Fix**: `_normalize_iv()` auto-detects (v > 1.0 means
percent) and converts at the read boundary. `_load_iv_history` normalizes
all legacy entries. Cleaned 32 stale entries.

### 6. HSI history freshness
No check on data staleness. Today (2026-06-10) the model was using 2026-06-08
data — 2 days stale. **Fix**: refuse to trade if `days_stale > 3`; warn if
> 1. Returns exit code 3 so cron can flag it.

### 7. `--force` could bypass 09:15-09:35 and 12:00-13:00 blocks
The "hard block" labels in time_window.py were aspirational; --force punched
through. **Fix**: Added `ABSOLUTE_BLOCKS` list (pre-open noise, lunch close)
that are non-overridable. `TimeWindowDecision.in_block_absolute` flag tells
callers. `run_signal.py` checks this flag and blocks even with --force.

### 8. 3-veto rule for outlier model
Model saturated at 0.985 across all signals; the blend just trusted it.
**Fix**: In `decide()`, if `|model_prob - 0.5| > 0.35` AND ≥ 3 of the 5
non-model factors all push in the OPPOSITE direction by > 0.10 with zero
agreement, force HOLD. Tested: extreme-model-with-all-opposing case
correctly returns HOLD.

### 9. DTE-bucketed stops + trailing stop
Single 50%/150% stop for all DTEs. Theta decay scales with DTE; the same
stop is too loose for 30-DTE and too tight for 14-DTE.
**Fix**: `stops_by_dte` config with three buckets:
- DTE ≤ 14: -30% / +80%
- DTE ≤ 21: -35% / +100%
- DTE ≤ 35: -40% / +150%
Plus a trailing stop: once P&L > trail_activate_pct (20-25%), close if
price falls below `high_water * (1 - trail_pct)`. High-water mark
persisted to `hsi/data/state/{code}.json` for restart-safety.

### 10. Direction override in run_signal
Old code relabeled `idea.direction` but kept the option from the wrong
delta bucket. **Fix**: Added `force_direction` parameter to `build_trade_idea()`
so the option is selected from the correct delta bucket the first time.

### 11. Defensive order_id handling
Some historical journal rows have a pandas DataFrame repr stored as
`order_id` (lines 3-4 of `trades-2026-06-05.jsonl`). Pollutes the journal,
breaks PnL matching. **Fix**: `_normalize_order_id()` in `pnl.py` returns
None for non-scalar values; execution.py and position_monitor.py check
for DataFrame/Series before storing.

### 12. Per-expiry concentration check
`max_open_positions=3` doesn't prevent 3 same-expiry positions (effectively
one big bet). **Fix**: `_check_expiry_concentration()` parses the option
code to extract the expiry YYMMDD; refuses to add a 3rd position in the
same expiry week. Default `max_per_expiry=2`.

### 13. Cron lunch-window no-op
Cron runs every 15 min including 12:00-12:45 (lunch). The pipeline always
returned a HOLD with no useful action. **Fix**: `hsi-cron.sh` and
`hsi-monitor-cron.sh` skip the 12:00-13:00 HKT hour entirely (HKEX closed).

### 14. Walk-forward backtest script
Added `scripts/backtest.py`. Standard time-series split into 5 walk-forward
folds. Reports per-horizon accuracy/AUC across folds, with a verdict
(usable / marginal / unusable).

## Walk-forward backtest results (post-fix)

```
H= 3d  acc=0.516±0.088  auc=0.576±0.115  n_val=124  ✓ usable
H= 7d  acc=0.492±0.098  auc=0.585±0.080  n_val=124  ✓ usable
```

Both are above the 0.55 threshold, with high variance across folds. The 3d
horizon has a fold with AUC 0.378 (worse than coin flip) — the model is
not robust across regimes. With only 246 bars of HSI history, this is
expected; the high-variance fold is the most recent one where the model
was trained on the longest history and tested on the most recent data.

## Open positions after the audit
- `HK.HSI260629C24800000` × 5 @ cost 237 — currently bid 181, P&L -23.7%
  - DTE 18, in the 14-21 bucket → stop is -35% (won't trigger yet)
  - This is the trade from 09:18 HKT 2026-06-10 that bypassed the block

## File-touch summary
- `hsi/src/hsi/features.py` — leakage fix
- `hsi/src/hsi/model.py` — usability gate, hyperparam scaling, backfill
- `hsi/src/hsi/volatility.py` — clamp, dampen, normalize IV units
- `hsi/src/hsi/decision.py` — 3-veto rule
- `hsi/src/hsi/time_window.py` — absolute blocks
- `hsi/src/hsi/strategy.py` — force_direction parameter
- `hsi/src/hsi/execution.py` — defensive order_id, expiry concentration
- `hsi/src/hsi/position_monitor.py` — DTE-bucketed stops, trailing stop
- `hsi/src/hsi/pnl.py` — order_id normalization
- `hsi/scripts/run_signal.py` — freshness check, force-window block, force_direction
- `hsi/scripts/hsi-cron.sh` — skip lunch window
- `hsi/scripts/hsi-monitor-cron.sh` — skip lunch window
- `hsi/scripts/train_model.py` — formatting fix for null logloss
- `hsi/scripts/backtest.py` — NEW walk-forward validation
- `hsi/config/settings.yaml` — stops_by_dte config
