---
title: "System Review — Hold Time Analysis"
date: 2026-05-26
tags: [system-review, hold-time, stop-loss, signal-weights, timeframe-mismatch]
status: diagnostic
---

# Hold Time Analysis — Why Trades Exit Within Days Instead of Months

## Summary

**Diagnosis:** The system has a structural **timeframe mismatch**. The signal pipeline and risk parameters are calibrated for swing trading (days-to-weeks), while the design spec demands monthly/quarterly holding. This mismatch produced an **average hold time of 11.9 days** across 14 closed trades, with 3 trades exited in 2–4 days. 12 of 14 closed trades were losers.

The three levers that most urgently need adjustment are the **stop-loss width**, the **signal weight distribution**, and the **technical analysis timeframe**.

---

## 1. Hold Time Distribution

| Bucket | Trades | % of Total |
|--------|--------|-----------|
| 0–5 days | 3 (EXLS, DECK, RMD#2) | 21% |
| 6–10 days | 5 (MWA, CRM, FSS, MPTI, NOV#2) | 36% |
| 11–20 days | 4 (NOV#1, CALM, USLM, ALSN) | 29% |
| 20+ days | 2 (RMD#1, TGLS) | 14% |
| **Average** | **11.9 days** | — |

### The 3 Rapid Exits (≤5 days)

| Ticker | Entry | Exit | Days | P&L | Cause |
|--------|-------|------|------|------|-------|
| EXLS | Apr 8 | Apr 10 | 2 | -$427 | Stop-loss triggered at -5.98% in 2 days |
| DECK | Apr 27 | Apr 29 | 2 | -$2,236 | Stop-loss + 37% equity concentration |
| RMD#2 | Apr 27 | May 1 | 4 | -$543 | -5% single-day drop, -8.7% total |

All three were stop-loss exits. The positions never had time to develop.

---

## 2. Five Root Causes

### Cause 1: Stop-Loss Width Is Calibrated for Swing Trading

```python
# execution/orders.py — current settings
ATR_STOP_MULTIPLIER = 2.0   # ← way too tight for monthly+
ATR_TARGET_MULTIPLIER = 3.0  # → 1.5:1 R/R ratio
```

A 2× ATR stop on a stock with $2 ATR means a $4 stop distance. On a $80 stock, that is a **5% stop** — meaning any normal daily move of 2-3% plus a gap down kills the position. For a monthly/quarterly hold, a stock needs room to breathe through normal retracements.

**What monthly/quarterly strategies actually use:**
- William O'Neil (CANSLIM): 7–8% hard stop, not ATR-based
- Trend-following CTAs: 3–6× ATR for multi-week holds
- Value investors: 15–25% drawdown tolerance, exit on thesis break, not price

**Current 2× ATR ≈ 3–8% stop on typical stocks** — this guarantees you get stopped out of every position that has a normal pullback.

### Cause 2: The -5% Auto-Exit Scanner Is Trigger-Happy

```python
# execution/risk.py — check_stop_loss_violations()
if pnl_pct <= -0.05:  # ← fires on any normal pullback
```

The auto-exit at -5% was added May 16 as an emergency fix for bleeding positions (BMRN at -6.3%, TDY at -6.1%). But it was set to the same aggressive level as the bracket stop. For monthly/quarterly holds, -5% is noise — the S&P 500 itself has 5% drawdowns multiple times per year. Individual stocks routinely pull back 5–10% within a multi-month uptrend.

**Fix:** Raise auto-exit threshold to **-12%** for monthly holds, **-15%** for quarterly. Match the stop to the timeframe.

### Cause 3: Technical Weight Dominates Signal Generation

```
Current weights:
  Technical:   0.55  ← dominates
  Fundamental: 0.35
  News:        0.10
```

With 55% technical weight, the signal is driven by short-term price action (EMA crossovers, RSI readings, MACD histograms on daily bars). These indicators flip direction within days to weeks. A stock can have excellent fundamentals but score low because it just had a 3-day pullback — exactly when you should be buying for a monthly hold.

The technical indicators used are all short-term:
- **EMA 9/21 crossover** — designed for 1–2 week swing signals
- **RSI(14)** on daily bars — oscillates rapidly
- **MACD(12,26,9)** on daily — crosses within 1–3 weeks
- **Volume vs 20-day average** — very short-term

**For quarterly holding, fundamental analysis should be the primary driver (50–60%), with technical used only for entry timing.**

### Cause 4: No Pre-Trade Volatility Suitability Check

Before entering a trade for a monthly/quarterly hold, the system should ask: "Can this stock realistically be held for 30–90 days without hitting a 5% stop?"

A stock with ATR = $5 and price = $50 has 10% daily expected range. A 2× ATR stop on it is $10, or 20% — that might work. But a stock with ATR = $3 and price = $80 has an expected daily range of 3.75%. A 5% stop ($4) gets hit by a single bad day.

**Missing check:** Volatility-adjusted stop-to-expected-range ratio. The system currently treats all stocks identically regardless of volatility profile.

### Cause 5: No Thesis-Anchored Exit Logic

The bracket orders and auto-exit scanner create purely mechanical exits. There is no check of whether the *reason for the trade* still holds before exiting. When a stop is hit:

1. The system doesn't re-evaluate fundamentals
2. It doesn't check if the sector thesis is intact
3. It doesn't check if this is a broad market event vs. stock-specific

For monthly/quarterly holds, the exit question should be "Has the thesis broken?" — not "Did the price drop 5%?"

---

## 3. Recommended Fixes

### Fix 1 (CRITICAL): Widen Stop Parameters for Monthly/Quarterly Timeframe

**`execution/orders.py`:**
```python
# Before (swing trading):
ATR_STOP_MULTIPLIER = 2.0
ATR_TARGET_MULTIPLIER = 3.0

# After (monthly holding):
ATR_STOP_MULTIPLIER = 4.0   # Gives 2× more breathing room
ATR_TARGET_MULTIPLIER = 6.0  # Still 1.5:1 R/R
```

**`execution/risk.py` — auto-exit threshold:**
```python
# Before:
if pnl_pct <= -0.05:   # -5%

# After:
if pnl_pct <= -0.12:   # -12% for monthly holds
```

**Impact:** Estimated average hold time should increase from 11.9 days to 20–30+ days, with fewer premature exits on normal volatility.

### Fix 2 (HIGH): Rebalance Signal Weights — Fundamental-Led

**`.env` and `signals/engine.py`:**
```
Before:  news=0.10, technical=0.55, fundamental=0.35
After:   news=0.20, technical=0.30, fundamental=0.50
```

**Rationale:**
- Fundamental score (from StockAnalyst DCF/moat/growth metrics) is the most durable signal for quarterly holds
- News sentiment (cumulative over weeks) has a multi-week shelf life
- Technical should be used for entry timing, not go/no-go decision

### Fix 3 (HIGH): Switch Technical Analysis to Weekly Bars

**`signals/technical.py`:**
```python
# Before:
timeframe=TimeFrame.Day,
days=60,

# After (quarterly strategy):
timeframe=TimeFrame.Week,
days=365,  # 52 weekly bars
```

**Indicator adjustments:**
- EMA: 9/21 weeks instead of days (or 10/40 week MA crossover — classic institutional)
- RSI(14) on weekly bars — much less noisy
- MACD(12,26,9) on weekly — crossovers take months, not days
- Volatility: use 14-week ATR

**Impact:** Technical signals will flip 4–6× less frequently, aligning with quarterly holding period. Signals that would have been "sell" on daily noise become "hold" on weekly trend.

### Fix 4 (MEDIUM): Add Pre-Trade Volatility Holdability Check

Add a function in `execution/risk.py`:

```python
def check_hold_suitability(entry_price: float, atr: float, hold_days: int = 30):
    """
    Returns False if the stock is too volatile to survive the intended hold period
    with the current stop width.
    
    Rule: expected max adverse excursion (N-day) ≈ ATR × sqrt(N) × 2
    If that exceeds the stop distance, the position is likely to be stopped out.
    """
    expected_swing = atr * (hold_days ** 0.5) * 2  # 2-sigma approx
    stop_distance = ATR_STOP_MULTIPLIER * atr
    
    if expected_swing > stop_distance:
        return False, f"volatility_too_high: expected {expected_swing:.2f} swing > {stop_distance:.2f} stop"
    return True, "ok"
```

This prevents entering positions that are statistically doomed to hit their stop within the intended hold period.

### Fix 5 (MEDIUM): Thesis-Based Exit Override

Instead of mechanically selling when stop is hit, add a re-evaluation step:

1. Stop is triggered → check if fundamentals have deteriorated
2. If fundamentals still strong → widen stop to original distance from current price (not close)
3. If fundamentals broken → exit immediately
4. This requires the fundamental score to be queryable mid-trade

### Fix 6 (LOW): Raise BUY Threshold

```
Before: BUY threshold = 0.25
After:  BUY threshold = 0.35 or 0.40
```

With lower technical weight, the total score range will narrow. A higher threshold means fewer, higher-conviction entries — which aligns with quarterly holding (fewer positions, held longer).

---

## 4. Impact Projection

| Metric | Before | After (estimated) |
|--------|--------|-------------------|
| Avg hold time | 11.9 days | 25–45 days |
| Trades per month | ~8–10 | ~3–5 |
| Stop-loss hit rate | ~85% | ~40–50% |
| Win rate | ~14% | 40–50% (target) |
| Max drawdown per trade | -8% | -12% to -15% |
| Signal source | 55% technical | 50% fundamental, 30% technical |

---

## 5. Implementation Order

| Priority | Fix | Files | Effort |
|----------|-----|-------|--------|
| 🔴 P0 | Widen ATR stops + auto-exit | `orders.py`, `risk.py` | 10 min |
| 🟠 P1 | Rebalance signal weights | `engine.py`, `.env` | 5 min |
| 🟠 P1 | Weekly bars for technicals | `technical.py` | 20 min |
| 🟡 P2 | Volatility holdability check | `risk.py` | 15 min |
| 🟡 P2 | Thesis-based exit override | `orders.py`, `engine.py` | 30 min |
| 🟢 P3 | Raise BUY threshold | `engine.py` | 2 min |

**Recommended:** Apply P0 and P1 immediately, observe for 2 weeks, then add P2-P3.

---

*Diagnosis completed: 2026-05-26*
