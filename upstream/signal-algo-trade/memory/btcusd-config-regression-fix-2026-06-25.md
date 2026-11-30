---
title: BTCUSD Config Regression — Root Cause & Fix (2026-06-25)
date_created: 2026-06-25
date_modified: 2026-06-25
tags:
  - btcusd
  - incident
  - config-regression
  - rejected-file
  - h1-restoration
  - root-cause
  - fix
status: fixed-validated
related:
  - "[[deployment-2026-06-23]]"
  - "[[backtest-direction-findings-2026-06-18]]"
  - "[[monthly-3pct-optimization-2026-05-27]]"
  - "[[h1-strategy-starvation-2026-06-02]]"
  - "[[LATEST-SUMMARY]]"
---

# BTCUSD Config Regression — Root Cause & Fix (2026-06-25)

## TL;DR

BTCUSD was bleeding (−$34.86, WR 22.7% over 6/19–6/23) because the **live
strategy was a rejected M1 config**, not the validated H1 config. The rejected
file (`BTCUSD_v2026-06-08-m1-relaxed.pine`) was never removed from
`signal-api/strategy/` after being "rejected" on 6/14, and the promoted H1 file
(`BTCUSD_v2026-05-28-h1.pine`) was **deleted** on 6/23 in a repo-sync that
treated it as "stale". Fixed by restoring the H1 config with corrected params
(validated: N=192, PF=1.24, both directions profitable).

## Root Cause Chain

| Date | Event | Damage |
|---|---|---|
| 2026-05-28 | H1 strategy validated & deployed: N=192, PF=1.20, 17.4%/mo | — (profitable) |
| 2026-06-08 | `BTCUSD_v2026-06-08-m1-relaxed.pine` dropped in `signal-api/strategy/` with NO backtest. Runtime picks alphabetically-last file → silent override | Silent config replacement |
| 2026-06-14 | m1-relaxed files "rejected" & archived to `releases/pine/_rejected/` — but NOT removed from `signal-api/strategy/` or cluster | Cleanup incomplete |
| 2026-06-18 | Full-year backtest on H1 file confirmed profitable (PF=2.47 raw, shorts PF=4.50). Decision: keep both directions | — (correct decision) |
| 2026-06-23 | Deployment synced rejected m1-relaxed files from cluster → repo, DELETED promoted H1 file as "stale pre-6/8", disabled shorts based on N=6 live noise | **Catastrophic**: lost validated config + reversed correct direction decision |
| 6/19–6/25 | Live result: 22 trades, −$34.86, WR 22.7% | Bleeding |

## The Rejected Config vs The Validated Config

| Parameter | Rejected (was live) | Validated (restored) | Damage of rejected |
|---|---|---|---|
| Timeframe | M1 (`TIMEFRAME: M1`) | H1 (`TIMEFRAME: H1`) | 60× more noise bars |
| ConfirmBars | 0 | 3 | No fakeout filter (CB=3 is the breakthrough param) |
| MinBreakout% | 0.02% | 0.10% | Takes micro-noise breakouts |
| MinTP% | 0.05% | 0.70% | 14× too low — micro targets |
| ActivePct | 30% | 30% | (same — but combined with CB=0 it's useless) |
| MinRR | 0.5 | 1.5 | Terrible risk:reward |
| BreakoutMargin | 0.0 | 0.3 | No clearance required |
| Cooldown | 0 | 3 | Re-enters fakeouts immediately |
| Trade Shorts | false (disabled 6/23) | true (both dirs) | Shorts were the profitable side (PF=1.45) |

## Param Correction Discovery

The May 28 campaign table in `strategy-progress.md` recorded CB=1, AP=40, MB=0.15.
A 45-config H1 sweep on 2026-06-25 proved these were **wrong**:

| Config | N | PF | Net | Verdict |
|---|---|---|---|---|
| MB=0.15, CB=1, AP=40 (table's claim) | 249 | 0.89 | −15644 | **LOSS** — table was wrong |
| MB=0.10, CB=3, AP=30 (corrected) | 192 | 1.24 | +25555 | **Matches May 28 campaign N=192, PF=1.20** |
| MB=0.15, CB=3, AP=30 (best PF) | 174 | 1.35 | +34267 | Best PF but fewer trades |

The correct params use **CB=3** (the April 26 breakthrough parameter from
[[BTCUSD-DXUSD-Stalling-Investigation-2026-04-25]]), not CB=1. The campaign
table likely recorded an intermediate test config, not the final deployed one.

## Validation (2026-06-25)

Full-year H1 backtest (2025-06-01 → 2026-06-01, 7276 H1 bars):

| Window | N | WR All | WR L/S | PF All | PF L | PF S | Net All | Net L | Net S | Max DD |
|---|---|---|---|---|---|---|---|---|---|---|
| Full year | 192 | 40.6% | 42/39 | 1.24 | 1.05 | 1.45 | +25555 | +2737 | +22818 | 13366 |

- **Shorts carry the edge** (PF=1.45, Net=+22818) — confirms [[backtest-direction-findings-2026-06-18]] finding
- **Longs marginally profitable** (PF=1.05) — keep both directions
- N=192 matches May 28 campaign exactly

## Files Changed

- `signal-api/strategy/BTCUSD_v2026-05-28-h1.pine` — **restored** with corrected params (MB=0.10, CB=3, AP=30, both dirs, $10 cash comm, slippage=1)
- `signal-api/strategy/BTCUSD_v2026-06-08-m1-relaxed.pine` — **removed** (rejected file that was still live)
- `releases/pine/BTCUSD/v2026-05-28-h1/tradingview-script.pine` — **created** (release copy)
- `signal-api/strategy/README.md` — updated active strategies table

## Same Problem Affects SPX500 and USDINDEX

The 6/23 deployment also deleted `SPX500_v2026-05-11-shorts-only.pine` and
`USDINDEX_v2026-05-28-h1.pine`, replacing them with rejected m1-relaxed files.
These need the same restoration treatment (not done in this session — BTCUSD
was the priority per user request).

## Lessons

1. **"Rejected" means REMOVE from live dir, not just archive.** The 6/14
   "rejection" archived files to `_rejected/` but left them in
   `signal-api/strategy/`. Runtime.go:90 picks alphabetically-last, so the
   rejected file silently won.
2. **Never delete a promoted file as "stale" without checking what replaces it.**
   The 6/23 deployment deleted `BTCUSD_v2026-05-28-h1.pine` and synced the
   rejected m1-relaxed file from the cluster — treating the cluster's running
   config as canonical without verifying it was the promoted config.
3. **A 2-week live sample (N=6) must never override a 1-year backtest.** The
   6/23 short-disable was based on N=6 live noise; the 1-year H1 backtest
   shows shorts are the stronger side (PF=1.45).
4. **Campaign tables can record wrong params.** The May 28 campaign table said
   CB=1, AP=40 — but the actual profitable config uses CB=3, AP=30. Always
   re-validate before deploying.
5. **CB=3 is load-bearing for BTCUSD.** Every profitable H1 config in the sweep
   had CB=3 (or CB=1+AP=60). CB=0 or CB=1+AP≤40 loses. This confirms the April
   26 investigation finding that ConfirmBars=3 is the breakthrough parameter.
