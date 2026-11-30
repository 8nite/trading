---
title: "Algorithmic Strategy Research — Prop Firm Proven Strategies"
date_created: 2026-04-25
date_modified: 2026-04-25
tags: [strategy-research, algo-trading, pine-script, prop-trading, regime-detection, momentum, mean-reversion, breakout]
---

# Algorithmic Strategy Research — Prop Firm Proven Strategies

> **Source:** Web research across LuxAlgo, PickMyTrade, TradingView script library, Wikipedia technical analysis references, and quantitative trading sources.
> **Purpose:** Identify proven algorithmic strategies that complement the existing S&R Breakout system (which works in shocks but fails in quiet markets).

---

## 1. Donchian Channel Breakout (Turtle-Style Momentum)

- **Core Logic:** Long on close above highest high(N); short on close below lowest low(N).
- **Key Parameters:** Channel Length 20 (10–55), Exit Length 10 (5–20), ATR Period 14.
- **Pine Core:** `ta.highest(high, length)`, `ta.lowest(low, length)`.
- **Asset Classes:** Forex, indices (USA500, NAS100), commodities (XAUUSD), crypto (BTCUSD).
- **Performance:** WR 35–40%, PF 1.2–1.8, requires R:R ≥ 2:1.
- **Why it works:** Fat-tailed returns — most directional gains come from a minority of days. Donchian captures the "meat" of these moves.
- **Prop Firm Fit:** Excellent. Low frequency, clear directional bias.

---

## 2. ATR Volatility Expansion Breakout

- **Core Logic:** Trade when ATR expands above its smoothed average × multiplier, confirming a volatility burst.
- **Key Parameters:** ATR Length 14, ATR MA Length 20, ATR Multiplier 1.5 (1.2–2.0).
- **Pine Core:** `ta.atr(14) > ta.sma(ta.atr(14), 20) * mult` combined with price breaking 20-period high/low.
- **Asset Classes:** Best on XAUUSD, BTCUSD, indices during news/events.
- **Performance:** WR 40–50%, PF 1.3–2.0 in volatile regimes. Fails when ATR flatlines.
- **Why it works:** Volatility clustering — expanded ATR tends to persist for several bars.
- **Prop Firm Fit:** Good. Requires session filters to avoid dead-hour noise.

---

## 3. Bollinger Bands Mean Reversion

- **Core Logic:** Buy at lower band + RSI oversold; sell at upper band + RSI overbought.
- **Key Parameters:** SMA Length 20, StdDev Mult 2.0, RSI Period 14, RSI thresholds 30/70.
- **Pine Core:** `ta.sma(close, 20) ± 2 * ta.stdev(close, 20)`, `%b = (close - lower) / (upper - lower)`.
- **Asset Classes:** Ranging instruments: EUR/USD, USD/JPY, indices in consolidation.
- **Performance:** WR 55–65%, PF 1.1–1.5. Hard stops required (price can walk the band).
- **Why it works:** ~88–90% of closes stay within 2σ bands; touches are statistical outliers likely to revert.
- **Prop Firm Fit:** Excellent complement to breakout strategies during low-volatility regimes.

---

## 4. Keltner Channel Squeeze → Breakout

- **Core Logic:** ATR-based bands. Enter on breakout after channel width is at its lowest in N bars (squeeze).
- **Key Parameters:** EMA 20, ATR 14, Mult 2.0 (1.5–3.0), Squeeze Lookback 20.
- **Pine Core:** `upper = ema + mult * atr; lower = ema - mult * atr`. Squeeze = `width == lowest(width, lookback)`.
- **Asset Classes:** All liquid markets; especially XAUUSD, Oil, USA500.
- **Performance:** WR 45–55%, PF 1.4–2.2 with volume confirmation.
- **Why it works:** Volatility is mean-reverting. Low-vol periods (squeeze) are followed by expansion.
- **Prop Firm Fit:** Very good. Squeeze acts as a natural filter.

---

## 5. Inside Bar Breakout

- **Core Logic:** Trade breakout of mother bar's high/low after an inside bar (consolidation).
- **Key Parameters:** Trend filter EMA 50, Min Mother Bar Size 0.5 ATR, Max IB Size 0.3 ATR.
- **Pine Core:** `insideBar = high < high[1] and low > low[1]`. Entry on close > mother high with trend.
- **Asset Classes:** Forex, crypto, indices. Best on 1H–4H.
- **Performance:** WR 50–60% with trend filter; 40–50% without. PF 1.3–1.8.
- **Why it works:** Inside bars represent compressed volatility. Breakout of the mother bar range signals directional resolution.
- **Prop Firm Fit:** Excellent. Objective rules, easy to backtest.

---

## 6. Multi-Timeframe EMA Stack + Momentum Confirmation

- **Core Logic:** Require Weekly trend + Daily context + 1H momentum zero-line cross before entry.
- **Key Parameters:** HTF Trend EMA 50 (Weekly), MTF EMA 20 (Daily), Entry Momentum 10.
- **Pine Core:** `request.security(syminfo.tickerid, "W", close > ema)` etc. `momentum = close - close[10]`.
- **Asset Classes:** All liquid markets. Powerful on indices and forex.
- **Performance:** WR 60–70%, PF 1.5–2.5. Low trade frequency.
- **Why it works:** Implements professional "top-down" analysis. Filters out most counter-trend trades.
- **Prop Firm Fit:** Excellent. High conviction, aligns with consistency rules.

---

## Cross-Strategy Summary Table

| Strategy | Regime | WR | PF | Best For |
|---|---|---|---|---|
| Donchian Breakout | Trending | 35–40% | 1.2–1.8 | Indices, commodities, crypto |
| ATR Expansion | High volatility | 40–50% | 1.3–2.0 | XAUUSD, BTCUSD, indices |
| BB Mean Reversion | Ranging / Low vol | 55–65% | 1.1–1.5 | Forex majors, indices |
| Keltner Squeeze | Compression → Expansion | 45–55% | 1.4–2.2 | All liquid markets |
| Inside Bar | Consolidation breakout | 50–60% | 1.3–1.8 | Forex, crypto, indices |
| Multi-TF EMA+Momentum | All (filtered) | 60–70% | 1.5–2.5 | All liquid markets |

---

## Recommendation for S&R Breakout Complementation

The existing **S&R Breakout** works in shocks but fails in quiet markets. Best additions:

1. **Primary Complement:** Bollinger Bands Mean Reversion — deploy when ATR < its 50-bar average.
2. **Volatility Filter:** Keltner Squeeze validation — only take S&R breakouts preceded by a squeeze.
3. **MTF Confirmation:** Add `request.security` daily trend checks to existing S&R breakout.

### Regime Switching Logic (Pine pseudocode)
```pinescript
atrSMA = ta.sma(ta.atr(14), 50)
isVolatile = ta.atr(14) > atrSMA
isQuiet = not isVolatile

// Volatile regime → S&R Breakout or Donchian
// Quiet regime → BB Mean Reversion
```

---

## Related Notes

- [[sr-breakout-strategy]] — Current primary strategy
- [[new-instrument-onboarding]] — Calibration SOP when adding these to new symbols
- [[backtesting-routine]] — 6-stage ladder for validating any new strategy
- [[btc-lesson-2026-03-28]] — Session filters and retest entries must be validated per instrument

## References

- LuxAlgo Prop Firm Strategies Hub (2025)
- PickMyTrade: "Unlock Prop Trading Profits: Top Algorithmic Strategies" (Dec 2025)
- Wikipedia: Donchian channel, Keltner channel, ATR, Bollinger Bands, Momentum, Mean reversion
- TradingView Public Library: FVG Quality Scorer, Moving Average Cross Toolkit, Apex Reversal Engine scripts
- Lento et al. (2007) — Bollinger Band effectiveness analysis
- Balsara, Chen, Zheng (2007) — Chinese stock market technical trading rules
