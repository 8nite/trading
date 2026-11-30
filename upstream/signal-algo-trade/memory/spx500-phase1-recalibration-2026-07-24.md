---
title: "SPX500 Phase-1 recalibration — root cause; concept retires at $7,465"
date_modified: 2026-07-24
tags: [spx500, phase-1, visual-recalibration, root-cause, tp-too-close, geometry-mismatch, concept-retired, no-deploy]
related: [LATEST-SUMMARY, spx500-rejected-config-removed-2026-07-20, h1-strategy-starvation-2026-06-02, deployment-2026-07-20]
---

# SPX500 Phase-1 recalibration (2026-07-24) — root cause found; concept retires

Follows [[spx500-rejected-config-removed-2026-07-20]] Stage-1 FAIL. This
note is the Phase-1 "visual" (instrumented) recalibration: why the model
starves, whether any geometry rescues it, and the verdict.

## Method

Instrumented the live pine interpreter run with debug logging ON
(`scripts/spx500-phase1-analyze.mjs`) to capture the per-bar decision
trace, then tallied every signal-decision gate. Compared the $7,465
regime (2026-07-06 → 07-19, 12,388 bars) against the $5,500 validation
regime (2025-05-01 → 05-15, 13,345 bars). Raw logs in
`logs/spx500-stage1-20260724/debug-*.txt`.

## Root cause of starvation: the `tp_too_close` gate (scale-mismatched MinTP)

Decision funnel at $7,465, base 5/11 config:

| Stage | Count | Gate |
|---|---|---|
| ZONE_TOUCHED_NOBREAK | 11,842 | price near zone, no break |
| SKIP_dist_too_small | 3,559 | broke zone but <MinBreak 0.12% (8.96 pts) |
| BREAKOUT | 7 | passed MinBreak + consol |
| RETEST chain | 6 | 1 cancelled, 3 pending-cleared overnight |
| TRIGGER | 3 | reached final gate |
| **killed by tp_too_close** | **3 / 3** | ← everything dies here |

`tp_too_close` (pine line ~673): `min_move = close * MinTP% / 100`.
At $7,465, MinTP=0.60% → **44.8 pts** floor. But the M1 geometry produces
~4-pt SL risk → TP candidate (1.5× risk via `i_min_rr`) ≈ 6 pts. 6 ≪ 44.8
→ every candidate is rejected. MinBreak (8.96 pts) has the same disease
(it filters 3,559 real breakouts that are 0–2 pts past the zone).

## Geometry contrast ($5,500 vs $7,465)

| Regime | avg SL risk (pts) | TRIGGER | pass tp_too_close |
|---|---|---|---|
| $5,500 (2025-05) | 15.25 | 7 | 2 (marginal) |
| $7,465 (2026-07) | 4.18 | 3 | 0 |

Zones are ~3.7× narrower at $7,465. The 5/11 config only *barely* worked
at its validation price (2 triggers/2 wks passing). It is not a
"worked at $5,500, broke at $7,465" story — it was marginal throughout.

## Verdict: parameter recalibration CANNOT rescue it

Exhausted all four parameter axes on the 2-week $7,465 window:

| Axis | Best result at N≥5 | PF |
|---|---|---|
| MinTP (0.60→0.05%) | starvation → 1 trade | — |
| MinBreak curve (0.03→0.10%) | best @0.05%, N=11 | **0.25** |
| relaxation (retest/session/dirs) | all combos | ≤ 0.06 |
| lookback / geometry (300/500/1500) | 0 trades, or N=2 | 0 |

Even when trades fire (gates relaxed), PF peaks at **0.25** — realized
R:R is inverted (winners cut short by false-breakout/reversal exits,
losers full). Target R:R=1.5 by construction, but realized ≪1.0. The
M1 zone-breakout concept does not capture enough trend in this regime;
breakouts reverse more than they run.

## What does NOT work (do not re-try)

- Sweeping MinTP / MinBreak / lookback on the 5/11 pine — proven across
  all values above; best PF 0.25.
- Restoring the rejected `v2026-06-08` config — it produced the +$78 live
  (19 trades, PF 2.07) in June but then halted (5 breakouts → 0 signals);
  small-sample, not a durable edge.
- Trend-bias filter — July 2026 is a bull grind; shorts-only + trend
  filter → ~0 trades. Wrong regime for it.

## Real options if SPX500 is to return (none are parameter sweeps)

1. **Concept redesign — fix the exit.** The core failure is realized R:R
   inversion: the fixed opposite-zone TP cuts winners. A trailing exit
   (let winners run) or ATR-based TP is required. This is a pine code
   change + full revalidation, not a sweep.
2. **Change timeframe.** M1 zone breakouts are noise-dominated here; H1
   consolidations are more meaningful. (Note: H1 has its own starvation
   issue — see [[btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]];
   any H1 SPX500 work must clear that first.)
3. **Leave offline; silence the collector.** Remove the SPX500 chart /
   collector EA from the broker terminal to stop the 400 "no strategy
   configured" spam. The dashboard already treats SPX500-stale as info.

## Deploy gate (unchanged)

**Do NOT deploy any SPX500 config derived from the 5/11 pine.** The
evidence is conclusive across all parameter axes. SPX500 stays offline
until either a new exit mechanism is built+validated (option 1) or an H1
structure is calibrated (option 2).

## Priority call

Lower priority than the BTCUSD H1 MinTP sweep (validated structure,
known fix — MinTP set at $60k, now $120k; item #4 in LATEST-SUMMARY).
Recommend allocating the next backtest cycle there rather than to SPX500
concept redesign.
