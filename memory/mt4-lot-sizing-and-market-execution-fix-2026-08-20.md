---
title: MT4 Lot Sizing 1% Risk & Market Execution Fix
date_modified: 2026-08-20
tags: [mt4, risk-management, lot-sizing, market-execution, soft-stops, deepcopy, adaptive-recovery, social-signals]
status: active
related: [INDEX.md, master-account-martingale-deepcopy-study-2026-08-17, social-v2-hsi-traces-fm-mt4-2026-08-14]
---

# MT4 Lot Sizing 1% Risk & Market Execution Fix

## Context & Problem
Analysis of MT4 trade execution logs revealed several key reasons why orders were remaining pending, failing to place, or getting rejected:
1. Broker `ERR_INVALID_STOPS` (Error 130) due to broker `MODE_STOPLEVEL` / freeze levels when attaching hard SL/TP to `OrderSend`.
2. Static or incorrect lot sizing failing broker constraints (`MODE_MINLOT`, `MODE_MAXLOT`, `MODE_LOTSTEP`) causing Error 131 (`ERR_INVALID_TRADE_VOLUME`).
3. Spread spikes during rollover/news triggering order placements into adverse slippage.

## Implemented Solutions

### 1. Server/API-Driven Order Metadata Architecture
- Moved execution decision logic from the MT4 client to the API layer (`app/api/mt4/decisions/route.ts` & `lib/mt4.ts` & `scripts/social-signals.py`).
- The API calculates and packages all order metadata:
  - `action`: `OPEN`, `CLOSE`, `HOLD`
  - `lots`: dynamically sized to exact 1% account equity risk based on SL distance and broker tick specs.
  - `max_spread_pips`: instrument-aware spread ceilings (e.g. 3.0 FX, 6.0 XAU, 60.0 BTC) to reject wide spread spikes.
  - `slippage`: maximum acceptable slippage points (e.g. 10-50 pts).
  - `entry_price`, `stop_loss`, `take_profit`: reference prices and soft stop levels.
- The MT4 EA operates as a thin polling client that passes account state (`equity`, `balance`, `open_orders`) and strictly executes server decision objects.

### 2. Dynamic 1.0% Equity Risk Lot Sizing
Implemented exact formula based on SL distance and broker tick value:
```text
riskUSD = AccountEquity * (RiskPercent / 100.0)
lossPerLot = (SL_distance / tick_size) * tick_value
rawLots = riskUSD / lossPerLot
lots = MathRound(rawLots / lot_step) * lot_step
clampedLots = MathMax(min_lot, MathMin(max_lot, lots))
```
- Handled broker lot precision dynamically derived from `lot_step`.
- Clamped strictly between `MODE_MINLOT`, `MODE_MAXLOT`, and configured `HardMaxLots`.

### 3. Direct Market Execution (No Broker Hard Stops)
- Avoided placing hard broker SL/TP or pending limit orders that trigger `ERR_INVALID_STOPS` (Error 130).
- `OrderSend` executes at current market price (`Ask`/`Bid`) with `sl = 0` and `tp = 0`.
- Soft TP and Soft SL polling loop in `ManageCopies` / `ManageSide` continuously checks live Bid/Ask and executes `OrderClose` directly at market price when target price is reached or when an API `CLOSE` directive is received.

### 4. Pre-Trade Spread Filter
- Added `MaxSpreadPips` check before dispatching market orders, prioritizing API-specified `max_spread_pips`.
- Skips order placement if `current_spread_pips > max_spread_pips`, protecting against widened spreads and excessive slippage during rollovers or high volatility.

## Modified Files
- `app/api/mt4/decisions/route.ts`: New server endpoint evaluating active signals, calculating 1% risk lots, and emitting executable order decisions to polling EAs.
- `lib/mt4.ts`: Added `calculateOrderDecision` engine and `OrderDecision` interface.
- `DeepCopy_REST.mq4`: Updated to parse API order metadata (`lots`, `max_spread_pips`, `slippage`, `action`), execute with `sl=0, tp=0`, and poll soft exits.
- `DeepCopy_Receiver.mq4`: Implemented 1.0% risk sizing, `MaxSpreadPips` filter, direct market execution without broker stops, and soft SL/TP exit polling.
- `AdaptiveRecovery_EA.mq4`: Added dynamic 1.0% equity risk starter lot calculation (`GetStarterLot`), `MaxSpreadPips` spread check, and step normalization.
- `GridRecovery_EA.mq4`: Added `MaxSpreadPips` spread check, `MODE_LOTSTEP` lot normalization.
- `scripts/social-signals.py`: Added `calculate_risk_lots()` querying `/api/v1/symbol-spec` and populating full order metadata (`lots`, `max_spread_pips`, `slippage`).
