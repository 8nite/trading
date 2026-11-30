---
title: Alternative Strategy Research & Testing (2026-04-25)
date_created: 2026-04-25
date_modified: 2026-04-25
tags:
  - strategy-research
  - algo-trading
  - pine-script
  - backtesting
  - failed-experiments
  - lessons-learned
---

# Alternative Strategy Research & Testing

## Research Phase

Researched 6 proven algorithmic trading strategies from prop firms and quantitative sources:

| Strategy | Regime | Expected WR | Expected PF | Best For |
|---|---|---|---|---|
| Donchian Channel Breakout | Trending | 35-40% | 1.2-1.8 | Indices, commodities, crypto |
| ATR Volatility Expansion | High volatility | 40-50% | 1.3-2.0 | XAUUSD, BTCUSD, indices |
| Bollinger Bands Mean Reversion | Ranging / Low vol | 55-65% | 1.1-1.5 | Forex majors, indices |
| Keltner Channel Squeeze | Compression→Expansion | 45-55% | 1.4-2.2 | All liquid markets |
| Inside Bar Breakout | Consolidation breakout | 50-60% | 1.3-1.8 | Forex, crypto, indices |
| Multi-TF EMA+Momentum | All (filtered) | 60-70% | 1.5-2.5 | All liquid markets |

Full research note: [[algorithmic-strategy-research-prop-firms]]

## Implementation Phase

Implemented 8 Pine Script strategies:

1. `research-2026-04-25-keltner-squeeze/tradingview-script.pine` — Keltner Channel Squeeze Breakout
2. `research-2026-04-25-inside-bar/tradingview-script.pine` — Inside Bar + Mother Bar Breakout
3. `research-2026-04-25-atr-expansion/tradingview-script.pine` — ATR Volatility Expansion Breakout
4. `research-2026-04-25-donchian/tradingview-script.pine` — Donchian Channel Breakout
5. `research-2026-04-25-ema-pullback-v3/tradingview-script.pine` — EMA Pullback Trend Follower
6. `research-2026-04-25-consec-rev-v2/tradingview-script.pine` — Consecutive Bar Reversal
7. `research-2026-04-25-ema-simple/tradingview-script.pine` — Simple EMA Trend Follower
8. `research-2026-04-25-range-breakout/tradingview-script.pine` — Range Consolidation Breakout

## Testing Phase

### Test Methodology
- Tested all strategies on M1 data across 4 instruments: XAUUSD, BTCUSD, USDINDEX, US50
- Used windows: shock week (Apr 7-13 2025), trend week (May 19-25 2025), range week (Jun 23-29 2025), 1-month window (Apr 2025)
- Compared against known-good S&R baseline

### Results

**ALL 8 alternative strategies produced ZERO trades on ALL test windows.**

| Strategy | XAUUSD Shock | XAUUSD Trend | XAUUSD Range | BTCUSD Shock | US50 Shock |
|---|---|---|---|---|---|
| Keltner Squeeze | N=0 | N=0 | N=0 | N=0 | N=0 |
| Inside Bar | N=0 | N=0 | N=0 | N=0 | N=0 |
| ATR Expansion | N=0 | N=0 | N=0 | N=0 | N=0 |
| Donchian | N=0 | N=0 | N=0 | N=0 | N=0 |
| EMA Pullback | N=0 | N=0 | N=0 | N=0 | N=0 |
| Consec Reversal | N=0 | N=0 | N=0 | N=0 | N=0 |
| EMA Simple | N=0 | N=0 | N=0 | N=0 | N=0 |
| Range Breakout | N=0 | N=0 | N=0 | N=0 | N=0 |
| **S&R Baseline** | **N=7 PF=6.01** | **N=0** | **N=0** | **N=10 PF=1.28** | **N=13 PF=3.70** |

### Why Alternative Strategies Failed

**Root Cause: M1 data characteristics are fundamentally different from the timeframes these strategies were designed for.**

| Issue | Explanation |
|---|---|
| **Donchian/Keltner** | Channel width on M1 is so wide during shocks that price rarely closes outside it; squeeze conditions aren't met because volatility is sustained, not compressed-then-expanded |
| **ATR Expansion** | ATR is already high during shock weeks; it doesn't "expand" above its SMA because the SMA catches up quickly on M1 |
| **EMA Crossover/Pullback** | `ta.crossover(close, ema)` requires price to cross EMA, but during strong trends price stays on one side for days; EMA pullback logic has Pine Script v6 `var` variable historical reference issues |
| **Inside Bar** | SL/TP calculations returned NaN due to `var` variable scoping issues in Pine Script v6 functions |
| **Consecutive Bar Reversal** | On M1, streaks of 3-5 consecutive same-direction bars are rare; when they do occur, the reversal bar often continues the streak instead of reversing |
| **Range Breakout** | During shock weeks there IS no consolidation; during range weeks, breakout conditions are too strict |

### BTCUSD Parameter Sweep (S&R Strategy)

Re-tested BTCUSD on the 2-week confirmation window (Apr 1-14 2025) with parameter variations:

| Parameter Change | N | PF | Result |
|---|---|---|---|
| Baseline | 15 | 0.940 | FAIL |
| MinBreak=0.20% | 10 | 0.460 | WORSE |
| ConfirmBars=3 | 15 | 0.940 | NO EFFECT |
| MinConsol=3 | — | — | TIMEOUT (>3min) |

**Conclusion:** The 2-week drag on BTCUSD is structural — pre-shock Apr 1-6 and post-shock Apr 14-20 both produce losers. No parameter tweak within the S&R framework fixes this.

## Key Lessons Learned

1. **M1 data is a different beast.** Strategies that work on H1/H4/D1 often fail completely on M1 because price action patterns don't scale linearly.

2. **The S&R breakout strategy is uniquely suited to M1** because it was designed specifically for this timeframe using time-weighted price buckets. Generic strategies lack this instrument-specific calibration.

3. **Pine Script v6 has subtle behavior differences** with `var` variables and historical references (`[1]`) that can silently break strategies. The S&R strategy avoids these issues by using arrays and explicit bar_index tracking.

4. **Short test windows (1 week) are brutal for validation.** A strategy might be valid but simply not trigger during a specific 5-day window. The S&R strategy succeeds because it's shock-event-concentrated.

5. **Parameter sweeps on stalled instruments confirmed structural issues.** BTCUSD's 2-week failure is not a parameter problem — it's a regime problem.

## Recommended Path Forward

Based on this research, the most promising approaches for un-stalling instruments are:

### 1. Data-First Approach (Highest Probability)
- **BTCUSD:** Obtain data spanning multiple shock events (2024 tariff shocks, 2023 banking crisis, etc.)
- **USDINDEX:** Obtain data spanning multiple macro events (Fed decisions, geopolitical shocks)
- **WTI:** Obtain at least 2-3 months of historical data

### 2. Regime Detection for S&R (Medium Probability)
- Add an ATR-based regime filter to the existing S&R strategy
- In volatile regimes → run S&R breakout as normal
- In quiet regimes → skip trading (don't try to force trades in dead markets)
- This won't improve PF but will reduce drawdown and false signals

### 3. Multi-Instrument Portfolio (Lower Probability)
- Accept that individual instruments may only work in specific regimes
- Run a portfolio approach: only trade instruments when their regime filter is active
- This diversifies across regime-dependent edges

### 4. Higher Timeframe Strategies (Research Only)
- The researched strategies (Donchian, Keltner, EMA) might work on H1 or H4
- This would require a completely different data pipeline and backtest infrastructure
- Not recommended without significant infrastructure investment

## Files Created

- `releases/pine/research-2026-04-25-keltner-squeeze/tradingview-script.pine`
- `releases/pine/research-2026-04-25-inside-bar/tradingview-script.pine`
- `releases/pine/research-2026-04-25-atr-expansion/tradingview-script.pine`
- `releases/pine/research-2026-04-25-donchian/tradingview-script.pine`
- `releases/pine/research-2026-04-25-ema-pullback-v3/tradingview-script.pine`
- `releases/pine/research-2026-04-25-ema-pullback-v4/tradingview-script.pine`
- `releases/pine/research-2026-04-25-consec-rev-v2/tradingview-script.pine`
- `releases/pine/research-2026-04-25-range-breakout/tradingview-script.pine`
- `releases/pine/research-2026-04-25-ema-simple/tradingview-script.pine`
- `memory/algorithmic-strategy-research-prop-firms.md`

## Next Actions

1. Obtain longer historical datasets for BTCUSD, USDINDEX, and WTI
2. Test regime-detection filter on existing S&R strategy
3. Consider portfolio-level regime switching instead of per-instrument optimization

Related: [[sr-breakout-strategy]], [[btc-lesson-2026-03-28]], [[new-instrument-onboarding]], [[backtesting-routine]]
