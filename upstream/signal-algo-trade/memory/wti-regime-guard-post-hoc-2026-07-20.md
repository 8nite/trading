---
title: WTI regime guard — honest post-hoc finding (defer to post-A1 data)
date_modified: 2026-07-20
tags: [wti, regime-guard, post-hoc-analysis, backtest, honest-finding, deferred]
related: [LATEST-SUMMARY, weekly-log-analysis-2026-07-20, deployment-2026-07-20, wti-2026-07-04-recalib, strategy-optimization-methodology]
---

# WTI regime guard — honest post-hoc finding (2026-07-20)

## TL;DR
Ran a post-hoc simulation of three regime-guard ideas against the
69 live WTI SHORT trades (6/30 → 7/20, net −$49.64, WR 17.4%).
**No guard meaningfully saved the bleed window.** Recommend
**deferring the regime guard** until the 2026-07-20 `i_min_sl` fix
(A1) has 2-3 weeks of live data, then re-evaluate.

## The analysis

Data: 69 WTI SHORT trades from `positions` endpoint (open 6/30+,
close ≤ 7/20). Entry price approximated from the matching
`signals` record (signal was published at trade open). M1 closes
from `WTI_GMT+0_NO-DST_M1.csv` for MA20/MA50 computation.

### Guards tested
1. **Trend filter (SHORT only)**: skip trade if `entry > MA20`
   (or MA50) at entry time — i.e., don't short an uptrend.
2. **Consecutive-loss cooldown**: after K consecutive losses, skip
   the next M trades.
3. **Daily loss cap**: stop trading after N losses in a day.
4. **Combined**: daily cap + MA20 filter.

### Results (all on the same 69-trade, pre-A1 window)

| Guard | Kept | PnL | WR | Δ vs base |
|---|---|---|---|---|
| **Base (no guard)** | 69 | −$49.64 | 17.4% | — |
| SHORT only if entry ≤ MA20 | 39 | −$42.08 | 10% | +$7.56 saved |
| SHORT only if entry ≤ MA50 | 37 | −$37.74 | 11% | +$11.90 saved |
| SHORT only if entry ≤ min(MA20,MA50) | 37 | −$37.74 | 11% | +$11.90 saved |
| After 2 losses, skip 2 | 41 | −$29.15 | 20% | +$20.49 saved |
| After 3 losses, skip 3 | 45 | −$32.60 | 20% | +$17.04 saved |
| After 3 losses, skip 5 | 34 | −$33.37 | 18% | +$16.27 saved |
| Daily loss cap 1 | 16 | −$20.26 | 6% | +$29.38 saved |
| Daily loss cap 2 | 31 | −$30.92 | 10% | +$18.72 saved |
| Daily cap 2 + MA20 | 25 | −$29.53 | 8% | +$20.11 saved |
| Daily cap 3 + MA20 | 32 | −$34.64 | 9% | +$15.00 saved |

**Best PnL saved: $29.38 (daily cap 1)** — but at the cost of WR 6%
and only 16 trades kept. **Best WR improvement: 20% (consec-loss
cooldown K=2,M=2)** — still net negative. The MA-trend filters save
the least because most of the bleed trades passed the trend filter
(the trades that "skipped" were small losses; the trades that
"survived" the filter were still 10-11% WR losers).

## Why no guard saves the week

The 6/30 → 7/20 bleed was caused by **two stacked factors**:
1. Broken stop-loss floor ($0.06 instead of the validated $0.60)
   — fixed today by A1.
2. Short-only into a +23% rally — no regime guard, but also the
   signal count and SL distance under the broken-floor regime
   produced a long tail of small losses plus a few larger ones.

A regime guard is the right design lever for factor 2, but
**it cannot fix factor 1.** Under the broken-floor regime, even
"good" regime-filtered trades lost at 10% WR because the SL was
too tight. Once A1 restores the $0.60 floor, the trade count
drops, the WR returns to the designed 25-30% band, and the
remaining trades are higher-quality. **A regime guard evaluated
against pre-A1 data is evaluating the wrong regime.**

## What this analysis IS good for

- **Rules out "obvious" regime guards that would have helped in
  hindsight.** The MA20 filter is the most intuitive guard; the
  data shows it doesn't work. Don't propose it without a stronger
  rationale.
- **Quantifies the "consec-loss cooldown" design space.** K=2, M=2
  is the best of the cooldown variants tested (WR 20%, PnL
  −$29.15). This becomes a candidate if the post-A1 data shows
  a similar tail-loss pattern.
- **Defines the post-A1 evaluation criteria.** Once A1 is live
  for 2-3 weeks, re-run this analysis. If the new live data
  shows the same shape (long tail of small losses in a trending
  market), then the consec-loss cooldown (K=2, M=2) is a good
  candidate for a full backtest ladder.

## The proposed regime guard ladder (post-A1, do not start yet)

Per the methodology in [[strategy-optimization-methodology]]:

1. **Wait for 2-3 weeks of post-A1 live data.** Target: 20+ new
   WTI trades (with the wider floor, trade count will be lower
   than the broken-floor rate).
2. **If the post-A1 WR is within the designed 25-30% band:** no
   regime guard needed. The 7/20 bleed was the A1 fix, not a
   regime problem.
3. **If the post-A1 WR is still <25%:** run a one-factor
   backtest sweep of {K=2,M=2; K=3,M=3; K=2,M=3} consec-loss
   cooldown on the 6-stage ladder (smoke → validation → IS → OOS).
   Ship only if PF improves ≥ 0.1 OOS.
4. **Do not ship a regime guard based on pre-A1 data.** The
   evidence says it doesn't help; the only valid test is against
   the corrected-floor regime.

## Open items
- [ ] Re-run this analysis on 2026-07-21 + 1-2 weeks of post-A1
      live data. Compare shape to the table above.
- [ ] If post-A1 shape matches: enter the regime-guard ladder.
- [ ] Update [[LATEST-SUMMARY]] when a regime guard is locked +
      deployed (or when the post-A1 data shows it's not needed).
