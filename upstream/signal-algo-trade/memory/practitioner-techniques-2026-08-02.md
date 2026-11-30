---
title: "Practitioner trading techniques — online research 2026-08-02"
date_modified: 2026-08-02
tags: [research, practitioner, ohlcv, mean-reversion, breakout, integration, online-search]
sources:
  - "https://www.quantifiedstrategies.com (QS — Oddmund Groette, backtested since 2012)"
  - "https://fapi.binance.com (free funding-rate endpoint, verified 2026-08-02)"
  - "https://www.cftc.gov (Commitment of Traders)"
related:
  - "[[vol-target-and-regime-filter-2026-08-02]]"
  - "[[backtest-robustness-guide]]"
  - "[[atr-chandelier-trail-g1-g3-verdict-2026-08-02]]"
---

# Practitioner trading techniques — 2026-08-02 online research

Direct-fetch research (no delegation — prior agent attempt hallucinated its file write).
Context: 4 live Pine books. BTC = turbulence-LOVING (vol-filters hurt). DX/WTI = mean-reverting
chop-bleed shorts (vol-regime filter won PF 1.20→1.27 on DX, see
[[vol-target-and-regime-filter-2026-08-02]]). XAU = breakout (untested for filters).

## A. Implement-now (pure OHLCV) — ranked by fit

### A1. IBS — Internal Bar Strength  ★ TOP CANDIDATE
- **Formula**: `IBS = (close - low) / (high - low)` — ranges 0..1. 1-line, pure OHLC.
- **Mechanic**: mean-reversion. Low IBS = closed near low (oversold, rebound likely).
  High IBS = closed near high (stretched, revert down likely).
- **QS backtest** (QQQ, 1998-2026): Normalized variant N=185, **76% WR, PF 2.7**, CAGR 5.6%,
  10% exposure, maxDD 13%. Second variant N=439, 70% WR, PF 2.1, CAGR 12.5%.
- **Fit for our books**: 
  - **DX shorts / WTI shorts**: use as entry-QUALITY filter — only take the short when entry-bar
    IBS is HIGH (closed near high → stretched up → reversion favors the short). Orthogonal to
    Module B (regime filter) → stackable.
  - BTC: skip (momentum book; mean-reversion filter is backwards there, same lesson as vol-target).
- **Source**: https://www.quantifiedstrategies.com/2-ibs-indicator-strategies-that-exploit-short-term-reversals/
- **Exact rules paywalled** but IBS formula + Connors canonical thresholds (<0.2 buy, >0.5 exit)
  are public domain. Implement as: short allowed only if `IBS >= i_ibs_short_min` (e.g. 0.7).

### A2. Connors %b (Bollinger %b mean-reversion)
- **Mechanic**: `%b = (close - lower) / (upper - lower)`; mean-revert at extremes.
- **Fit**: DX/WTI shorts (same mean-reversion class as IBS). Overlaps IBS — pick ONE, not both.
- **Source**: https://www.quantifiedstrategies.com/larry-connors-b-strategy-bollinger-band/
- **Verdict**: lower priority than IBS (IBS is simpler and QS published stronger numbers).

### A3. Connors Multiple Days Up/Down
- **Mechanic**: after N consecutive up bars → short (mean-reversion); N down → long.
- **Fit**: DX/WTI shorts as confirmation. Pure price-action, no indicator.
- **Source**: https://www.quantifiedstrategies.com/multiple-days-up-and-multiple-days-down-trading-strategy-larry-connors/
- **Verdict**: candidate, but IBS captures the same effect more precisely.

## B. NEGATIVE results (do NOT pursue — verified failures)

### B1. Bollinger Band Squeeze — SKIP
- QS backtested across many assets: **"We tried many assets with no success. We tried several
  twists — also with no success... plenty of other and better indicators are out there."**
- Only marginal on consumer staples (PEP: 12.5% vs buy-hold 14.8%, 61% exposure).
- **Source**: https://www.quantifiedstrategies.com/bollinger-band-squeeze-strategy/
- **Action**: do NOT implement as a breakout trigger for BTC/XAU. The S&R-zone logic already
  captures consolidation→expansion better than BB-width does.

## C. Cheap-data supplements (verified free, need integration path)

### C1. Binance funding rate (BTC perpetual) ★ VERIFIED FREE + PIPELINE BUILT
- **Endpoint**: `https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=N`
  Returns `{fundingRate, markPrice, fundingTime}`. **Tested 2026-08-02: works, no auth.**
- **Pipeline BUILT & REUSABLE** (the real deliverable, see `releases/pine/BTCUSD/v2026-08-02-funding/RELEASE.md`):
  - Interpreter: `/home/herbert/tradingchart/server/pine/interpreter.js:309` adds `funding` built-in (additive, default 0).
  - Runner: `scripts/run-funding-backtest.mjs` (forward-fills 8h→H1, 99.9% coverage).
  - Dataset: `BTCUSDT_funding_2025-03_2026-03.csv` (1147 records, full BTC window).
  - Pine: read `funding` like any series. Drop-in for any future book/signal.
- **TESTED on BTC — REJECTED** (runs 157-160). Filter fails in BOTH directions:
  - Block shorts at capitulation (funding<−0.00003): PF 1.130→1.090. Blocked shorts were profitable trend trades.
  - Block longs at complacent-bull clamp (funding≥+0.01%): PF 1.130→1.060. Same.
  - **4th confirmation of BTC momentum lesson** — funding doesn't discriminate breakout quality.
- **Distribution finding (durable)**: Binance clamps funding at +0.01% → positive side has NO tail
  info (can't read euphoria). Only the negative tail (18% neg, 3.1% very neg) has variance, and on
  BTC it's a continuation signal, not reversal.
- **Could still help**: a mean-reverting book (not momentum) might use funding as a regime tag.
  None of the current 4 books qualify. Pipeline retained, usage deferred.

### C2. CFTC Commitment of Traders (COT) — DEFERRED
- **Endpoint**: legacy text files moved/gone; current site is dynamic (curl returns HTML shell).
  Needs a real scraper (Python `requests` + parser) or the bulk CSV archive.
- **Signal**: commercial/non-commercial net positioning. Classic for WTI/gold regime.
- **Barrier**: weekly cadence + scraper + side-feed. Higher effort than funding rate, lower
  payoff for our M1/H1 bar strategies. Defer until a weekly-regime question actually arises.

## D. Concrete next actions (prioritized)

1. ~~**Implement IBS Module C on DX**~~ — DONE, **REJECTED on breakout books** (see D.0 below).
   Next: do NOT pursue IBS on any breakout-entry strategy.
2. If IBS helped DX: port to WTI — N/A (rejected).
3. Do NOT implement Bollinger Squeeze (verified failure).
4. Funding-rate integration: defer unless BTC seasonality stalls.

## D.0 IBS tested on DX — REJECTED (durable lesson, runs 155-156)

Implemented Module C (IBS filter) on the DX candidate, tested BOTH directions:
- **Mean-reversion direction** (block shorts when IBS < 0.7, "short on strength"): 60→2 trades.
  Too restrictive — breakout-short bars close near their LOW by construction.
- **Momentum direction** (block shorts when IBS > 0.3, "block weak breakdowns"): 60→60 trades.
  No-op — ALL 60 DX short entries already have IBS < 0.2 (close in bottom 20% of range).

**The durable lesson:** IBS at the entry bar has **zero variance** on breakout-entry strategies
(breakouts force close near the breakout extreme → IBS ≈ 0 for every signal). With no variance
there is no discriminating power. The QS IBS edge (PF 2.7 on QQQ) relies on the entry bar being
a reversal/pullback bar with varying close-position — it does NOT transplant onto breakdown entries.

**If ever revisited:** IBS would need to be measured on the PRE-breakout bar (the consolidation
bar before the signal), not the breakout bar itself. That's a different design, untested. Until
then: IBS is OFF the table for all 4 breakout/S&R-zone books (BTC, DX, WTI, XAU all use zone
breakout entries → same zero-variance problem).

## E. Source-access notes (so future searches don't re-discover)

- **quantifiedstrategies.com**: fetches cleanly via webfetch (no Cloudflare block). Strategy
  *concepts + backtest numbers* are public; exact *trading rules* are paywalled. For our
  purposes the public concept + canonical thresholds are enough.
- **Binance fapi**: free, no auth, fast. Verified.
- **CFTC**: legacy endpoints dead; needs scraper. Skip for now.
- **r/algotrading**: not attempted this round (prior agent reported network-blocked).
