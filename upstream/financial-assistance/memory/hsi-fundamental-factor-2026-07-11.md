---
date_modified: 2026-07-11
tags: [hsi, fundamental, factor, backtest, dividend-yield, fed-model]
---

# Fundamental Valuation Factor — HSI Directional Prediction

## Summary
Rule-based factor using dividend yield (2800.HK ETF), Fed Model
(dividend yield vs US 10Y Treasury yield), and dividend yield z-score.
Produces P(HSI up) for the decision blend.

## Individual Feature AUC (7d forward)

| Feature | AUC | Direction |
|---------|-----|-----------|
| div_yield | 0.584 | Higher = bullish (value) |
| yield_gap_zscore | 0.573 | Higher = bullish (Fed Model) |
| dy_zscore | 0.549 | Higher = bullish |
| dy_20d_chg | 0.543 | Rising = bullish (falling price) |

## Walk-Forward PnL (Fed Model + DY z-score, 10y)

| Horizon | AUC | Sharpe | Win Rate | Avg/Trade |
|---------|-----|--------|----------|-----------|
| 3d | 0.570 | +0.95 | 54% | +0.288% |
| 7d | 0.588 | +0.34 | 54% | +0.239% |
| 14d | 0.580 | +0.33 | 52% | +0.407% |
| 28d | 0.584 | +0.71 | 60% | +2.182% |

Strong at 3d and 28d, weaker in middle (7-14d).

## Signals
1. **Dividend yield z-score** (>1σ above normal = cheap = bullish)
2. **Fed Model yield gap** (div yield > 10Y Treasury = underpriced equities)
3. **Dividend yield level** (>0.5% above 1y median = bullish)

## Data
- 2800.HK (Tracker Fund of Hong Kong) via yfinance
- 10y price + dividends, semi-annual dividend payments
- Cached/refreshed in run_signal.py

## Integration
- Weight: **0.12** in 9-factor blend
- Complementary to macro factor (valuation vs macro conditions)

Related: [[hsi-macro-factor-2026-07-11]], [[hsi-model-optimization-2026-07-10]]
