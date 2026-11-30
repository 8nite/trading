---
date_modified: 2026-07-10
tags: [hsi, options, backtest, model, features, hyperparameters, walk-forward, feature-selection, permutation-importance]
related: [[hsi-backtest-pipeline-fixes-2026-07-10]], [[hsi-testing-phase-relaxation-2026-07-10]], [[hsi-options-fixes-2026-07-06]]
---

# HSI Model Optimization — Feature Engineering + Hyperparameter Tuning

Walk-forward backtested optimization cycle that improved model AUC by +0.04 to
+0.08 across all horizons. All four horizons (3d/7d/14d/28d) are now usable.

## Final walk-forward AUC (5-fold, 2459 rows, embargoed)

| Horizon | OLD (24 feats) | NEW (21 feats) | Δ |
|---------|---------------|---------------|---|
| 3d | 0.519 | 0.543 | +0.024 |
| 7d | 0.548 | 0.595 | +0.047 |
| 14d | 0.524 | 0.601 | +0.077 |
| 28d | 0.601 | 0.645 | +0.044 |

All horizons consistently ≥ 0.54; 7d/14d/28d clearly usable (≥ 0.55).

## What changed

### Feature engineering — lean 21-feature set (was 24)

**Added (6 new features from momentum + mean-reversion groups):**
- `ret_60d` — longer-term return (60-day momentum)
- `rsi_7`, `rsi_28` — short and medium RSI (was only RSI-14)
- `ma120_dist` — distance from 120-day MA (long-term trend context)
- `trend_slope_20`, `trend_slope_60` — linear regression slope of recent closes
  (captures trend direction/strength more robustly than raw returns)

**Dropped (9 features with zero or negative permutation importance):**
- `ret_3d`, `ret_20d` — redundant with ret_1d/ret_5d/ret_10d/ret_60d
- `macd_signal`, `macd_hist` — redundant with `macd` (kept macd only)
- `bb_pct` — redundant with MA distance features
- `ma10_dist` — redundant with ma5_dist/ma20_dist
- `lo_20`, `dist_lo_20` — consistently negative permutation importance
- `dow` — day-of-week had zero importance

**Key new contributors (permutation importance, top per horizon):**
- `trend_slope_60` — top 3 across ALL horizons (best single new feature)
- `ma120_dist` — top 5 for 7d/14d/28d (long-term trend context)
- `rsi_28` — top 5 for 7d (medium-term oscillator)

**Not included (tested, rejected):**
- VOLREG group (vol_120d, vol_pctile, atr_14, vol_of_vol) — actively DESTROYS
  long-horizon signal. When added to all groups, 28d AUC collapsed from .641 to
  .540. Do NOT re-add.
- SEASON group (tom, quarter_end, dom) — marginal, not worth the complexity.
- `ret_120d`, `ret_2d`, `mom_agree`, `zscore_20`, `zscore_60`, `bb_width` — all
  had zero or negative importance. Dead weight.

### Hyperparameters — unified across all horizons (was horizon-split)

OLD: h<=7 → (max_iter=300, lr=0.05, depth=4, l2=0.1); h>7 → (max_iter=200, lr=0.03, depth=3, l2=0.5, msl=10)

NEW (all horizons): `max_iter=300, learning_rate=0.05, max_depth=3, l2_regularization=0.5, min_samples_leaf=30`

Rationale: walk-forward grid search (108 configs) found depth=3 + l2=0.5 +
msl=30 optimal across ALL horizons. Shallower trees + heavier regularization =
lower variance, better generalization. The horizon split added complexity
without benefit.

### Optimization methodology
- Built `scripts/experiment.py` — standalone harness with configurable feature
  groups, walk-forward CV, permutation importance, and grid search.
- Round 1: tested 4 feature groups (mom, meanrev, volreg, season) incrementally
  against base. Identified winners (mom + meanrev) and harmful ones (volreg).
- Round 2: 5 focused hyperparameter configs → picked `more_reg` (depth=3, l2=0.5).
- Round 3: permutation importance + greedy pruning → lean 21-feature set.
- Validated with 5/7/10 fold walk-forward to confirm robustness.

## Production files changed
- `src/hsi/features.py` — FEATURE_COLS (24→21); added `_trend_slope()` helper;
  `build_features_multi` now computes ret_60d, rsi_7, rsi_28, ma120_dist,
  trend_slope_20, trend_slope_60.
- `src/hsi/model.py` — unified hyperparams (removed horizon split); updated
  pre-flight comments (val_n=468, not 38).
- `scripts/backtest.py` — matched unified hyperparams.
- `scripts/experiment.py` (new) — optimization harness (research tool, not cron).
- `data/models/*.joblib` — retrained on 2459 rows with new feature set.

## Remaining concern
The 3d model (AUC ~0.54) is still marginal — 3-day HSI direction is genuinely
hard to predict from daily bars (dominated by overnight news/microstructure).
Consider: for live DTE 4-6, predict_for_dte interpolates 3d↔7d; the 3d noise
may dilute signal. Future: consider dropping 3d model entirely and letting DTE<7
clamp to the 7d model (stronger).

## Horizon realignment [3,7,14,28] → [7,10,14,28]

The 3d model was marginal (AUC 0.543) and diluted live predictions: DTE 4-5 got
50-75% weight from the 3d model via interpolation. Tested alternative horizons:
- 5d: 0.569 (usable, better than 3d)
- **10d: 0.593** (matches 7d, perfectly centered for DTE 4-11 window)
- 21d: 0.640 (strong, but redundant with 28d)

**Decision: [7, 10, 14, 28]** — every DTE in [4,11] is now driven by models with
AUC ≥ 0.594. DTE 4-6 clamps to 7d (0.595) instead of interpolating with 3d (0.543).

DTE interpolation quality before vs after:
```
DTE 4: OLD=75% from 3d(0.543)  →  NEW=clamp to 7d(0.595)
DTE 5: OLD=50% from 3d(0.543)  →  NEW=clamp to 7d(0.595)
DTE 6: OLD=25% from 3d(0.543)  →  NEW=clamp to 7d(0.595)
DTE 7: OLD=7d(0.595)           →  NEW=7d(0.595)  [same]
DTE 8-11: OLD=7d↔14d           →  NEW=7d↔10d↔14d [finer granularity]
```

Files changed: `features.py` HORIZONS, `train_model.py` default, `backtest.py`
default, `feature_review.py` (imported HORIZONS), `hsi-retrain-cron.sh` (age gate
canary 3d→7d, horizons arg), `settings.yaml` (model_path 3d→7d, comments).
Removed: `data/models/hsi_model_3d.joblib`.

## Directional PnL backtest — honest assessment

Built `scripts/signal_backtest.py` (non-overlapping trades, expanding window,
annual retrain). Also ran calibrated confidence-bucket analysis.

**Finding: AUC 0.60 ≠ standalone alpha.** The model has real ranking skill but
thin economic value:
- Best standalone: 7d CAL at P>0.50 → +0.064%/trade, 52% wr, Sharpe ~0.11
- Sweet spot: P[0.50,0.55) → +0.52%/trade, 55% wr, Sharpe 0.77
- Anti-signal: P[0.60,0.65) → -1.0%/trade, 42% wr (model WRONG when confident)
- PUT signals: no consistent edge (positive index drift overwhelms)

**Root cause of P>0.60 failure:** mean reversion. The model sees strong uptrends
→ predicts up with high confidence → market reverts. HistGB overconfidence
survives Platt calibration at the extremes.

**Action taken: model_cap 0.80 → 0.58.** `_cap_model()` in decision.py now
soft-compresses P outside [0.42, 0.58] (10% passthrough). This prevents the
model's anti-predictive extremes from dominating the 7-factor blend. The model
is one of 7 factors (weight 0.22) — best used as trend confirmation, not as a
standalone alpha source. This aligns with equity index prediction literature.

Files changed: `decision.py` (_cap_model symmetric, model_cap default 0.58),
`settings.yaml` (model_cap 0.80 → 0.58), `run_signal.py` (fallback 0.58).
New: `scripts/signal_backtest.py` (directional PnL backtest tool).

## Model Shootout & Calibration Deep-Dive (2026-07-11)

Ran `scripts/model_shootout.py` — systematic comparison of 8 model types ×
3 calibration methods × 4 horizons, judged by non-overlapping directional PnL.
Key findings:

### Calibration destroys edge for HistGB
- **Raw HistGB + HOLD zone [0.42, 0.58]**: Sharpe 0.54 (7d), CALL P>0.58 → 62% wr
- **Platt-calibrated HistGB**: Sharpe drops to 0.22 (7d)
- **Isotonic calibration**: no improvement over Platt
- **Root cause**: calibration compresses extreme probabilities (0.99 → 0.77)
  which are where HistGB's actual edge lives. The compression reduces the
  model's most valuable signals.

### Other algorithms tested
- XGBoost binary: best Sharpe 0.60 (iso P>0.45, 7d)
- LightGBM binary: best Sharpe 0.74 (iso P>0.45, 7d)
- MLP + Platt: Sharpe 1.01 (7d) but 0.10 (14d) — inconsistent, likely noise
- LogisticRegression: Sharpe 1.15-1.36 but AUC 0.44 — just betting UP in bull market
- XGB/LGB regression (predict return magnitude): no edge (Sharpe < 0.3)

### Consistent pattern
- Horz > 7d: all standalone strategies lose money. Market drift dominates.
- 7d is the only horizon where model edge is detectable (AUC 0.55, Sharpe 0.20)
- Model is bearish-biased (mean P=0.47): better at DOWN than UP predictions
- "Big move" target (fwd_ret > 0.5σ): AUC 0.50, no edge — model can't predict magnitude

### Actions taken (2026-07-11)
1. **Removed Platt calibration from training** — `model.py` now sets `calibrator=None`
2. **Relaxed model_cap 0.58 → 0.65** — strong raw signals (P<0.42/P>0.58) have real edge
3. **Retrained all 4 models without calibration** (AUC: 7d .647, 10d .608, 14d .535, 28d .617)
4. **End-to-end pipeline verified**: model P=0.416 (raw), decision HOLD at 0.526

### New files
- `scripts/model_shootout.py` — multi-algorithm comparison harness
- `scripts/calibrated_backtest.py` — rigorous OOS calibration + HOLD zone evaluation

## Verification
- All 4 horizons [7,10,14,28] retrain as usable; walk-forward all ≥0.55.
- Walk-forward 5-fold: 7d .595, 10d .594, 14d .601, 28d .645.
- True OOS 1y holdout: 7d .660, 10d .660, 28d .671 (no overfitting).
- Per-fold: 28d ranges 0.609-0.680 — strong, stable.
- feature_review.py runs cleanly with new 21 features + new horizons.
- End-to-end signal pipeline test: produces CALL signal (P=0.563) with new models.
- Retrain cron age-gate verified (skips on fresh 7d model).
- model_cap verified: P=0.95 → 0.617, P=0.30 → 0.408 (extremes compressed).
