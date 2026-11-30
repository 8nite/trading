---
title: Regime Correlation Study (April 2026)
date: 2026-04-09
tags:
  - research
  - correlation
  - regime
---

# Regime Correlation Study

This study maps the performance of the S&R Breakout strategy across different instruments and market regimes.

## 1. The "Crisis Alpha" Regime (April 2025)
All instruments showed their highest conviction signals and highest Profit Factors during this period (specifically the "Tariff Shock" weeks).

| Instrument | Candidate | Status | Performance |
|---|---|---|---|
| [[BTCUSD]] | [[btc-2026-04-08-n]] | PASS | PF=1.47 (1 month) |
| [[USA500]] | `v2026-03-26-initial` | PASS | PF=19.07 (2 weeks) |
| [[XAUUSD]] | [[xau-2026-04-09-c]] | PASS | PF=1.90 (6 weeks) |

**Conclusion**: The strategy is currently a "Shock Capture" system. It excels in high-volatility environments with clear directional breakouts.

## 2. The "Quiet/Mean-Reverting" Regime (H2 2025)
Most instruments showed significant degradation or zero activity.

| Instrument | Regime | Result | Observation |
|---|---|---|---|
| [[BTCUSD]] | Quiet/Bear | FAIL | PF < 1.0 without trend bias |
| [[USA500]] | Range | ZERO | Zero trades in October 2025 |
| [[XAUUSD]] | Choppy | FAIL | PF=0.23; high noise-to-signal ratio |

**Correlation**: Lack of macro-volatility leads to "Fakeouts" where price closes outside a zone but immediately returns (or stays in a narrow band).

## 3. Directional Bias Correlations
- **BTCUSD**: Mirror image performance. Longs work in bull months, Shorts work in bear months.
- **XAUUSD**: Highly regime-sensitive. Q2 was Bull-Long biased; H2 was Bear-Short biased.
- **USA500**: Strong Long-only bias (production default).

## 4. Graph Visualization Hints
When viewing the Obsidian Graph:
- **Cluster 1 (The April 2025 Node)**: Connects nearly all successful candidates. This is our "Golden Regime".
- **Bridge Node ([[btc-2026-04-07-g]])**: The "Entry Gap" family of filters. Proven robust for BTC and likely transferable to other high-vol crypto.
- **Bridge Node ([[xau-2026-04-09-c]])**: The "Min Consolidation" branch. Essential for filtering noise in Gold.

## 5. Next Strategic Steps
- **Regime Detection**: Implement a "Volatility Filter" (e.g., ATR or ADX) to turn off the strategy during quiet regimes to avoid the "Fakeout" losses observed in XAUUSD.
- **Bidirectional Tuning**: Since XAUUSD and BTCUSD both show "Mirror Image" profitability, we need a robust macro-trend filter (beyond the failed 1500-bar bias) to toggle between Long-only and Short-only modes.
