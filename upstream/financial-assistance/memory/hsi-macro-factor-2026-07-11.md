---
date_modified: 2026-07-11
tags: [hsi, macro, factor, backtest, yields, vix]
---

# Macro/Bonds Factor — HSI Directional Prediction

## Summary
Rule-based macro factor using US Treasury yields, VIX, S&P 500, DXY. Produces
P(HSI up) for the decision blend. **Strongest standalone factor** — positive
Sharpe at ALL horizons (0.40-0.75), both CALL and PUT signals work.

## Individual Feature AUC (7d forward HSI return)

| Feature | AUC | Direction |
|---------|-----|-----------|
| yield_curve (10Y-13W) | **0.730** | Higher = bullish |
| yield_curve_5d_chg | 0.685 | Rapid steepening = bearish |
| tnx_5d_chg | 0.662 | Rising yields = bearish |
| spx_ret_20d | 0.661 | S&P rally = bearish (reversion) |
| dxy_5d_chg | 0.602 | Strong dollar = bearish |
| vix_zscore | 0.590 | High VIX = bullish (contrarian) |
| spx_above_ma50 | 0.590 | S&P above MA50 = bearish (reversion) |
| spx_ret_1d | 0.566 | Overnight lead = bullish |

## Walk-Forward PnL Results (10y, expanding window)

| Horizon | AUC | Sharpe | Win Rate | CALL wr | PUT wr | Avg/Trade |
|---------|-----|--------|----------|---------|--------|-----------|
| 3d | 0.544 | +0.54 | 52% | 54% | 49% | +0.146% |
| 7d | 0.557 | +0.64 | 55% | 55% | 55% | +0.389% |
| 10d | 0.563 | +0.40 | 56% | 54% | 58% | +0.350% |
| **14d** | **0.564** | **+0.75** | **61%** | **60%** | **63%** | **+0.941%** |
| 28d | 0.549 | +0.63 | 59% | 58% | 59% | +1.511% |

## Calibration (3d confidence buckets)
- P<0.40: 46% up (bearish correct)
- P[0.45,0.50): 47% up
- P[0.50,0.55): 52% up
- P[0.55,0.60): 54% up
- P>0.60: **62% up** (bullish correct, +0.595% avg)

Perfect monotonicity. No anti-predictive zones.

## Key Design Decisions
- **Rule-based, not ML**: individual feature AUCs are strong (0.73 for yield curve)
  but adding them to the ML model HURTS (dilutes signal). Rule-based approach
  preserves the edge.
- **7 signals**: yield_curve level, yield_curve change, tnx change, VIX zscore,
  S&P 1d return, S&P 20d reversion, DXY momentum.
- **Data**: yfinance (^TNX, ^IRX, ^VIX, DX-Y.NYB, ^GSPC, ^HSCE), 10y history,
  cached at `data/raw/macro_history.parquet`, refreshed daily.

## Files
- `src/hsi/macro.py` — production factor (build_macro_features + analyze)
- `scripts/macro_backtest.py` — backtest harness
- `data/raw/macro_history.parquet` — 10y macro data cache

## Integration
- Weight: **0.20** in 8-factor blend (highest of any single factor)
- Signals: yield curve (steep=bullish), VIX (high=contrarian bullish),
  S&P 1d (momentum), S&P 20d (reversion), DXY (strong=bearish), tnx_5d_chg
- Veto check: macro included in the 3-veto rule

Related: [[hsi-model-optimization-2026-07-10]], [[hsi-backtest-pipeline-fixes-2026-07-10]]
