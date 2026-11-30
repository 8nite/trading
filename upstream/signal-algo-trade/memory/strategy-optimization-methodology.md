---
title: Strategy Optimization Methodology
date_created: 2026-05-28
date_modified: 2026-05-28
tags:
  - methodology
  - strategy
  - optimization
  - reference
---

# Strategy Optimization Methodology

This document defines the repeatable process for optimizing Pine strategies to hit a target
monthly return goal. **Do not rediscover this methodology each session — read this file first.**

## Core Principle

The strategy's **edge per contract** and **trade frequency** are independent of position size.
Pick the parameter config that maximizes net profit per contract per year, then scale the lot
size (consistent per trade, no martingale) to hit the target monthly return.

## Step-by-Step Process

### Step 1: Find Best Per-Contract Config

1. Take the active production `.pine` file from `signal-api/strategy/<SYMBOL>_*.pine`
2. Run a **grid sweep** on 1-year M1 data using the local Pine interpreter at
   `/home/herbert/tradingchart/server/pine/interpreter.js`
3. Use the bulk runner at `/tmp/run-baseline.mjs` or `/tmp/run-bulk.mjs`
4. Test parameter variations one at a time:
   - `Min Breakout Distance (%)` — 0.05 to 0.30 (higher = cleaner signals, fewer trades)
   - `Min TP Distance (%)` — 0.10 to 2.0 (higher = bigger wins, fewer fills)
   - `Min Risk:Reward Multiplier` — 1.0 to 2.5
   - `Confirmation Bars` — 1 to 3
   - `Trade Longs` / `Trade Shorts` — test independently
   - `Enable False Breakout Exit` — true/false
   - `Lookback Bars (N)` — 100, 200, 500
   - `Zone Active Threshold (%)` — 20, 40, 60
   - EMA Trend Filter — rarely helps; test only after other params are optimized
5. Pick the config with **highest net profit**, not highest PF (PF helps filter noise but
   net profit is the target)

### Step 2: Calculate Required Position Size

```
months_in_data = (end_date - start_date) / 30.44
target_monthly_pct = 3.0  (or whatever user specifies)
target_total_pct = target_monthly_pct × months_in_data

contracts_needed = (target_total_pct / 100 × initial_capital) / net_profit_per_contract_per_year
```

Or simpler:
```
monthly_net_needed = capital × target_monthly_pct / 100
yearly_net_needed = monthly_net_needed × 12
contracts = yearly_net_needed / net_per_contract_per_year
```

Round UP to nearest integer.

### Step 3: Modify Pine Script and Verify

1. Edit `initial_capital` to represent real account size (e.g., 10000)
2. Edit `default_qty_value` to the calculated contracts
3. Run 1-year backtest with the winning config + scaled qty
4. Verify `netProfitPercent` / months ≥ target_monthly_pct
5. If not, increase `default_qty_value`

### Step 4: Document Results

For each instrument, record:
- Script path and version
- Parameter overrides
- `initial_capital`, `default_qty_value`
- Performance: PF, Net, N, WR, MaxDD, monthly %

## Key Learnings (Do Not Rediscover)

### M1 S&R Breakout Characteristics

- **XAUUSD has genuine edge** — PF=2.1-2.3 on 1-year, longs-only
- **BTCUSD has NO edge** — ALL configs lose on 1-year data; commission (0.1%) + 1pt slippage kills thin edges
- **SPX500 shorts-only with session filter** is marginal (PF=1.5, N=4)
- **USDINDEX has NO edge** — consistently negative
- **WTI has insufficient data** (< 2 months)
- **Adding short side universally destroys value** across all instruments
- **Lowering MinBreak increases N but kills PF** — no middle ground found
- **Mean reversion into M1 zones is a complete failure** (0% WR on XAUUSD)
- **EMA trend filters make results WORSE** — do not add trend filters

### What Works

1. Longs-only, ConfirmBars=3, MinBreak=0.12%, ActivePct=40% — solid base
2. Adding False Breakout Exit (3 bars) — slight improvement
3. Higher MinTP (0.30-0.40%) — fewer but higher-quality trades
4. Lookback=200 bars — sweet spot for zone resolution

### What Does NOT Work

1. Short selling (on any instrument tested)
2. Mean reversion into zones
3. Trend filters (EMA-based)
4. Lowering quality filters to increase trade count
5. Session filters for 24/7 instruments (XAUUSD, BTCUSD)

## Running Backtests (Code Reference)

### Quick single backtest:
```bash
cd /home/herbert/tradingchart
node /tmp/run-baseline.mjs XAUUSD 2025-03-03 2026-03-20 --inputs "Enable Debug Logs=false;Trade Shorts=false"
```

### Bulk grid sweep:
```bash
cd /home/herbert/tradingchart
node /tmp/run-bulk.mjs XAUUSD 2025-03-03 2026-03-20 --preset loose
```

### Scaled position size test:
Modify the Pine script's `initial_capital` and `default_qty_value`, then run with
targeted overrides.

## Instrument Status

| Instrument | Has Edge? | Best Config | 1yr Net/Contract | Contracts for 3% | Status |
|---|---|---|---|---|---|
| XAUUSD | ✓ | M1, fb-exit, longs-only | +$59.47 | 80 on $10k | **DONE** — 3.81%/mo |
| SPX500 | ✓ | M1, LB=100, both directions | +$33.25 | 136 on $10k | **DONE** — 3.62%/mo |
| BTCUSD | ✓ | **H1**, LB=100, both, $10 comm | +$23,856 | 1 on $10k | **DONE** — 17.4%/mo |
| USDINDEX | ✗ | All configs breakeven or lose | ~$0 | — | Blocked |
| WTI | ✓ | M1, LB=500, AP=30%, RR=2.5, FB exit, shorts-only | +$2.12 | 2095 on $10k | **DONE** — 3.00%/mo |

### CRITICAL: M1 vs H1 Timeframe

For trending/high-volatility instruments (BTC, crypto), **M1 is too noisy**. Use H1:
- 60× fewer bars → faster backtests, fewer false signals
- Hourly bars form meaningful consolidation zones
- Commission dilution: fewer trades × same commission rate = lower cost impact
- Same Pine script works unchanged — just feed H1 CSV data

If an instrument doesn't work on M1, **always try H1 before concluding no edge**.

### CRITICAL: Check ALL Data Files

Don't assume the file named after the instrument symbol has the full dataset.
- WTI: `US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv` has 14+ months
- WTI: `WTI_GMT+0_NO-DST_M1.csv` only has 2 months (live publisher file)
- Always `ls *Crude* *WTI* *Brent*` to find all data files for an instrument

### What Works (Summary)

1. Longs-only for metals (XAUUSD) in uptrend
2. Both directions for indices (SPX500) with short lookback
3. **H1 timeframe** for trending/high-volatility (BTCUSD)
4. **Low ActivePct (30%)** for low-priced instruments (USDINDEX, WTI)
5. **High RR (2.5) + FB exit** for low-WR strategies (WTI) — big wins compensate
6. **Percent commission + 0 slippage** for instruments <$500 (USDINDEX, WTI)
