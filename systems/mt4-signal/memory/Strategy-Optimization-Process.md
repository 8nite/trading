---
title: Strategy Optimization Process
date_modified: 2026-04-09
tags:
  - strategy
  - pine-script
  - backtesting
aliases:
  - Optimization SOP
---

# Strategy Optimization Process

Validating a Pine Script strategy requires strict mathematical rules and preventing curve-fitting / overfitting bias.

> [!danger] TradingView Ban
> Never use TradingView to test or debug. Use the local Pine Script runner (`/home/herbert/tradingchart`).

## 6-Stage Backtesting Ladder

Use the following ladder, never skipping stages. Only promote when PF >= 1.0.

1. **Stage 1 (Smoke Test)**: 2-week window. Validate execution logic.
2. **Stage 2 (Repair Loop)**: Max 3 iterations to fix logic. If PF < 0.5, revert to core logic research.
3. **Stage 3 (Validation)**: 6-week window. Check different regimes.
4. **Stage 4 (In-Sample Quarter)**: 1 full quarter. Target: PF >= 1.0 and N >= 30.
5. **Stage 5 (Out-of-Sample)**: Test explicitly on the *following* quarter.
6. **Stage 6 (Generality)**: Test on alternate instruments.

## Fail-Fast Debugging Strategy

- **N = 0**: Filters overly restrictive. Check session or min TP constraints.
- **Uniform negative PnL**: Usually a commission / interpreter scaling error.
- **Suspicious Signals**: Visualize the zones using a CSV chart overlay before trusting numbers.

> [!tip] New Instrument Flow
> Before sweeping parameters, run a zone visualizer (`run-<instrument>-zones.mjs`) on a sample volatile and calm day to calibrate logic boundaries.

## Reporting Protocol

Always output reports with the following format during backtesting:
| Phase/Filter | Window (Dates) | Trades (N) | WR (L/S) | PF | Net Profit | Max DD | Avg Trade |
|---|---|---|---|---|---|---|---|

> [!important] Result Memorization
> When backtesting is done, you MUST memorize the results in the Obsidian vault at `memory/backtest/<INSTRUMENT>/<run_or_candidate_id>.md`.

See the overall [[Algo-Trading-Architecture]] for how signals map to EAs.
