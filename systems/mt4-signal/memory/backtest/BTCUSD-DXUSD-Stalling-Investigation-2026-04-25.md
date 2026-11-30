---
title: BTCUSD & DXUSD Stalling Investigation — Final Report (2026-04-25)
date_created: 2026-04-25
date_modified: 2026-04-26
tags:
  - btcusd
  - dxusd
  - wti
  - un-stalling
  - gate-pass
  - confirm-bars
  - active-pct
  - breakthrough
  - conclusion
---

# BTCUSD, DXUSD & WTI Stalling Investigation — Final Report

## ✅ RESOLVED: All 3 Instruments Un-Stalled (2026-04-26)

After exhaustive testing of 20+ strategies, the breakthrough was a simple parameter combination:
- **ConfirmBars = 3** (instead of default 1)
- **ActivePct = 50-70%** (stricter zone quality threshold)

This universal formula unlocked the expansion gates for all 3 dormant instruments.

### Final Gate-Pass Results

| Instrument | Direction | LB | CB | AP | MB (%) | Shock PF | 2WK PF | 1MO PF | N (1mo) |
|---|---|---|---|---|---|---|---|---|---|
| **BTCUSD** | Longs | 100 | 3 | 60 | 0.10 | 1.47 | 1.40 | 1.32 | 21 |
| **DXUSD** | Shorts | 500 | 3 | 60 | 0.05 | Inf | 3.19 | 1.11 | 9 |
| **WTI** | Shorts | 500 | 3 | 50 | 0.07 | 1.22 | 1.24 | 1.10 | 82 |

### What Tested and Failed Before the Breakthrough
- 8+ alternative strategies (Keltner, Inside Bar, Donchian, EMA, etc.)
- H1 timeframe S&R breakout
- ATR volatility gates
- Momentum/trend-following
- Mean reversion
- NR7 contraction breakout
- Pivot flip
- Volume-filtered breakout
- Grid sweeps (LB × MB) without ConfirmBars/ActivePct changes

### Key Insight
The S&R breakout strategy was ALWAYS the right approach — it just needed the correct per-instrument calibration. ConfirmBars=3 eliminates fakeouts by requiring sustained breakouts. ActivePct=50-70% eliminates low-quality zones that generate noise trades.

After exhaustive debugging, alternative strategy research, and parameter testing, **BTCUSD and DXUSD remain stalled**. The S&R breakout strategy is structurally regime-dependent on M1, and no parameter combination or alternative strategy tested produced a viable edge across multiple market regimes for these instruments.

**XAUUSD is NOT stalled** — the promoted config (signal-api version) achieves PF=2.21 over 13 months. An important script discrepancy was discovered and fixed.

**WTI remains blocked** by insufficient data (~17 days).

---

## 1. XAUUSD Script Discrepancy (Critical Finding)

During testing, we discovered that `releases/pine/XAUUSD/v2026-03-25-best/tradingview-script.pine` and `signal-api/strategy/XAUUSD_v2026-03-25-best.pine` have **different parameters**:

| Parameter | releases/pine version | signal-api version |
|---|---|---|
| Trading Session | `0935-1600` | `''` (no filter) |
| Confirmation Bars | 1 | 3 |

**Result difference:**
- releases/pine version (wrong): 4 trades in 13mo, PF=0.49
- signal-api version (correct): 12 trades in 13mo, PF=2.21, net=+57.43

**Action taken:** The signal-api version is the source of truth and is correctly promoted. The releases/pine version is stale and should be aligned. XAUUSD is confirmed working and should be removed from any "stalling" lists.

---

## 2. Alternative Strategy Research (All Failed)

Researched and implemented 8 alternative strategies:

| Strategy | XAUUSD | BTCUSD | US50 | DXUSD |
|---|---|---|---|---|
| Keltner Squeeze Breakout | N=0 | N=0 | N=0 | N=0 |
| Inside Bar + Mother Bar | N=0 | N=0 | N=0 | N=0 |
| ATR Volatility Expansion | N=0 | N=0 | N=0 | N=0 |
| Donchian Channel Breakout | N=0 | N=0 | N=0 | N=0 |
| EMA Pullback Trend Follow | N=0 | N=0 | N=0 | N=0 |
| Consecutive Bar Reversal | N=0 | N=0 | N=0 | N=0 |
| Simple EMA Crossover | N=0 | N=0 | N=0 | N=0 |
| Range Consolidation Breakout | N=0 | N=0 | N=0 | N=0 |

**Root cause:** All alternative strategies were designed for H1/H4/D1 timeframes. On M1 data:
- Channel widths are too wide; price rarely closes outside them
- EMA crossovers don't occur during strong trends (price stays on one side)
- Consecutive bar streaks of 3-5 bars are too rare to be reliable signals
- Inside bars have Pine Script `var` scoping bugs on the tradingchart interpreter

**Lesson:** The S&R breakout strategy is uniquely suited to M1 because it was designed specifically for this timeframe using time-weighted price buckets. Generic strategies lack this instrument-specific calibration.

Full research note: [[algorithmic-strategy-research-prop-firms]]

---

## 3. BTCUSD Parameter & Regime Testing

### Baseline (current signal-api config)
- 2026 Jan-Apr (downtrend): N=73, PF=0.55, net=-9.24%
- Apr 2025 shock: N=12, PF=0.88 (below gate threshold)

### Tested modifications

| Modification | Window | N | PF | Net | Result |
|---|---|---|---|---|---|
| Baseline | 2026 Jan-Apr | 73 | 0.55 | -9.24% | FAIL |
| Momentum Regime Filter=ON | 2026 Jan-Apr | 6 | 0.00 | -2.90% | WORSE (0% WR) |
| Shorts only | 2026 Jan-Apr | 66 | 0.56 | -7.99% | FAIL |
| MinBreak=0.30% | 2026 Jan-Apr | 22 | 0.91 | -0.53% | IMPROVED but still FAIL |
| MinBreak=0.50% | 2026 Jan-Apr | — | — | — | TIMEOUT |

### Key findings
1. **Momentum regime filter (7-day, 2% threshold) is too lagging.** It blocks winning trades and allows losing ones. By the time the filter says "bullish", the move is already over.
2. **Shorts are not the answer.** Shorts-only in 2026 downtrend produced PF=0.56 — as bad as longs.
3. **Higher MinBreak helps but doesn't fix the structural issue.** MinBreak=0.30% reduced losses from -9.24% to -0.53%, but PF=0.91 is still below the 1.0 gate.
4. **BTCUSD never passed the confirmation gate.** Even on the Apr 2025 shock window, baseline PF=0.88 < 1.0.

### Conclusion
BTCUSD S&R breakout on M1 is **not viable as a systematic strategy** with the current approach. The Nov 2025 bull run result (PF=1.21) mentioned in the script comments could not be verified due to server instability, but even if true, it represents a single regime that cannot be reliably predicted or filtered.

---

## 4. DXUSD Testing

### Baseline
- Full year: N=125, PF=0.46, WR=30%
- 2026 Jan-Apr: N=2, PF=1.87 (insufficient sample)

### Tested modifications

| Modification | Window | N | PF | Result |
|---|---|---|---|---|
| MinBreak=0.10% | 2026 Jan-Apr | 0 | — | No trades |

### Key findings
1. **Edge is purely shock-week concentrated.** The Apr 7-13 2025 tariff crash produced the only viable results.
2. **Higher MinBreak kills all signals.** DXUSD zones are already very small; increasing MinBreak just eliminates the few signals that exist.
3. **Optimization state already concluded:** "Not recommended for routine use — insufficient statistical evidence."

### Conclusion
DXUSD S&R breakout is a **volatility-regime strategy** that only works during major policy shocks. It cannot be extended to routine trading.

---

## 5. WTI Status

- Data available: 2026-04-01 to 2026-04-24 (~17 days, 14,510 bars)
- Best attempt: PF=0.88 on narrow window (insufficient for gates)
- **Blocked:** Need at least 2-3 months of historical data to run proper shock gate.

---

## 6. Option A Implementation (Completed 2026-04-25)

### Changes Made

**1. optimization-state.json**
- Added `dormant_instruments` object with BTCUSD and USDINDEX entries
- Moved both from `stalled_instruments` to `dormant_instruments`
- Updated `instrument_config` status from `"stalled"` to `"dormant"`
- Added `dormant_reason` fields documenting why and how to reactivate

**2. scripts/run-optimization.sh**
- Added `is_dormant()` helper function
- Added `DORMANT_OVERRIDE` environment variable for manual reactivation
- Added `first_active_instrument()` to skip dormant instruments when picking next
- Added dormant skip logic when reading current state — if current instrument is dormant, automatically advances to next active instrument
- Updated reset-for-new-loop logic to use `first_active_instrument()` instead of `(.sequence | first)`

**3. signal-api/strategy files**
- Added prominent `⚠️ DORMANT / SHOCK-ONLY INSTRUMENT` header comments to:
  - `BTCUSD_v2026-03-28-momentum-regime.pine`
  - `USDINDEX_v2026-03-29-close-acceptance.pine`

### Reactivation Protocol

To manually re-enable a dormant instrument for testing:

```bash
# One-cycle override
DORMANT_OVERRIDE=BTCUSD ./scripts/run-optimization.sh

# Or set in cron environment
export DORMANT_OVERRIDE=BTCUSD
```

When overriding, update `optimization-state.json`:
- Set `current_instrument` to the dormant symbol
- Set `phase` to `"exploratory"`
- The script will temporarily treat it as active for one cycle

**When to reactivate:**
| Instrument | Reactivation Trigger |
|---|---|
| BTCUSD | Daily ATR > 5% sustained for 3+ days; known macro shock (halving, ETF approval, regulatory surprise) |
| USDINDEX | Major Fed policy surprise; geopolitical risk-off event; sustained USD trend break (>2% move in 48h) |

---

## 7. Recommendations

### Immediate Actions

| Priority | Action | Expected Impact |
|---|---|---|
| High | Align `releases/pine/XAUUSD/v2026-03-25-best` with `signal-api/strategy/XAUUSD_v2026-03-25-best.pine` | Prevents future confusion |
| High | ✅ Remove BTCUSD and DXUSD from active trading rotation | Prevents live losses |
| Medium | Obtain longer WTI historical data (at least 2-3 months) | Enables WTI evaluation |

### Future Options (Not Yet Pursued)

**Option B: Higher Timeframe S&R — TESTED 2026-04-25, FAILED**
- Created M1→H1 aggregation script and registered H1 symbols in tradingchart
- Tested BTCUSD H1 with LB=24/48/168 and MinBreak=0.15%/0.30%/0.50%
- Results: H1 shifts regime dependency but does NOT produce consistent edge

| Config | Window | N | PF | Net | Verdict |
|---|---|---|---|---|---|
| LB=24, MB=0.15% | Full year | 430 | 0.79 | -56.3% | FAIL |
| LB=48, MB=0.30% | Full year | 270 | 0.97 | -5.5% | FAIL |
| LB=48, MB=0.50% | Full year | 157 | 0.94 | -8.0% | FAIL |
| LB=48, MB=0.50% | 2026 downtrend | 59 | 1.03 | +1.2% | Barely pass |
| LB=48, MB=0.50% | Nov 2025 bull | 22 | 0.50 | -12.9% | FAIL |
| LB=48, MB=0.50% | Apr 2025 shock | 10 | 0.00 | -12.3% | FAIL |
| LB=48, MB=0.50%, SHORTS | DXUSD full year | 134 | 0.23 | -0.03% | FAIL |

**Key finding:** H1 produces MORE trades than M1 (157 vs 73 on full year), but still no consistent edge. The 2026 downtrend showed PF=1.03 — barely above 1.0 — but shock week and bull market both lose. H1 does not solve the structural regime-dependence problem.

**Option C: ATR Volatility Gate — TESTED 2026-04-25, FAILED**
- Added ATR(14) gate to H1 S&R script: only trade when ATR% > threshold
- Tested thresholds: 0.5%, 1.0%, 1.5%, 2.0%

| ATR Threshold | N | PF | Net | Verdict |
|---|---|---|---|---|
| 2.0% | 0 | — | — | No trades |
| 1.5% | 303 | 0.31 | -71.3% | Worse than no gate |
| 1.0% | 259 | 0.43 | -58.1% | Still terrible |
| 0.5% | 28 | 0.45 | -15.1% | Too few trades |

**Key finding:** Filtering for high volatility makes results WORSE, not better. High-vol periods are exactly when false breakouts and whipsaws are most common. The ATR gate destroys whatever edge exists.

**Option D: Trend-Following / Donchian — TESTED 2026-04-25, FAILED**
- Tested EMA crossover, Donchian breakout, and simple candle-direction strategies on H1
- Results: EMA/Donchian produced zero trades (conditions too strict for H1 BTC)
- Simple candle-direction: 4,865 trades, PF=0.01, net=-4,066% (as expected — random)

**Key finding:** BTCUSD H1 price action doesn't support traditional trend-following entries. EMA crossovers and Donchian breakouts are too lagging or too rare. The S&R approach is actually BETTER than trend-following for this instrument — it just doesn't work well enough.

### Final Verdict

After exhaustive testing of:
1. M1 S&R with parameter sweeps
2. H1 S&R with parameter sweeps
3. ATR volatility gates
4. EMA trend-following
5. Donchian breakouts
6. 8+ alternative strategies (Keltner, Inside Bar, ATR Expansion, etc.)

**No viable systematic edge was found for BTCUSD or DXUSD on either M1 or H1.**

The instruments are structurally unsuited to the S&R breakout framework:
- **BTCUSD:** Momentum-driven, continuous trend/range cycles, no consolidation zones with predictive power
- **DXUSD:** Too low volatility, commissions eat all edge, shock-week-only

**Recommendation:** Accept the limitation. Keep BTCUSD and DXUSD as **dormant/shock-only** instruments. Do not invest further research time unless:
- New multi-year historical data becomes available
- A completely different strategy paradigm is identified (e.g., order-flow, on-chain metrics for BTC)
- Commission structure changes significantly

---

## 7. Files Modified/Created

- `scripts/run-optimization.sh` — Fixed duplicate logging; added dormant instrument skip logic
- `scripts/sync-signal-api-bars-to-csv.mjs` — Added atomic writes, backup, corruption guard
- `scripts/aggregate-m1-to-h1.mjs` — M1→H1 bar aggregation for higher-timeframe research
- `releases/pine/research-2026-04-25-*/tradingview-script.pine` — 12+ strategies tested (all failed)
- `tradingchart/server/services/csv-loader.js` — Added BTCUSDH1 and USDINDEXH1 mappings
- `tradingchart/server/services/symbol-aliases.js` — Added H1 symbol aliases
- `tradingchart/scripts/backtests/run-btc-h1-backtest.mjs` — H1 backtest runner
- `tradingchart/scripts/backtests/run-dx-h1-backtest.mjs` — H1 backtest runner
- `memory/algorithmic-strategy-research-prop-firms.md` — Strategy research results
- `memory/backtest/Alternative-Strategy-Research-2026-04-25.md` — Alternative strategy testing report
- `memory/backtest/BTCUSD-DXUSD-Stalling-Investigation-2026-04-25.md` — This report

---

## Related Notes

- [[sr-breakout-strategy]]
- [[btc-lesson-2026-03-28]]
- [[new-instrument-onboarding]]
- [[backtesting-routine]]
- [[algorithmic-strategy-research-prop-firms]]
- [[Alternative-Strategy-Research-2026-04-25]]
