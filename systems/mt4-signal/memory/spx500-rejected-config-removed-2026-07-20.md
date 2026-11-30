---
title: SPX500 rejected config removed; recalibration plan at live $7,465
date_modified: 2026-07-20
tags: [spx500, rejected-config, recalibration, price-level-mismatch, deployed-cleanup, backtest-plan]
related: [LATEST-SUMMARY, deployment-2026-07-20, weekly-log-analysis-2026-07-20, h1-strategy-starvation-2026-06-02, btcusd-config-regression-fix-2026-06-25, deployment-2026-06-14, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]
---

# SPX500 — rejected config removed; 5-phase recalibration required

## What was done (2026-07-20 ~18:33Z)
- **Cluster ConfigMap** `signal-api-strategy`: removed
  `SPX500_v2026-06-08-m1-session-fix.pine`. The engine now has 4
  active strategies (XAUUSD, BTCUSD, USDINDEX, WTI). No SPX500
  strategy is loaded → no SPX500 signals will be generated.
- **Local repo** `signal-api/strategy/`: removed
  `SPX500_v2026-06-08-m1-session-fix.pine`. Repo now matches cluster
  (one file per active symbol; the rejected file stays in
  `releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/`).
- **No code or image change** — the same `weekly-fixes-20260720` pod
  is running. A `kubectl rollout restart` was triggered to pick up
  the new ConfigMap.

**Note on "not pausing":** SPX500 was producing 0 signals on the
rejected config (5 breakouts → 0 signals in the latest cycle), so
removing it changes nothing in live PnL. The publisher continues
sending SPX500 bars; the engine simply has no strategy to apply.
This is a **cleanup of a known-bad artifact**, not a trading pause.

## Why the rejected config had to go
Per [[btcusd-config-regression-fix-2026-06-25]] §"Same Problem
Affects SPX500 and USDINDEX", the 2026-06-08 batch of 3 relaxed
configurations (BTCUSD, SPX500, USDINDEX) was:
- Not backtested
- Not documented in memory
- Not validated against an optimization cycle
- The author notes on the M1 relaxed variant were "Not recommended
  for routine use"

The 6/14 weekly-fixes deployment moved all 3 to
`releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/` and removed
them from the live ConfigMap. **BTC and USDINDEX were restored on
6/25 and 6/27 respectively to their validated H1 configs.** SPX500
was the only one left on the rejected file — an oversight, fixed
today.

## The 5/11 validated config also doesn't work at $7,465

The pre-rejection validated SPX500 config is
`releases/pine/SPX500/v2026-05-11-shorts-only/tradingview-script.pine`
(shorts-only, LB=200, MinTP=0.60%, MinBreak=0.12%, session
0935-1600 ET). It was validated on **$5,500** (per
[[h1-strategy-starvation-2026-06-02]]). The live price is
**$7,465** (2026-07-20 close).

**Smoke test result (2026-07-20, local runner on 2026-07-06 →
2026-07-19, 12,388 M1 bars):** 0 trades at every MinTP value tried
(0.60, 0.45, 0.30, 0.20, 0.15, 0.10, 0.05). Confirms the
[[h1-strategy-starvation-2026-06-02]] finding: "SPX500 is likely a
different contract from the backtest. Re-running the backtest with
the live price range is required."

At $7,465, MinTP=0.60% = $44.79, MinBreak=0.12% = $8.96. The
validated structure was tuned for $5,500 (MinTP $33, MinBreak $6.60).
The absolute thresholds are ~36% higher in dollar terms but the
*breakout/zone geometry* in M1 bars at $7,465 may be different
proportionally. Restoring the 5/11 file as-is would be a repeat of
the BTC/6/8 mistake (deploying an uncalibrated config).

## The 5-phase recalibration plan (do not skip)

The local runner is the right tool. Data: `USA_500_Index_GMT+0_NO-DST_M1.csv`
(437k rows, 2025-04 → 2026-07-20). Symbol alias: `SPX500` → `USA500`.

### Stage 1 — Smoke (2-week window)
Window: **2026-07-06 → 2026-07-19** (12,388 M1 bars, the most
recent 2 weeks — captures the live $7,465 regime).
Base config = 5/11 file, hold everything constant.
One-factor sweep on `i_min_tp_pct`:
{0.60, 0.50, 0.40, 0.30, 0.25, 0.20, 0.15}
Target: **N ≥ 5 trades, PF ≥ 0.5**. If the loosest setting
(0.15) still gives N<5, the strategy model itself is wrong for
this price level (back to Phase 1 visual calibration in
[[h1-strategy-starvation-2026-06-02]]).

### Stage 2 — Repair loop (max 3 iterations)
For the smoke winner: one-factor sweep on `i_min_break_pct`
{0.05, 0.08, 0.10, 0.12, 0.15} and `i_lookback` {100, 150, 200,
300, 500}. Fix one at a time.

### Stage 3 — Validation (6-week window)
Window: **2026-05-25 → 2026-07-05** (the 6 weeks before the smoke
window — covers the period from 5/28 deploy to recent). Target: PF
stability across regimes (trending + ranging + news-driven).

### Stage 4 — In-sample quarter
Window: **2026 Q2** (2026-04-01 → 2026-06-30) at the locked config.
Target: **PF ≥ 1.0, N ≥ 30**.

### Stage 5 — Out-of-sample
Window: **2025 Q3** (2026-07 → 2026-09 not yet available) or
**2025 Q2** (2025-04 → 2025-06, the tariff-shock regime — already
on disk as `SPX500_2025shock_M1.csv` and `SPX500_2025shockwk_M1.csv`).
OOS PF must hold ≥ 1.0.

### Stage 6 — Generality (optional, recommended)
Run the locked config on XAUUSD M1 (the sister instrument — both
USD-denominated, both trend-friendly in different ways). The XAUUSD
backtest already exists; just re-run with the SPX500-calibrated
defaults to cross-check the framework.

## Deploy gate
**Do NOT deploy any SPX500 config until Stages 1-4 pass.** The
"keep one rejected file deployed because at least it's something"
trap is exactly the pattern that produced the 6/8 regression. A
gap in the active strategies is a known state, not a bug; a
rejected config deployed as a placeholder is a bug.

## Stage 1 result (2026-07-24) — FAIL, model does not transfer to $7,465

Run by the local runner on the prescribed 2-week window (2026-07-06 →
2026-07-19, 12,388 M1 bars). Raw outputs in
`logs/spx500-stage1-20260724/`; 12 rows appended to `backtest-ledger.csv`
(`spx500-stage1-20260724-*`).

**MinTP sweep (base config, shorts-only/retest-on/session-on):** starvation.
Reproduces the 2026-07-20 smoke — 0–1 trades across the full grid
(0.60 → 0.05). Higher MinTP → 0 trades; even 0.05 → 1 trade.

**Gate isolation (cumulative relaxation, MinTP held at 0.05):**
MinBreak is the binding gate. MinBreak=0.12% = $8.96 at $7,465 and kills
~every breakout (1 trade). Dropping to 0 → 80 trades but PF 0.03 (pure
noise). Retest/session/longs relaxations add trades, never quality — every
fully-relaxed combo is net-negative (PF ≤ 0.06).

**MinBreak curve (MinTP=0.05, base config):**

| MinBreak % | pts @$7,465 | N | WR | PF | Net |
|---|---|---|---|---|---|
| 0.03 | 2.2 | 26 | 31% | 0.18 | −152 |
| 0.04 | 3.0 | 18 | 22% | 0.14 | −112 |
| 0.05 | 3.7 | 11 | 36% | **0.25** | −53 |
| 0.06 | 4.5 | 5 | 40% | 0.23 | −26 |
| 0.07 | 5.2 | 4 | 25% | 0.17 | −17 |
| 0.08 | 6.0 | 2 | 50% | — | +2.4 |

No MinBreak value meets the Stage-1 gate (N≥5 **and** PF≥0.5). The N≥5
zone peaks at PF 0.25; the PF-ok zone has N≤2 (statistically void).
WR sits in the design band (25–40%) but **risk:reward is inverted** —
losers outweigh winners. That is the signature of mis-scaled breakout/zone
geometry at the new price, exactly the "different contract" hypothesis
from [[h1-strategy-starvation-2026-06-02]].

**Verdict:** the 5/11 shorts-only model does not transfer to the $7,465
regime. Further parameter sweeping (Stage 2 lookback/grid) will not flip
PF from 0.25 to ≥0.5 — the failure is broad, not a narrow miss. Per the
deploy gate: **SPX500 stays offline. Do NOT deploy any 5/11-derived config.**

**Recommended next step (replaces Stage 2–5 of the old plan):** Phase-1
visual recalibration — re-derive zone/bucket geometry and breakout
thresholds from current-price M1 structure (~$7,400), not by sweeping the
$5,500-tuned params. The absolute-dollar thresholds shifted ~36% but the
M1 bar geometry shifted proportionally differently, so a fresh
visual/zone study is required before any new config is backtested.

## Open items
- [x] Run Stage 1 (MinTP + MinBreak sweep on 2-week). **Result: FAIL.**
      Model does not transfer to $7,465; WR ok but R:R inverted across
      the whole MinBreak curve.
- [ ] Phase-1 visual recalibration at $7,465 (re-derive zone geometry
      from current M1 structure). Supersedes old Stages 2–5 — sweeping
      the $5,500 params is proven not to work.
- [ ] Update `LATEST-SUMMARY` when a new geometry is locked + deployed.
