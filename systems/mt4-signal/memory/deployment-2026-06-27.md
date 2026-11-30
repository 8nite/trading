---
title: Deployment 2026-06-27 — USDINDEX H1 strategy (validated PF=1.20)
date_modified: 2026-06-27
tags: [deployment, usdindex, h1, configmap, strategy-fix, validated]
status: deployed-verified
related:
  - "[[btcusd-config-regression-fix-2026-06-25]]"
  - "[[usdindex-h1-validated-2026-06-27]]"
  - "[[weekly-log-analysis-2026-06-27]]"
  - "[[LATEST-SUMMARY]]"
  - "[[deployment-2026-06-23]]"
---

# Deployment 2026-06-27 — USDINDEX H1 strategy

## What changed

USDINDEX was running a rejected M1-relaxed config (`USDINDEX_v2026-06-08-m1-relaxed.pine`)
that produced 8% TP=None signals (instant losses) and 33% WR on full-year backtest.
Replaced with the validated H1 strategy (`USDINDEX_v2026-06-27-h1.pine`) following
the same playbook as [[btcusd-config-regression-fix-2026-06-25]].

## The fix (strategy defaults)

| Param | Old (rejected m1-relaxed) | New (validated H1) | Rationale |
|---|---|---|---|
| Timeframe | M1 | **H1** | BTC playbook: H1 eliminates M1 noise. 60× more bars per cycle on M1 = 60× more false breakouts. |
| Confirmation Bars | 0 | **3** | CB=3 is the BTC breakthrough param. Filters fakeouts. |
| Min Breakout Distance | 0.02% | **0.05%** | Validated optimum (sweep 0.05/0.10/0.15/0.25/0.40). |
| Min TP Distance | 0.05% | **0.30%** | 14× larger — DX doesn't reach higher reliably. |
| Min RR | 0.0 | **1.5** | Enforced R:R floor. Also fixes TP=None bug (fallback TP). |
| Min SL | 12 ticks | **20 ticks** | Looser SL lets trades breathe through noise. |
| Lookback | 300 | **100** | Matches BTC H1. |
| ActivePct | 15% | **30%** | Matches BTC H1. |
| Trade Longs | true | **false** | Full-year L-PF=0.43 vs S-PF=1.20. Longs bleed. |
| Trade Shorts | true | true | (unchanged) |
| Session | 24h | 24h | Session filter (0700-1700 ET) HURT in sweep. |
| Commission | percent 0.04% | percent 0.04% | (unchanged) |
| Slippage | 0 | 0 | (unchanged) |

## Validation (before deploy)

Full year (2025-04-01 → 2026-04-24) on H1 data:

| Window | N | WR | PF | Net | Notes |
|---|---|---|---|---|---|
| Full year (5469 H1 bars) | 60 | 55% | **1.20** | +2.16 pts | All SHORT |
| In-sample (H1 2025) | 32 | 47% | 1.07 | +0.47 | No overfit |
| **Out-of-sample (H2 2025+)** | 27 | **67%** | **1.55** | +1.97 | OOS BETTER than IS |
| Apr 1-15 2025 (tariff shock) | 2 | 50% | 1.73 | +0.48 | Small but profitable |

Comparison vs rejected m1-relaxed (current live pre-deploy):
- Rejected: full year PF=0.46
- New H1: full year PF=1.20
- Improvement: 2.6× PF

See [[usdindex-h1-validated-2026-06-27]] for full sweep table.

## Deploy steps executed (1)

Followed the same playbook as [[deployment-2026-06-23]]:

1. **Saved old configmap** as `/tmp/old-configmap.json` (5 files, 471KB)
2. **Built new configmap** with:
   - Removed: `USDINDEX_v2026-06-08-m1-relaxed.pine`
   - Added: `USDINDEX_v2026-06-27-h1.pine` (37,968 bytes)
   - Other 4 files unchanged
3. **Applied**: `kubectl apply -f /tmp/new-configmap.yaml`
   - Result: `configmap/signal-api-strategy configured`
   - Total data: 223.7 KB (under 1MB ConfigMap limit)
4. **Rolled out**: `kubectl rollout restart deployment/signal-api -n algotrade`
   - Result: `deployment.apps/signal-api restarted` → `successfully rolled out`
5. **Verified runtime loaded H1**:
   - Scan summary showed: `trade_longs: false, trade_shorts: true, lookback: 100`
   - zones=20, breakouts=9 per scan (vs 12 zones, 5 breakouts on m1-relaxed)
   - No "duplicate file" warning
6. **Removed local file** `signal-api/strategy/USDINDEX_v2026-06-08-m1-relaxed.pine`
   to mirror cluster state
7. **Updated** `signal-api/strategy/README.md` with new active strategy table

## Post-deploy verification

```
Pod: signal-api-f7c69b4cd-db7jc (Running, 0 restarts, age 1m)
ConfigMap: 5 files, USDINDEX_v2026-06-27-h1.pine is the only USDINDEX file
Scan summary (USDINDEX/sr-breakout-v1): longs=False, shorts=True, LB=100
  zones=20, breakouts=9, signals=1 per cycle (vs m1-relaxed: 12/5/1)
Healthz: collector + executor healthy, 5 instruments loaded
EA polling: all 5 symbols every 5s, no errors
```

## Same root cause as BTC fix (preventive note)

This is the SAME class of bug fixed 6/25 for BTC: a rejected m1-relaxed
file was the live config, while a validated H1 file had been "rejected"
in a 6/14 cleanup that archived but didn't remove. The 6/23 deploy
synced the rejected file to the cluster as canonical.

**Remaining open: SPX500 is in the same class.** Per
[[btcusd-config-regression-fix-2026-06-25]] §"Same Problem Affects SPX500
and USDINDEX":
> "The 6/23 deployment also deleted `SPX500_v2026-05-11-shorts-only.pine` and
> `USDINDEX_v2026-05-28-h1.pine`, replacing them with rejected m1-relaxed files.
> These need the same restoration treatment (not done in this session — BTCUSD
> was the priority per user request)."

USDINDEX now done. SPX500 still running the rejected m1-session-fix file.
SPX500 weekly PnL: +$2.63 (small sample). To validate SPX500 properly, would
need:
- Locate or reconstruct the pre-6/23 `SPX500_v2026-05-11-shorts-only.pine`
- Run the same 5-phase calibration against XAUUSD-style data
- Deploy when PF≥1.0 over 1-year backtest

Defer to next session — current focus was USDINDEX.

## What NOT to do

- Do NOT delete `USDINDEX_v2026-06-27-h1.pine` as "stale" without checking
  what replaces it (this is the lesson from the 6/23 incident).
- Do NOT re-add `USDINDEX_v2026-06-08-m1-relaxed.pine` without backtest
  evidence (rejected for PF=0.46 full year, 8% TP=None bug).
- Do NOT enable longs without re-validating: L-PF=0.43 is a 1-year
  backtest result, not noise.
- Do NOT change TP=0.30%, SL=20, RR=1.5, MB=0.05% without re-running
  the 5-phase calibration — these are validated optima.

## Outstanding risks

1. **H1 data only goes to 2026-04-24** — live deployment starts on a regime
   we couldn't backtest. Watch for divergence in first 1-2 weeks.
2. **No fresh 2026-Q2 validation** — the strategy was backtested on
   2025-04 → 2026-04, but the live market may have regime-shifted.
3. **Live short-only risk**: If DX trends UP strongly, shorts bleed.
   Backtest shows this already happened in Jul-Oct 2025 and Jan-Apr 2026.
4. **Commission=0 sync bug** (see [[weekly-log-analysis-2026-06-27]]):
   if broker actually charges and EA doesn't sync, real PnL is worse
   than reported. Need to verify before relying on backtest math.
5. **5-min signal TTL + 24h FX**: signals expire before EA can pick them
   up if EA ever goes offline. Long-term fix: increase TTL or add
   retry-on-offline (engineering effort).
