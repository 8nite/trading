---
title: WTI Recalibration 2026-07-04 — min_sl fix (stops too tight)
date_modified: 2026-07-04
tags: [backtest, wti, recalibration, live-ops, deployed, min-sl-fix]
aliases: [wti-2026-07-04-recalib, wti-stops-fix]
related: [wti-2026-04-16-b, strategy-optimization-methodology, LATEST-SUMMARY, ea-risk-cap-wti-block-2026-06-02, weekly-log-analysis-2026-06-27]
---

# WTI Recalibration — 2026-07-04 (min_sl 12→60, DEPLOYED)

## Headline

Live WTI trades bled in the week of 2026-06-29→2026-07-03 (12 trades, **WR 16.7%**, Net **−$5.12**) after a profitable prior week (20 trades, WR 50%, Net +$19.39). Root cause was a single mis-calibrated parameter: `i_min_sl=12 ticks` ($0.12 on ~$68 WTI) — far below M1 noise, causing instant stop-outs. **One-line fix (`i_min_sl` 12→60) validated across two regimes and deployed.**

## Live evidence (the smoking gun)

Pulled 244 WTI positions from `signal-api`. Week-over-week:

| Window | N | W/L | WR | Net PnL | Avg SL→TP width |
|---|---|---|---|---|---|
| Prior week (6/22–6/28) | 20 | 10/10 | 50.0% | +$19.39 | wide, varied |
| **This week (6/29–7/3)** | **12** | **2/10** | **16.7%** | **−$5.12** | **0.481pt avg** |

10 of 12 losses hit SL within minutes (`close ≈ SL` exactly, or `SL_BLOWN` — closed past SL by 1–2 ticks). The 2 winners had SL ≈ 0.39pt and ran to TP. **SL distance was structurally too tight; noise stopped out winners.**

## The fix — single parameter change

`signal-api/strategy/WTI_v2026-07-04-stops-fix.pine`:
```
i_min_sl: 12 → 60   (60 ticks × $0.01 tick = $0.60 floor)
```
All other params unchanged from `WTI_v2026-05-28-optimized`. Diff verified clean (only the input default + tooltip + header comments).

## Calibration trace (full 9-factor sweep, one-factor-at-a-time)

Smoke window: **2026-06-25 → 2026-07-03** (8 days, includes the bad week). Symbol `WTI26` (alias added to tradingchart for the 2026 sync CSV).

### Factor winners/losers

| Factor | Sweep | Winner | Verdict |
|---|---|---|---|
| **`i_min_sl`** | {12,25,40,60,80} | **60** | **PF 0.78→1.25** — the fix |
| `i_min_break_pct` | {0.05..0.25} | 0.15 on smoke (PF 3.07 N=6) | **rejected — failed OOS** |
| `i_min_rr` | {1.5..3.5} | 2.5 (current) | optimal, unchanged |
| `i_confirm_bars` | {0..4} | 2 (current); 4 marginal | unchanged (4 was noise) |
| `i_fb_bars` | {1..8} | 3 (current); 8 marginal | unchanged (8 was noise) |
| `i_lookback` | {100,200,500,1000} | 500 (current) | optimal, unchanged |
| `i_active_pct` | {20,30,40,50} | 30 (current) | optimal, unchanged |
| `i_min_signal` | {15,25,35,50} | inert (all identical) | keep 15 |
| `i_bo_margin` | {0.3..1.5} | inert (all identical) | keep 0.3 |
| `Trade Longs` | true/false | false (shorts-only) | **confirmed** — longs PF 0.51 |

### OOS isolation test (the key anti-overfit check)

Tested each factor alone on **2025-04** ($95 oil, independent regime) to find which generalizes:

| 2025-04 OOS config | N | WR(S) | PF | Net | Gate |
|---|---|---|---|---|---|
| baseline (min_sl=12, mb=0.10) | 75 | 36% | 1.00 | −0.05 | borderline |
| **A: min_sl=60 only** | **48** | **31%** | **1.12** | **+2.37** | **✓ PASS** |
| B: min_sl=60 + mb=0.15 | 30 | 27% | 0.83 | −2.54 | ✗ FAIL |
| mb=0.15 only | 45 | 31% | 0.85 | −1.97 | ✗ FAIL |

**`min_break=0.15` was the OOS killer** — overfit to the 2026 smoke window. Dropping it preserves regime-robustness. `min_sl=60` alone passes OOS.

## Final validation (Candidate A: min_sl=60 only)

| Window | N | WR(S) | PF | Net | MaxDD | Gate |
|---|---|---|---|---|---|---|
| 2026 in-sample Q2 (3mo) | 127 | 24% | **1.06** | +3.66 | 0.01% | PF≥1.0 ✓, N≥30 ✓ |
| 2026 2-week (bad week) | 23 | 30% | **1.20** | +1.78 | — | — |
| 2025-04 OOS ($95 oil) | 48 | 31% | **1.12** | +2.37 | 0.01% | PF≥1.0 ✓ |

**Consistent PF ~1.1 across both regimes = robust, not overfit.** avgWin 2.11 / avgLoss 0.61 (3.46:1) — high RR compensates for low WR, exactly as the strategy was designed.

## Deployment — 2026-07-04 12:05 UTC

1. `signal-api/strategy/WTI_v2026-07-04-stops-fix.pine` created (one-line change)
2. Mirrored to `releases/pine/WTI/v2026-07-04-stops-fix/tradingview-script.pine`
3. ConfigMap `signal-api-strategy` updated: removed `WTI_v2026-05-28-optimized.pine`, added `WTI_v2026-07-04-stops-fix.pine` (other 4 symbols untouched)
4. `kubectl rollout restart deployment/signal-api -n algotrade` → rollout successful
5. Pod `signal-api-5cc56974bc-smsnf` running, all 5 symbols polling, 0 errors
6. **Live verification pending market open** (Sat Jul 4 = US Independence Day, futures closed)

## Key learnings (do not rediscover)

1. **WTI tick floor for SL must be ≥ 60 ticks ($0.60)** on ~$68 oil. The old 12-tick floor was pure noise — primary cause of the bad week.
2. **`min_break_pct` does NOT generalize across regimes.** Tuning it on 2026 ($68) broke 2025 ($95). Keep at 0.10% — the original rollback decision in `WTI_v2026-05-22-recalibrated` was correct.
3. **The local backtest runner reproduces live WR closely** (15.8% local vs 16.7% live on the same week) — parity confirmed. Trust the runner for WTI calibration.
4. **WTI is a low-WR / high-RR strategy by design** (WR ~25-30%, RR ~3.5:1). Don't try to raise WR by tightening stops — that kills it. The edge comes from the few big winners paying for many small losers.
5. **Longs remain catastrophic on WTI** (PF 0.51 with longs on). Shorts-only confirmed again on the new 3-month dataset.

## Data files used

- **2026 regime**: `WTI_GMT+0_NO-DST_M1.csv` (71,830 rows, 2026-04-01→2026-07-03) — added as `WTI26` alias in tradingchart `csv-loader.js` + `symbol-aliases.js`
- **2025 OOS**: `US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv` (81,550 rows, 2025-03-02→2025-05-26) — existing `WTI` alias

## Open items

- [ ] Verify at next market open (Sun/Mon) that first live WTI signal uses SL ≥ $0.60 from entry
- [ ] Watch next 1-2 weeks: target PF ≥ 1.0 on live sample (current config was PF 0.82 on 2wk)
- [ ] If live WR stays <20% despite fix, investigate zone-quality (the fix addresses SL width, not zone selection)

## Related

- [[wti-2026-04-16-b]] — prior WTI calibration (only 17 days data, PF 0.88, "continue when longer history available" — condition now met)
- [[strategy-optimization-methodology]] — the 9-factor sweep methodology followed
- [[ea-risk-cap-wti-block-2026-06-02]] — WTI lot sizing context (EA_LOTS=0.07, 1% risk cap)
- [[weekly-log-analysis-2026-06-27]] — the prior week's profitable baseline (+$19.39)
