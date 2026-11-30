---
date_modified: 2026-07-13
tags: [hsi, backtest, full-mimic, diagnostics, confidence-calibration]
related: [[hsi-backtest-pipeline-fixes-2026-07-10]], [[hsi-model-optimization-2026-07-10]], [[hsi-testing-phase-relaxation-2026-07-10]]
---

# HSI Full-Mimic Backtest — 2026-07-13

Built `scripts/full_backtest.py` — the first backtest that replays the full
9-factor decision engine (model, TA, macro, fundamental, intermarket, econ)
over historical data with expanding-window retraining, DTE selection, expiry
safety, time-window gates, and underlying-level exit simulation.

## 1-year results (2025-07-02 → 2026-07-10, 252 days)

| Metric | Conviction gate OFF |
|---|---|
| Directional signals | 63 (25% of days) |
| Trades entered | 57 |
| **Directional hit rate** | **52.6%** |
| Avg directional return | +0.355%/trade |
| Sharpe | 2.49 |
| CALL hit rate | 47.8% (23 trades) |
| PUT hit rate | 55.9% (34 trades) |

The 52.6% hit rate is marginally above random — the 9-factor blend has a
slight edge, consistent with prior findings (model_shootout found 7d Sharpe
0.54 standalone; combining 6 factors adds modest diversification).

## Per-factor statistics (on 63 directional signals)

| Factor | Median | Align with direction |
|---|---|---|
| TA (normalized) | 0.404 | **100%** |
| Model | 0.420 | 94% |
| Macro | 0.530 | 60% |
| Fundamental | 0.420 | 56% |
| Intermarket | 0.500 | 60% |
| Econ events | 0.500 | 11% |

**TA dominates directional decisions.** When final_prob crosses 0.55, TA is
ALWAYS on the same side. Model is 94% aligned but varies less (0.33-0.80).
Econ events contribute almost nothing (always 0.42-0.50, neutral range).

## Confidence decile sweep

| Percentile | Confidence | Trades | Hit rate |
|---|---|---|---|
| 0-10% | 0.075-0.078 | 6 | **83.3%** |
| 10-25% | 0.078-0.085 | 8 | 50.0% |
| 25-50% | 0.085-0.105 | 14 | **64.3%** |
| 50-75% | 0.105-0.122 | 14 | **28.6%** (anti-signal) |
| 75-90% | 0.122-0.139 | 9 | 44.4% |
| 90-100% | 0.139-0.226 | 6 | **66.7%** |

Pattern is NON-MONOTONIC: highest-confidence (+66.7%) and 25-50%-ile (+64.3%)
outperform random, but 50-75%-ile (28.6%) is anti-signal. The confidence
formula `base_conf * (0.5 + 0.5 * agreement)` is too conservative (max value
seen is 0.226). The anti-signal bucket at 50-75%-ile may indicate that
intermediate-agreement trades are actually when TA and model disagree subtly.

## Journal validation (June 2026 window)

Attempted comparison of backtest vs 8 realized trades. Found 5/5 mismatches
but the validation script had **look-ahead bias** (used models retrained on
future data). The actual `full_backtest.py` uses expanding-window retraining
correctly. Full validation needs expanding-window retraining on journal
dates — deferred to a dedicated run.

Journal skip data: 50 directional skips, dominated by NO_LIQUID_OPTION (42),
CONVICTION_LOW (6), TIME_WINDOW (2).

## Script features

- `--period 1y|5y|all|journal` window selection
- `--leverage 50.0` option→underlying P&L conversion (CLI tunable)
- `--conviction-gate` flag (OFF by default for backtest — enter ALL signals)
- `--verbose` for per-day signal/exit output
- Per-factor distribution statistics (min/p25/med/p75/max/align)
- Confidence decile sweep (percentile-based, not fixed buckets)
- Exit simulation: DTE-bucketed stop/take/trail/DTE-urgency/time

## Disabled factors (no historical data)

Volatility (IV), flow (P/C ratio), news (sentiment) → `None` → weight
redistribution matches live degraded mode. Intermarket is partially
reconstructed from macro_history (DXY, HSCEI; no HSIF premium).

## Next steps

1. Run 5y and 10y windows for regime-diverse evaluation
2. Investigate TA dominance — try dropping TA to see if model alone has edge
3. Run expanding-window journal validation with correct no-look-ahead model
4. Consider confidence formula revision (current formula can't produce >0.23)
5. Investigate the 50-75%-ile anti-signal bucket (TA/model disagreement trades?)

## Files changed

- `scripts/full_backtest.py` (new): 250 lines, full-mimic backtest
- `scripts/backtest.py`: uses MODEL_PARAMS from model.py
- `scripts/signal_backtest.py`: fixed broken portfolio method + uses MODEL_PARAMS
- `src/hsi/model.py`: extracted MODEL_PARAMS constant; fixed stale 3d horizon docstrings; fixed deprecated horizon=3 default
- `src/hsi/decision.py`: docstring 7→9 signals, updated weight table
- `src/hsi/features.py`: stale 3d horizon references removed
- `scripts/run_signal.py`: comment fixed (7→9 signals)
- `scripts/backtest_config.py`: limitation note pointing to full_backtest.py
