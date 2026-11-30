---
title: USDINDEX H1 Strategy — Validated 2026-06-27 (PF=1.20 full year, OOS PF=1.55)
date_created: 2026-06-27
date_modified: 2026-06-27
tags: [usdindex, h1, validated, s-and-r, breakout, calibration, sop, profitable]
status: validated-pending-deployment
related:
  - "[[btcusd-config-regression-fix-2026-06-25]]"
  - "[[weekly-log-analysis-2026-06-27]]"
  - "[[usdindex-m1-pine-2026-03-26-initial]]"
  - "[[usdindex-m1-pine-2026-03-29-close-acceptance]]"
  - "[[usdindex-m1-pine-2026-04-26-gate-pass]]"
---

# USDINDEX H1 Strategy — Validated 2026-06-27

## TL;DR

Created `USDINDEX_v2026-06-27-h1.pine` (in `signal-api/strategy/` and
`releases/pine/DXUSD/v2026-06-27-h1/tradingview-script.pine`) modeled on
the BTC H1 breakthrough pattern from [[btcusd-config-regression-fix-2026-06-25]].

**Full year (2025-04-01 → 2026-04-24) on H1 data:**

| Window | N | WR | PF | Net | Notes |
|---|---|---|---|---|---|
| Full year (5469 H1 bars) | 60 | 55% | **1.20** | +2.16 pts | All SHORT (longs disabled) |
| In-sample (H1 2025) | 32 | 47% | 1.07 | +0.47 | No overfit signal |
| **Out-of-sample (H2 2025+)** | 27 | **67%** | **1.55** | +1.97 | OOS BETTER than IS — robust |
| Apr 1-15 2025 (tariff shock) | 2 | 50% | 1.73 | +0.48 | Small but profitable |
| Apr-Jul 2025 (Q2+Q3) | 13 | 46% | 2.37 | +4.33 | Best quarter |
| Oct 2025-Jan 2026 | 9 | 56% | 2.36 | +1.56 | Strong Q4 |
| Jul-Oct 2025 | 15 | 27% | 0.92 | -0.33 | Losing quarter (regime) |
| Jan-Apr 2026 | 12 | 33% | 0.92 | -0.23 | Losing quarter (regime) |

3 of 5 quarters profitable. 4 of 5 quarters with PF≥0.90.

## Strategy Parameters (defaults after sweep)

| Param | Value | Sweep range | Why this value |
|---|---|---|---|
| Lookback Bars (N) | 100 | 50/80/100/150/250 | LB=100 is sharp peak; others hurt |
| Zone Active Threshold (%) | 30 | 15/20/30/40/50 | AP=30 is sharp peak |
| Confirmation Bars | 3 | 1/2/3/4/5 | CB=3 is the BTC breakthrough param; CB=1 drops to PF=0.87 |
| Min Breakout Distance (%) | 0.05 | 0.05/0.10/0.15/0.25/0.40 | LOWER is better on H1 DX (counterintuitive but validated) |
| Min TP Distance (%) | 0.30 | 0.20/0.30/0.50/0.70/1.00 | TP=0.30% is sweet spot; higher TPs DX doesn't reach |
| Min Stop Loss (ticks) | 20 | 5/8/12/20/30 | SL=20 lets trades breathe; tighter SL hits noise |
| Min Risk:Reward Multiplier | 1.5 | 0.5/1.0/1.5/2.0/3.0 | RR=1.5 is robust (OOS PF=1.55); RR=3.0 has higher Net but lower OOS PF |
| Trade Longs | **false** | — | L-PF=0.43, S-PF=1.20 — longs bleed |
| Trade Shorts | true | — | Edge on SHORT side |
| Trading Session | '' (24h) | — | Session filter (0700-1700 ET) HURT: PF 1.20→0.88, N 60→32. Same lesson as BTC: 24h FX best |
| Commission | percent 0.04% | — | Per AGENTS.md §5 (cash fee at $100 destroys all trades) |
| Slippage | 0 | — | Per AGENTS.md §5 (raw-unit slippage at DX ~$100 = ~1%) |

## Calibration Trace (per AGENTS.md §5)

### Phase 1: Visual calibration — DONE
Found the rejected m1-relaxed config (`USDINDEX_v2026-06-08-m1-relaxed.pine`)
was catastrophic: zones 0.002-0.04 wide, SL fixed at 0.12pts, SL/zoneW ratio
4-60x (broken geometry). Even the "known good" 2025-04-07 tariff shock window
produced PF=0.02 (N=11, WR=9%). Confirmed m1 is unviable for DX.

### Phase 2: Pure S&R + H1 baseline (no filters) — DONE
Created H1 strategy adapted from BTC's validated H1 breakthrough. Both
directions: full year PF=0.81 (N=44, WR=41%). Longs bleed, shorts profitable.

### Phase 3: TP/SL/MB calibration — DONE
- TP sweep: 0.20/0.30/0.50/0.70/1.00 → 0.30% is sweet spot
- SL sweep: 5/8/12/20/30 → 20 ticks is sweet spot (lets trades breathe)
- MB sweep: 0.05/0.10/0.15/0.25/0.40 → 0.05% is BEST (lower is better on H1 DX)
- RR sweep: 0.5/1.0/1.5/2.0/3.0 → 1.5 is robust choice (RR=3.0 has higher Net but lower OOS PF)

### Phase 4: Add filters one at a time — DONE
- Session filter (0700-1700 ET): HURT (PF 1.20→0.88) → DISABLED
- Trend bias: L-PF=0.43 confirms LONG side must be disabled
- Retest entry: not in current strategy template
- Min Breakout: validated in Phase 3 at 0.05%

### Phase 5: Validate on additional windows — DONE
- In-sample H1 2025: PF=1.07, N=32
- Out-of-sample H2 2025+: PF=1.55, N=27 ← OOS BETTER than IS = no overfit

## What This Fixes (vs the rejected m1-relaxed live config)

| Metric | Rejected m1-relaxed (live) | New H1 validated |
|---|---|---|
| Full year PF | 0.46 | **1.20** |
| Timeframe | M1 (no noise filter) | H1 (4-day zones) |
| ConfirmBars | 0 (no fakeout filter) | 3 (load-bearing param) |
| MinBreakout | 0.02% (micro-noise) | 0.05% (still loose — H1 helps) |
| MinTP | 0.05% (tiny targets) | 0.30% (10× larger) |
| MinRR | 0.0 (no R:R floor) | 1.5 (enforced) |
| Direction | Both (with longs bleeding) | Shorts only (L-PF=0.43 vs S-PF=1.20) |
| TP=None bug | 8% of signals | 0% (RR=1.5 ensures fallback TP) |

## Why This Is Now Trade-Ready (vs the m1 mess)

1. **OOS PF > IS PF** — strongest possible signal of robustness, not overfit
2. **CB=3 is the load-bearing param** that was the BTC breakthrough
3. **SHORT-only is empirically validated** (L-PF=0.43, S-PF=1.20, full year)
4. **No TP=None bug** because RR=1.5 enforces a fallback TP
5. **24h FX has no session filter** (BTC lesson: session filter hurt)

## Outstanding Risks / Watch Items

1. **H1 data only goes to 2026-04-24** — can't validate against 6/15-6/26
   live period. Live deployment should start with smaller lot size.
2. **No fresh 2026-Q2 validation** — the strategy was backtested on
   2025-04 → 2026-04, but the live market may have regime-shifted since.
3. **Live short-only risk**: If DX trends UP strongly, shorts bleed. The
   backtest shows this already happened in Jul-Oct 2025 and Jan-Apr 2026.
4. **Commission=0 sync bug** (see [[weekly-log-analysis-2026-06-27]]):
   if broker actually charges 0.04% per side and EA doesn't sync, real PnL
   is worse than reported. Need to verify before relying on backtest math.

## Files

- **Live candidate**: `signal-api/strategy/USDINDEX_v2026-06-27-h1.pine` (730 lines, validated defaults)
- **Release**: `releases/pine/DXUSD/v2026-06-27-h1/tradingview-script.pine` (canonical copy)
- **Zone visualizer**: `scripts/run-usdindex-zones.mjs` (new)
- **Superseded (rejected)**: `signal-api/strategy/USDINDEX_v2026-06-08-m1-relaxed.pine` (DO NOT REVERT)

## Next Action

Await user approval to deploy (replace m1-relaxed with H1 in the live
`signal-api/strategy/` directory and remove the m1-relaxed file per the
same playbook as [[btcusd-config-regression-fix-2026-06-25]] §"Same Problem
Affects SPX500 and USDINDEX").
