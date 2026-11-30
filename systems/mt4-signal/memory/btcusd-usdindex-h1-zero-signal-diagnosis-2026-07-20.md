---
title: BTCUSD + USDINDEX H1 zero-signal diagnosis (2026-07-20)
date_modified: 2026-07-20
tags: [diagnosis, btusd, usdindex, h1, min-tp, regime, backtest-plan, zero-signals]
related: [LATEST-SUMMARY, deployment-2026-07-20, weekly-log-analysis-2026-07-20, h1-strategy-starvation-2026-06-02, btcusd-config-regression-fix-2026-06-25, usdindex-h1-validated-2026-06-27]
---

# BTCUSD + USDINDEX H1 zero-signal diagnosis

## Symptom (live, as of 2026-07-20)
- **BTCUSD H1**: 44 breakouts detected → 0 signals generated (current cycle)
- **USDINDEX H1**: 22 breakouts detected → 0 signals (since 2026-06-27 deploy)
- Both strategies load and scan; the filter chain (zone strength → consol → breakout distance → TP zone → RR) rejects every breakout.

## Per-strategy root cause

### BTCUSD H1 — `MinTP = 0.70%` is structurally too tight at 2026 prices
Config (`BTCUSD_v2026-05-28-h1.pine`): LB=100, MinSignal=15, MinConsol=2,
**MinBreak=0.10%, MinTP=0.70%**, RR=1.5, both directions.

At the live BTC price of **~$120,000** (2026-07-20):
- MinTP = 0.70% × $120,000 = **$840**
- An H1 breakout needs to find a qualifying zone at least $840 in the
  breakout direction. This is rare — 2026 BTC has been in a $100k–$120k
  range with H1 swings of $200–$600.

This config was restored on 2026-06-25 from the rejected `m1-relaxed`
configuration (see [[btcusd-config-regression-fix-2026-06-25]]). The
**0.70% MinTP was the original BTC H1 value**, set when BTC was at
~$60k (2024-2025). At $60k, 0.70% = $420 — already aggressive, but
achievable. At $120k, it's 2× harder. **The param has not been
recalibrated for the 2026 price level.**

### USDINDEX H1 — validated config but out-of-sample losing regime
Config (`USDINDEX_v2026-06-27-h1.pine`): LB=100, MinSignal=15,
MinConsol=2, MinBreak=0.05%, **MinTP=0.30%**, RR=1.5, SHORT-only.

At DX ~$97–$103 (2026-07-20):
- MinTP = 0.30% × $100 = **$0.30**
- 22 breakouts → 0 signals means none of them had a qualifying zone
  $0.30+ away with 1.5× the SL distance.

Per the validation note [[usdindex-h1-validated-2026-06-27]] the
strategy was tested on **2025-04 → 2026-04-24** with full-year PF 1.20,
but the note explicitly flags two losing quarters in the validation
window:
- Jul-Oct 2025: PF 0.92, N=15
- Jan-Apr 2026: PF 0.92, N=12

**The 2026-05 → 2026-07 live window is a continuation of the
Jan-Apr 2026 losing regime** (DX has been range-bound 97-103 with low
trending volatility). The strategy is correct for the trend-friendly
regimes that produced 3 of 5 profitable quarters. In a ranging
regime, even valid breakouts fail the TP/RR filter because the next
qualifying zone is rarely $0.30+ away in a 30-pip range.

## Recommended fix (backtest ladder, not deploy)

### BTCUSD
1. **Stage 1 smoke (2-week)**: One-factor sweep of `i_min_tp_pct`:
   {0.70, 0.50, 0.40, 0.30, 0.20, 0.15}. Local runner on 2026-07-06 →
   2026-07-19. Target: N ≥ 5 trades, PF ≥ 0.5. Expected winner: **0.30
   or 0.40** (matching the price-doubling math: at $120k, 0.30% = $360,
   achievable on H1).
2. **Stage 2-3**: Fix MinTP at the smoke winner; one-factor sweep on
   MinRR {1.5, 2.0, 2.5} and MinBreak {0.05, 0.10, 0.15}.
3. **Stage 4 (in-sample quarter)**: 2026 Q2 on the locked config.
4. **Stage 5 (OOS)**: 2026 Q3 (current quarter) or 2025 Q2/Q3.
5. **Stage 6 (generality)**: Verify on at least one other high-priced
   asset (XAUUSD at $4,000 has a similar absolute-TP challenge).

### USDINDEX
The strategy is regime-sensitive, not param-broken. Two paths:
- **A) Accept the regime loss.** Document that USDINDEX is dormant in
  ranging DX markets; monitor for the next trending regime (DX
  >100-pip weekly range) before re-enabling.
- **B) Recalibrate for the ranging regime.** Sweep `i_min_tp_pct`
  {0.30, 0.20, 0.15, 0.10} and `i_min_break_pct` {0.05, 0.03, 0.02}
  on a 2026-only window. Expect **lower PF** (the ranging regime
  doesn't produce the big moves the strategy needs) but at least N>0
  signals so we have live data to evaluate.

**Recommend A** for now: the strategy is validated and the regime is
known-bad. Don't push a re-tuned config without a full ladder.

## Why "just relax MinTP" is the wrong move
For BTC, relaxing MinTP to 0.30% without a full ladder risks
re-introducing the 6/8-style "m1-relaxed" overfit that BTC just
recovered from. The 0.70% was the right number at $60k; the right
number at $120k is unknown. The backtest ladder is the only way to
find it without gambling.

For USDINDEX, relaxing MinTP in a ranging regime just means we'll
take more low-quality trades that still lose. The structural answer
is regime-aware activation, not a param tweak.

## Open items
- [ ] Run BTCUSD MinTP sweep (Stage 1) — the local runner can use
      the existing `BTCUSD_v2026-05-28-h1.pine` and the BTC H1 data
      aggregated by the live engine (`BTCUSD|H1: 509 bars` after the
      7/20 compaction).
- [ ] Decision on USDINDEX: regime-accept vs recalibrate. Recommend
      regime-accept for 2026 Q3, revisit if DX breaks out of 97-103.
- [ ] Update the daily-trade-monitor to surface "breakouts detected vs
      signals generated" prominently so this class of silent-reject is
      visible without grepping engine logs.
