---
date_modified: 2026-08-17
tags: [trading, mt4, martingale, grid, deepcopy, signal-trading, risk-management]
related: [statement-analysis-2026-07-21, mt4-backtest-guide-2026-08-01]
---

# Master Account Martingale & DeepCopy Feasibility Study

Study of Account 11632704 (ThinkMarkets AU, 12,002 trades, 15 months) analyzing grid-martingale mechanics, `DeepCopy_REST.mq4` optimization, and porting into MT4 Signal Trading.

## 1. Master Account Strategy Architecture
- **Structure**: 28 FX pairs, dual-directional independent cycles (buy and sell grids run simultaneously).
- **Ladder**: 0.01 → 0.02 → 0.03 → 0.05 → 0.07 → **1.20 (17.1× jump)** → 1.90 → 3.00 → 8.00 → 12.50.
- **Cycle Resolution**: 9,042 cycles, 99.5% win rate (8,996 won, 46 lost). Closes all rungs simultaneously when basket reaches ~$100–113/lot net profit.
- **Profit Concentration**:
  - Starter 0.01 lot: 10,547 trades (88% count) = **-$1,076.69** (pure drag/cost).
  - Mid rungs (0.02–0.07): 1,358 trades = **+$5,275.37**.
  - Deep rungs (≥1.20): 97 trades (0.8% count) = **+$21,611.58** (84% of net profit, PF 3.09).
- **Risk & Exposure**:
  - Closed-balance DD: 0.41% ($4.7k).
  - True floating mark-to-market DD: **-$13,472 (-1.17% on $1.15M)** with **35.45 lots peak exposure** (Jan-2026 AUD cascade: 10 concurrent deep rungs).
  - Expiry time stops on the full master basket destroy the edge (7d expiry turns +$25.8k into -$1.2k).

## 2. Maximizing Profit & Limiting Risk in `DeepCopy_REST.mq4`
`DeepCopy_REST.mq4` consumes `https://mt4.nexvision.cc/api/signals?filterAccountId=11632704`.

### Profile A: Deep-Rung Sniper (Highest Return/DD: 7.5–9.1)
- `MinMasterLots = 1.19`, `MaxMasterLots = 0` (or `3.0` to cut extreme 8.0/12.5 tail).
- `OwnTPpips = 30–50`, `OwnSLpips = 100–150`, `MaxHoldHours = 24–72`, `MirrorMasterClose = true`.
- `OnePerSymbol = true` (mandatory: cuts DD from -$7.5k to -$3.0k).
- `SizingMode = 2` (1% equity risk on SL) or `SizingMode = 1` (Pro-Rata).
- Captures 84% profit with 0.8% trade count without carrying starter drag.

### Profile B: Mid-Rung Wave (Steady Cashflow, Zero Blowout Risk)
- `MinMasterLots = 0.03`, `MaxMasterLots = 0.07`.
- `OwnTPpips = 25`, `OwnSLpips = 100`, `MaxHoldHours = 240`, `SizingMode = 1` (scales 0.03→0.01 lot per $1k equity).
- 20–40 trades/month, ~75–83% win rate, completely avoids the 1.20–12.50 lot tail risk.

## 4. Porting the Core Recovery Concept to Gold (XAUUSD) & BTCUSD
Built [`AdaptiveRecovery_EA.mq4`](file:///home/herbert/trading-dashboard/AdaptiveRecovery_EA.mq4) specifically tailored for high-volatility, trending instruments (`XAUUSD`, `BTCUSD`, `WTI`):
- **Why FX Grids Fail on Gold/BTC**: Gold ($30–$80 swings) and BTC ($3k–$10k trends) have fat-tailed momentum. A fixed-pip grid causes rapid capital exhaustion.
- **5 Core Adaptations**:
  1. **H4 EMA200 + ADX Trend Gate**: Blocks counter-trend grids during strong trends (ADX > 32).
  2. **Geometric Expanding Step**: Rung spacing widens dynamically ($1.5\times\text{ATR} \times 1.25^{N-1}$).
  3. **Strict Bounded Depth**: Max 4–5 rungs ($0.01 \rightarrow 0.02 \rightarrow 0.04 \rightarrow 0.08$), hard max lots $0.50$.
  4. **Hard Equity Stop**: $-2.5\%$ max loss per cycle circuit breaker.
  5. **Dual Mode**: Can run autonomously on charts OR act as a smart recovery overlay for incoming signals from `signal-api.nexvision.cc`.

