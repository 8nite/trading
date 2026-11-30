---
date_modified: 2026-06-15
tags: [lessons, ml, model-quality, sample-size, validation]
projects: [financial-assistance]
related:
  - [[hsi-options-fixes-2026-06-15]]
---

# Lesson: AUC is noise below n≈100 validation samples

## The bug

A multi-horizon ML model had 14d horizon producing AUC=0.125 on every
retrain — worse than random (0.5). The same model with more data
succeeded at the 7d horizon (AUC=0.79) using the same code, same features.

## The cause

With 246 daily rows and `val_frac=0.2`, every horizon's validation set is
n=38. At that size, a single flipped label swings AUC from 0.9 to 0.1.
The model wasn't broken — the **val set was too small to tell**.

Naive baselines on the same val set:
- `ret_5d > 0` → AUC 0.667
- `rsi_14 > 50` → AUC 0.733

So there IS signal in the data. The model's 0.125 AUC is the model
learning the wrong direction on this val slice by chance.

## The lesson

**Don't trust a single train/val split when val_n < 100.** Use:
- k-fold cross-validation (k=5 or 10) for stable AUC estimates
- purged walk-forward CV for time-series (no future-leakage)
- confidence intervals on the AUC, not point estimates

For very small datasets, **don't train at all** — the model is
structurally underpowered. Mark it unusable, don't waste compute retraining
it on every cron cycle.

## Practical rule

| val_n | Action |
|---|---|
| < 30 | Don't train. Mark unusable. |
| 30-100 | Train, but require k-fold CV. Single-split AUC is unreliable. |
| 100-500 | Single split OK, but report CI. |
| > 500 | Single split fine for most use cases. |

## What we did in HSI

Three changes in `hsi/src/hsi/model.py`:

1. **Pre-flight check** in `fit()`: refuse to train if `val_n < 30` or
   `< 5` samples per class. Skip the entire `HistGradientBoosting` fit.

2. **Save logic** in `fit_or_load()`: only `m.save()` if `m.model is not
   None`. Clean up stale unusable files.

3. **Skip retrain on known-unusable horizons**: read the aggregate
   `hsi_model.metrics.json` at startup. If a horizon is in there as
   `usable: false`, skip the fit entirely.

The 14d and 28d horizons are now permanently flagged `model_skip_known_unusable`
and the system uses 3d/7d with DTE-aligned interpolation. This is the
correct behavior with 246 rows of HSI data; re-evaluate in 6 months when
we have 500+.

## Where else this might apply

- Any time-series ML with < 2 years of daily data
- Any model with multi-horizon targets (the longer horizons get smaller
  effective sample sizes)
- Options pricing models with limited strike data
- A/B test analysis with < 1000 samples per variant (use Bayesian methods)

## See also

- [[hsi-options-fixes-2026-06-15]] — the original incident and fix details
- `hsi/src/hsi/model.py:fit()` — the pre-flight check
- `hsi/src/hsi/model.py:fit_or_load()` — the save/skip logic
