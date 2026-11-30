---
title: "BTCUSD H1 recalibration (2026-07-24) — params are fine; live engine is the real issue"
date_modified: 2026-07-24
tags: [btusd, h1, recalibration, refuted-hypothesis, live-engine-bug, overfit-warning, no-deploy, profitable]
related: [LATEST-SUMMARY, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20, btcusd-config-regression-fix-2026-06-25, deployment-2026-07-20]
---

# BTCUSD H1 recalibration (2026-07-24) — params are fine; live engine is the issue

Follows the param-starvation hypothesis in
[[btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]] ("MinTP=0.70%
too tight at $120k"). Ran the full Stage 1→5 ladder. **The hypothesis is
refuted by backtest.** The params are not the problem.

## The headline that flips the diagnosis

The original config (`BTCUSD_v2026-05-28-h1.pine`, MinTP=0.70%) is
**already profitable and robust in backtest across both years**:

| window | N | WR | PF | Net |
|---|---|---|---|---|
| 2025-03 → 2025-12 (OOS, 10mo) | 198 | 38% | **1.09** | +$10,798 |
| 2026-01 → 2026-07 (7mo) | 121 | 41% | **1.13** | +$6,867 |

MinTP=0.70% is **not** starving the strategy — it generates 121–198
trades per ~7-10mo window. The live "44 breakouts → 0 signals" symptom
is therefore a **live-engine issue** (bar store after compaction = 509 H1
bars; live zone construction / filter chain differs from backtest), not
a parameter problem. **Do NOT chase param changes to fix the live
zero-signal — investigate the live engine instead.**

## What the ladder found (data in `logs/btcusd-h1-stage1-20260724/`, ledger rows `btcusd-h1-recal-20260724-*`)

**Stage 1 smoke (2026-07-06→19, 228 H1 bars):** the live 0-signal did
NOT reproduce — baseline MinTP=0.70 gave 4 trades, MinTP=0.40 gave 5
(PF 0.76). Smoke gate (N≥5, PF≥0.5) passed at MinTP=0.40 — matching the
diagnosis's predicted winner (price-doubling math: 0.40%×$120k=$480 ≈
0.70%×$60k=$420). But the plateau 0.40→0.15 was flat, signalling MinTP
isn't actually binding.

**Stage 4 (2026 Q2 quarter):** MinTP=0.40 base → PF 0.88, N=53 (loses).
MinRR sweep found 2.0 rescues Q2 (PF 1.07).

**Stage 5 OOS (Q1 quarter):** MinRR=2.0 dropped to PF 1.03 (vs
baseline-recal 1.38) → **MinRR=2.0 is Q2-overfit, dropped.**

**Full-2026 decisive grid:**

| config | N | PF | Net |
|---|---|---|---|
| orig (MinTP=0.70) | 121 | 1.13 | +$6,867 |
| A: MinTP=0.40 | 133 | 1.19 | +$10,186 |
| **B: MinTP=0.40 + MinBreak=0.20** | 112 | **1.47** | +$21,598 |
| C: MinTP=0.40 + MinRR=2.0 | 128 | 1.12 | +$7,208 |

B looked like a winner on 2026. **It is not robust.**

**2025 clean OOS (10 months, decisive):**

| config | N | PF | Net |
|---|---|---|---|
| orig (MinTP=0.70) | 198 | **1.09** | +$10,798 |
| B (MinTP=0.40, MB=0.20) | 185 | **1.05** | +$6,181 |

Candidate B is **worse than the original on 2025 OOS** (PF 1.05 vs 1.09,
~half the net). B's 2026 edge (PF 1.47) is 2026-specific overfitting.
**Deploying B would repeat the 6/8 m1-relaxed overfit. Do NOT deploy.**

## Verdict

- **Keep the original config.** MinTP=0.70%, MinBreak=0.10%, MinRR=1.5.
  It is profitable and robust across 2025 + 2026 (PF 1.09–1.13). The
  price-doubling concern was real in theory but does not materialise —
  the %-based TP scales and the H1 zone geometry provides qualifying TPs.
- **The live zero-signal problem is a live-engine bug, not a param bug.**
  Next investigation target: why the live engine (509-bar H1 store) emits
  0 signals while the same config on equivalent backtest data emits
  120+ trades. Suspects: post-compaction bar-store state, live zone
  construction vs rolling-window backtest, the live filter-chain
  confirmation/retest gates on live (sparse) bars.
- **Candidate A (MinTP=0.40 only)** is the only mildly-defensible param
  change (modest 2026 gain 1.13→1.19, price-doubling rationale), but it
  does not fix the live issue and is ~neutral on 2025. Not worth the
  deploy risk vs the original.

## Lessons (do not rediscover)

1. **A live "0 signals" symptom does not imply a param problem.** Always
   backtest the current config before assuming starvation. Here the
   config was profitable all along — the diagnosis's MinTP hypothesis
   was wrong, and chasing it would have produced an overfit deploy.
2. **2025 H1 data must be aggregated from M1** — the canned H1 CSV only
   runs to 2026-04-24. `scripts/aggregate-m1-to-h1.mjs` produces a full
   2025-03 → 2026-07 H1 series (`Bitcoin_vs_US_Dollar_H1_aggregated.csv`).
3. **Any candidate that wins on 2026 must clear 2025 OOS before deploy.**
   The 2025 window is the overfit guardrail for BTC H1.

## Open items

- [ ] Investigate the live-engine zero-signal (real root cause). Compare
      live bar-store zone output vs backtest on the same bars.
- [ ] USDINDEX decision still pending (regime-accept recommended in the
      original diagnosis) — unchanged by this work.
- [x] BTCUSD H1 param recalibration — DONE. Verdict: keep original.
