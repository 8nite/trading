---
title: "Vol-target sizing & vol-regime filter — research review 2026-08-02"
date_modified: 2026-08-02
tags: [backtest, btcusd, position-sizing, regime-filter, negative-result, cross-book]
source: "https://github.com/paperswithbacktest/awesome-systematic-trading"
related:
  - "[[backtest-robustness-guide]]"
  - "[[atr-chandelier-trail-g1-g3-verdict-2026-08-02]]"
  - "[[btcusd-h1-recalibration-2026-07-24]]"
---

# Vol-target sizing & vol-regime filter — 2026-08-02

## Why this exists

Reviewed `paperswithbacktest/awesome-systematic-trading` for techniques to improve the 4 live
books (BTCUSD, USDINDEX, WTI, XAUUSD). Two techniques ranked highest for "no new data, applies
now": **vol-target position sizing** (TSMOM / Carver core mechanic) and **vol-regime filtering**
(trend-bleed-in-chop fix). Implemented both as toggleable Pine modules and backtested on BTCUSD.

## The two modules (drop-in Pine, GRP8)

Both OFF by default → byte-identical to baseline. Toggle via input-title-keyed overrides
(see [[backtest-robustness-guide]] §5.4 for the input-title gotcha).

- **Module A — Vol-Target Sizing** (`i_use_vol_target`):
  `qty = clamp(equity × risk% / ATR, i_vt_min_qty, i_vt_max_qty)`. Passed as `qty=` to `strategy.entry`.
- **Module B — Vol-Regime Filter** (`i_use_vol_regime`):
  `vr_z = (ATR - SMA(ATR,N)) / STDEV(ATR,N)`; block entry when `vr_z > i_vr_z_max`.
  Wired into the existing `_exp_ok` chain alongside trend/atr-cap/zone-age.

Source candidate: `releases/pine/BTCUSD/v2026-08-02-voltarget-regime/tradingview-script.pine`
+ `RELEASE.md` (full code + rejection rationale).

## Result on BTCUSD H1: REJECTED (both modules degrade)

Ledger runs 145-148. 1yr window 2025-03-03 → 2026-03-20:

| Config | Trades | WR | Net | PF |
|---|---|---|---|---|
| Baseline (both OFF) | 257 | 39.3% | +19624 | 1.130 |
| Module A (risk=0.5%) | 257 | 39.3% | +9769 | 1.070 |
| Module B (z>2.0) | 249 | 38.1% | +3414 | 1.020 |

April gate: Module B PF 0.32–0.49 across z-sweep (z=0.5/1.0/2.0) — cannot salvage shock month.

## The durable learning (do not lose this)

**BTCUSD's S&R-breakout edge is turbulence-LOVING, not turbulence-hating.**
- The high-vol breakout trades carry the year.
- Vol-target sizing shrinks exactly those → dilutive (Module A).
- Vol-regime filter blocks exactly those → destroys edge (Module B).

The classic trend-following doctrine (Carver / TSMOM) assumes you want to AVOID chop and
STABILIZE across regimes. That holds for **mean-reverting or slow-trend** books. For a
**fast momentum / volatility-breakout** book like BTCUSD H1, the doctrine is backwards.

### THE SIZING THEOREM (generalized, 2026-08-02 — the deepest version)

**For BTCUSD H1 zone-breakout, no linear per-trade sizing rule on ex-ante bar signals improves PF.**

Proof: for `qty_i = signal_i × scale`, `PF = Σ(signal·win)/Σ(signal·loss)` — scale cancels.
So sweeping scale can only scale $, never PF. And BTC's equal-weighted PF (1.130) exceeds the
signal-weighted PF for EVERY signal tested:
- ATR/vol sizing (Module A): weighted PF 1.070
- velocity/body sizing (Module E): weighted PF 1.080, identical across scales 1/2/3/5

The signal-weighted PF being BELOW equal-weighted means each signal is weakly anti-correlated
with trade success (strong-looking breakouts fail slightly more). Confirmed across 5 techniques
(Module A, B, D, E + IBS). **BTC's edge is at its efficient frontier for the current entry+exit
logic.** Only EXIT changes or ENRICHED multi-bar entry signals can move PF — sizing and
single-bar filtering are both dead ends.

Decision rule for future books:
- If the book's edge correlates positively with realized vol → **do NOT vol-target or vol-filter.**
- If the book's edge bleeds in chop (mean-reversion, slow trend) → vol-target + regime-filter help.
- For ANY book: before building a sizer, recall scale-invariance — a sizer can only help if the
  signal is POSITIVELY correlated with per-trade profitability. Test that correlation first.

## BTC exhaustion — the structural theorem (7 experiments, 2026-08-02)

After 7 BTC experiments (Modules A–G + time-exit), BTCUSD H1 zone-breakout is **exhaustively
closed on single-bar and external-state signals**. The unifying structural reason:

**A filter/sizing signal can discriminate ONLY if it measures a property not determined by the
entry mechanic itself.** For zone-breakout, this rules out almost every ex-ante signal:

| Class | Examples | Result | Reason |
|---|---|---|---|
| Entry-bar position | IBS (C), high-proximity (G) | NO-OP | Breakout forces close to extreme → zero variance |
| Entry-bar strength | velocity (E) | FAIL | Anti-correlated (strong breakouts get faded) |
| External regime/sentiment | vol-regime (B), funding (D) | FAIL | Removes profitable momentum trades |
| Linear sizing | ATR (A), velocity (E) | FAIL | Scale-invariant theorem |
| Exit change | time-exit (F) | ARTIFACT | Window-boundary dependent; debunked by shifted-window |

The ONLY theoretically-remaining lever is **consolidation-FORMATION properties** (pre-breakout
ATR/tightness, zone touch-count) — signals measuring the zone's CREATION, not the breakout bar.
These require modifying the zone-detection loop (deeper change, untested, different research mode).

**Lesson for any breakout book:** before sweep-testing a filter, first check whether the signal
has VARIANCE across entries. IBS and high-proximity were doomed to no-op because the breakout
mechanic forces their values — a 5-minute variance check would have saved the sweep time. Add to
pre-flight: "does the candidate signal actually vary across the entry set?"

This is consistent with [[atr-chandelier-trail-g1-g3-verdict-2026-08-02]]: April fails for ALL
configs because April is a regime shift that invalidates the S&R zones themselves — not a
volatility problem a regime gate can fix.

## Roll-forward: TESTED on the other books (2026-08-02, runs 149-154)

Hypothesis confirmed empirically. The doctrine helps chop-bleed books and hurts momentum books.

| Book | Window | Config | N | WR | PF | Verdict |
|---|---|---|---|---|---|---|
| BTCUSD | 1yr | baseline | 257 | 39.3% | 1.130 | reference |
| BTCUSD | 1yr | Module A | 257 | 39.3% | 1.070 | FAIL (dilutive) |
| BTCUSD | 1yr | Module B | 249 | 38.1% | 1.020 | FAIL |
| **DX** | 1yr | baseline | 60 | 55.0% | 1.200 | reference (matches deployment) |
| **DX** | 1yr | Module A | 60 | 55.0% | 1.200 | PF-neutral, $ up via sizing |
| **DX** | 1yr | **Module B** | 54 | 55.6% | **1.270** | **WIN — filtered 6 false breakouts** |
| WTI | 4mo | baseline | 11 | 36.4% | 1.940 | reference (small sample) |
| WTI | 4mo | Module A | 11 | 36.4% | 1.940 | PF-neutral, $ up via sizing |
| WTI | 4mo | Module B | 11 | 36.4% | 1.940 | neutral (z>2.0 never triggered in window) |

**Decision rule (now empirically backed, not just hypothesized):**
- Module B (vol-regime filter): deploy on **DX** (chop-bleed, +0.07 PF). Reject on BTC. Inconclusive on WTI (narrow window, no trigger).
- Module A (vol-target sizing): PF-safe on DX/WTI shorts (pure risk-stabilization, $ grows with equity compounding). Reject on BTC. **Safe to adopt on DX/WTI for cross-book risk parity** — doesn't change PF, just stabilizes risk across regimes.

**Promotion candidate: DX Module B** (`i_use_vol_regime=true, i_vr_z_max=2.0`).
- Used the documented default z=2.0 (NOT a swept param), so not overfit.
- Gate: hold for ~1 mo of new live data, confirm PF ≥ 1.20 maintained before bumping the live
  DX release to `v2026-09-XX-volregime`. Do NOT promote on the same window it was tested on
  (per [[backtest-robustness-guide]] §5.4 — though here the full available year was used, so
  a true holdout requires fresh data).
- Roll-forward to promote: copy `releases/pine/DXUSD/v2026-08-02-voltarget-regime/` → new
  dated release, flip `i_use_vol_regime` default to `true`, deploy via ConfigMap.

**Candidate source files:**
- `releases/pine/DXUSD/v2026-08-02-voltarget-regime/tradingview-script.pine` (RELEASE.md = win)
- `releases/pine/WTI/v2026-08-02-voltarget-regime/tradingview-script.pine` (RELEASE.md = neutral)
- `releases/pine/BTCUSD/v2026-08-02-voltarget-regime/tradingview-script.pine` (RELEASE.md = rejected)

## awesome-systematic-trading — other items worth keeping

Reference for future research (NOT acted on this session):

- **Overnight Seasonality in Bitcoin** (SSRN 4081000, Sharpe 0.89) — validates the existing
  BTC seasonality research (3 dirs from 2026-08-01). Use as published prior.
- **Skewness Effect in Commodities** (SSRN 2671165, Sharpe 0.48) — already backtested on WTI
  (skewness/return-asymmetry dirs). Published Sharpe is the sanity benchmark.
- **52-Week High + Momentum** (George & Hwang SSRN 1787378) — cheap breakout-confirmation prior
  for XAUUSD/BTC: require price within X% of N-bar high before trigger fires. Untested. Candidate.
- **Term Structure / roll-yield for WTI** (SSRN 1127213) — strongest structural WTI edge but
  needs futures roll data (spot CFD feed insufficient). Blocked on data.
- **Dollar Carry for DX** (SSRN 1541230) — would replace static 97-103 dormancy band with
  dynamic carry gate. Needs yield-diff data. Blocked on data.

## Books to read (prioritized)

1. Carver — *Systematic Trading* + *Leveraged Trading* (CFD-on-margin operational layer;
   vol-target sizing, instrument weights, ATR stops). Highest leverage-per-page.
2. Moskowitz/Ooi/Pedersen — *Time Series Momentum* 2012 (free PDF; canonical vol-scaled recipe).

## Deployment hygiene side-note (separate from this research)

This session also fixed an XAUUSD version-drift gap: archived live runtime as
`releases/pine/XAUUSD/v2026-06-19-zone-fix/` (matches `signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine`
sha256 `db03f21e…`). Prior `v2026-05-22-recalibrated` archive held the stale pre-rollback config;
rollback parity now restored. SPX500 cruft key still in `signal-api-strategy` ConfigMap (NOT in
INSTRUMENTS env) — dead weight, user deferred cleanup.
