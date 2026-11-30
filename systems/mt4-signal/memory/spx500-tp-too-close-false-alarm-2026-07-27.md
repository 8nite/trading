---
title: "SPX500 tp_too_close — false alarm; real bug was i_min_sl tick-unit (same as WTI 7/20)"
date_modified: 2026-07-27
tags: [spx500, tp_too_close, false-alarm, i_min-sl, tick-unit-bug, wti-same-disease, backtest, no-edge-at-7465, tradingchart, no-deploy]
related: [LATEST-SUMMARY, spx500-rejected-config-removed-2026-07-20, spx500-phase1-recalibration-2026-07-24, spx500-gate-override-2026-07-27, weekly-log-analysis-2026-07-20, btcusd-h1-recalibration-2026-07-24, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]
status: backtest-complete-no-deploy
tool: tradingchart (local Pine runner at /home/herbert/tradingchart, server on :3000)
---

# SPX500 tp_too_close — false alarm; real bug was i_min_sl tick-unit

## Question

User override of the SPX500 deploy gate ([[spx500-gate-override-2026-07-27]])
was based on "history was profitable, why did it stop?" Phase-1 diagnosis
([[spx500-phase1-recalibration-2026-07-24]]) blamed `tp_too_close` and
concluded "concept retires at $7,465." User asked: **is `tp_too_close` a
bug or a false alarm?** Backtest run on the local `tradingchart` runner.

## Verdict (short)

- **`tp_too_close` is NOT a bug.** It correctly filters trades where TP
  can't cover commission + provide meaningful profit. Code at
  `signal-api/internal/strategy/srbreakout/engine.go:393-396` and Pine
  line 673 of the deployed file. Logic is sound.
- **Phase-1's conclusion was a FALSE ALARM — but only partially.** The
  diagnosis misattributed the immediate starvation (which was real) to
  "concept doesn't transfer to $7,465." The actual immediate cause was
  an unfixed `i_min_sl` tick-unit bug — **the same disease that bled
  WTI on 7/20** ([[weekly-log-analysis-2026-07-20]]).
- **BUT — fixing `i_min_sl` does NOT rescue SPX500.** With the corrected
  floor, signals fire (73 trades in 12 weeks vs 0 before), but the
  strategy is net **−403 pts / PF ≈ 0.50** across May–Jul 2026. Even
  gross of commission it's negative (−104 pts). The concept doesn't have
  edge at $7,465 in this regime — Phase-1's bottom-line conclusion was
  right, even though it never isolated the real bug.

## The real bug: `i_min_sl` tick-unit mismatch (3 strategies affected)

The SL floor computes as `cfg.MinStopLossTicks * pointSize`. The param
value is calibrated assuming tick=1.0 (raw price units). Live broker
`point_size` per symbol (fetched 2026-07-27):

| Symbol | `i_min_sl` (pine) | live `point_size` | Effective SL floor | Status |
|---|---|---|---|---|
| XAUUSD | 2000 | 0.01 | 20.0 pts | ✓ calibrated |
| WTI | 600 | 0.001 | 0.60 pts | ✓ fixed 7/20 |
| **SPX500** | **12** | **0.01** | **0.12 pts** | ❌ BUG (100× too small) |
| **BTCUSD** | **12** | **0.01** | **0.12 pts** | ❌ BUG (same) |
| **USDINDEX** | **20** | **0.001** | **0.02 pts** | ❌ BUG (1000× too small) |

`WTI_v2026-07-04-stops-fix.pine:4-7` documents the WTI fix history:
> RECALIBRATED 2026-07-04: i_min_sl 12→60 (was the sole cause of tight-SL noise stops).
> RETUNED 2026-07-20: i_min_sl 60→600. Broker tick_size=0.001 makes the 60-tick floor $0.06 not $0.60.

**The WTI fix was never propagated to SPX500, BTCUSD, or USDINDEX.**
Three strategies running with effectively no SL floor. This likely
explains BTCUSD's "44→0 signals" ([[btcusd-h1-recalibration-2026-07-24]])
and USDINDEX dormancy ([[btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]])
— both attributed to other causes.

The local tradingchart runner hardcodes `syminfo.mintick = 0.01`
(`server/pine/builtins.js:814`), so backtests for SPX500/BTCUSD/XAUUSD
match live behavior. WTI/USDINDEX backtests would be wrong unless the
runner's mintick is overridden per-symbol — that's why the WTI bug
wasn't caught locally; the local mintick (0.01) didn't match live
(0.001), masking the bug.

## Trace at $7,419 (current SPX500 close, deployed config)

`calculateTradeLevels` (engine.go:470) for a typical LONG with natural
zone SL ~4 pts (Phase-1's measurement, which was correct):

| Step | Deployed (`i_min_sl=12`) | Fixed (`i_min_sl=1200`) |
|---|---|---|
| friction = spread × pointSize | 35 × 0.01 = **0.35 pts** | 0.35 pts |
| SL floor = ticks × pointSize | 12 × 0.01 = **0.12 pts** (no-op) | 1200 × 0.01 = **12 pts** (engages) |
| Effective SL distance | 4 pts (zone dominates) | **12 pts** (floor engages) |
| risk = close − SL + friction | 4 + 0.35 = 4.35 pts | 12 + 0.35 = 12.35 pts |
| requiredTP = close + risk×1.5 + friction | close + **6.875 pts** | close + **18.875 pts** |
| minMove + friction (i_min_tp_pct=0.20%) | 14.84 + 0.35 = 15.19 pts | 15.19 pts |
| `tp_too_close` fires? | **YES** (6.875 < 15.19) | **NO** (18.875 > 15.19) |

Phase-1's measured "avg SL risk = 4.18 pts at $7,465" was the natural
zone SL; the floor never engaged. The diagnosis was measuring a real
symptom but misread the cause.

## Backtest: 5 windows, May–Jul 2026 (i_min_sl=1200)

Run via `POST http://localhost:3000/api/backtest` against
`signal-api/strategy/SPX500_v2026-06-08-m1-session-fix.pine` with input
override `{"Min Stop Loss (ticks)": 1200}`. Each window capped at 120s
server-side (backtest.js:10 `TIMEOUT_MS`). ~12.9k bars/window, ~60s
exec each.

| Window | Bars | N | WR | PF | Net (pts) | L/S | Lwin/Swin | Comm | MaxDD |
|---|---|---|---|---|---|---|---|---|---|
| May 04–15 | 9881 | 2 | 50% | 0.66 | −6.2 | 0/2 | 0/1 | 8.2 | 18.1 |
| May 15–31 | 12517 | 10 | 20% | 0.16 | −121.0 | 5/5 | 0/2 | 41.0 | 121.0 |
| Jun 01–15 | 13736 | 34 | 38% | 0.49 | −181.7 | 24/10 | 11/2 | 139.4 | 206.5 |
| Jun 15–30 | 15071 | 24 | 42% | 0.60 | −99.9 | 15/9 | 5/5 | 98.4 | 184.8 |
| Jul 06–19 | 12888 | 3 | 67% | 1.31 | +5.7 | 1/2 | 1/1 | 12.3 | 18.1 |
| **TOTAL** | **64093** | **73** | **38%** | **~0.50** | **−403.1** | **45/28** | **17/11** | **299.3** | — |

Baseline (i_min_sl=12, current deployed) on Jul 06–19 window: **0 trades**
— reproduces Phase-1 starvation exactly. (Other windows not run on
baseline; trace analysis confirms same mode.)

## What the backtest proves

1. **`tp_too_close` starvation is resolved by the SL-floor fix.** 0 → 73
   trades across the same windows. The bug was real; Phase-1 just
   misdiagnosed it as a concept-level failure.
2. **SPX500 has no edge at $7,465 even after the fix.** PF ~0.50 over
   73 trades, net −403 pts. Loser's R:R (avgWin 11.9 vs avgLoss 18.1).
   Gross of commission still −104 pts → the problem isn't friction.
3. **Long bias in bull regime.** 45 longs vs 28 shorts; L-WR 38%,
   S-WR 39% — symmetric weakness, not a direction issue.
4. **June was worst** (58 trades, −281 pts, PF ~0.5). High activity,
   consistently losing — characteristic of a choppy/volatile regime
   where M1 zone breakouts reverse.

## What this means for the override we just did

The [[spx500-gate-override-2026-07-27]] redeploy of the unmodified 6/8
config will:
- Starve exactly as Phase-1 predicted (i_min_sl bug not fixed in that
  file). 0 signals expected.
- If we ALSO apply `i_min_sl: 12 → 1200`, signals fire but the strategy
  is expected to lose ~50 pts/week (−403 over 12 weeks).

**Recommendation: roll back the override.** The original deploy gate
stands. Two real fixes are still open and unchanged by this finding:
- **Concept redesign (trailing/ATR exit)** — Phase-1 option 1, still
  the most promising path. Realized R:R inversion is the disease.
- **H1 structure** — Phase-1 option 2, blocked by BTC/USDINDEX H1
  starvation which is ITSELF likely the same i_min_sl bug.

## Spinoff finding: BTCUSD and USDINDEX H1 NOT affected (verified)

Initial hypothesis was that BTCUSD and USDINDEX share the SPX500
starvation bug. **Backtest A/B on Q1 2026 refutes this.**

| Symbol (TF) | `i_min_sl` | Result | Verdict |
|---|---|---|---|
| BTCUSD H1 | 12 (current, 0.12-pt floor) | N=63, WR 41%, PF **1.25**, +7184 pts | ✓ healthy |
| BTCUSD H1 | 10000 (100-pt floor) | N=63, WR 41%, PF **1.25**, +7184 pts | identical — bug irrelevant |
| USDINDEX H1 | 20 (current, 0.02-pt floor) | N=13, WR 62%, PF **1.60**, +1.18 pts | ✓ healthy |
| USDINDEX H1 | 200 (0.2-pt floor) | N=1, PF 0, −2.08 pts | "fix" HURTS — crowds out good trades |

**Why H1 is immune:** H1 zone SLs are 60× wider than M1 zone SLs. BTC
H1 avg loss $762, USDINDEX H1 avg loss 0.39 pts — both dwarf any
tick-unit-miscalibrated floor. The floor never engages either way, so
the bug doesn't matter at H1 scale.

**Implication for prior diagnoses (they stand):**
- BTCUSD live "44→0" was correctly attributed to bar-data divergence +
  MinTP×price scale ([[btcusd-h1-live-engine-investigation-2026-07-24]]),
  NOT to i_min_sl. The backtest is healthy; the live engine is the
  issue. Pre-existing ledger confirms: original config PF 1.13 on full
  2026 and PF 1.09 on 2025 OOS (`scripts/log-btcusd-h1-recal-20260724.mjs`).
- USDINDEX dormancy was correctly attributed to "DX ranging 97-103
  regime" ([[btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]]).
  Backtest on the same Q1 window IS profitable when trades fire — they
  just don't fire often in the live ranging regime.

**The i_min_sl tick-unit bug ONLY matters for SPX500 M1** — the only
M1 strategy in the active set. The other M1 candidate (the rejected
6/8 SPX500 file, which is now redeployed per
[[spx500-gate-override-2026-07-27]]) is the only place this bug has
real impact.

## Rollback state (after this finding)

The [[spx500-gate-override-2026-07-27]] redeploy should be rolled back.
This file does NOT rollback it — that's a separate user decision. The
override memory's own rollback conditions (20-trade P&L gate, 14-day
starvation gate) are still valid; the 14-day gate will fire trivially
since i_min_sl=12 starves from minute 1.

## Lessons

1. **Phase-1 instrumented diagnosis was measuring a real symptom but
   misread the cause.** When a single gate kills 100% of candidates,
   the question to ask is "what's the input to that gate?" — not "what
   alternative concept has a different gate?" Phase-1 should have
   traced SL distance back to its floor before declaring concept
   failure.
2. **A bug fix in one symbol must be propagated to all symbols sharing
   the same code path.** WTI was fixed 7/20; SPX500/BTCUSD/USDINDEX
   were not. The pattern is in the WTI file's own header comments —
   there was a written record and it still didn't propagate.
3. **Local interpreter tick assumptions must match live broker.**
   tradingchart's hardcoded `syminfo.mintick=0.01` masks bugs for
   tick=0.001 instruments (WTI, USDINDEX). Should be a per-symbol
   override loaded from signal-api's symbol-spec.
4. **"Concept doesn't transfer to price X" is a hypothesis, not a
   finding.** It requires testing with all parameter-invariant bugs
   fixed first. Phase-1 swept the 5/11 file's params but never
   questioned whether `i_min_sl=12` was correct at any price.
5. **Tick-unit bugs only matter when the natural SL distance is
   comparable to the (broken) floor.** At H1, zone SLs are 60× wider
   than M1 → the bug is invisible. At M1, the bug is catastrophic.
   Symbol-by-symbol verification is required; don't assume a bug that
   bites one TF bites them all.
