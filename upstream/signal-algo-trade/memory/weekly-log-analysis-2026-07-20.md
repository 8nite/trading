---
title: WTI 3-week bleed (6/30→7/20) — tick-unit min_sl fix deployed
date_modified: 2026-07-20
tags: [weekly-analysis, wti, min-sl, tick-units, broker-spec, pnl, root-cause, fixed, deployed]
related: [LATEST-SUMMARY, deployment-2026-07-20, wti-2026-07-04-recalib, suggested-lots-publisher-default-bug-2026-07-20, ea-open-price-closed-sync-bug-2026-07-20, weekly-log-analysis-2026-07-27, h1-strategy-starvation-2026-06-02]
aliases: [wti-tick-unit-mismatch-2026-07-20, wti-min-sl-fix-v2]
---

# WTI Weekly Analysis — 2026-07-20 (the 3-week bleed)

## Headline
WTI lost **−$49.64 across 69 trades** from 2026-06-30 to 2026-07-20.
All trades were WTI SHORT, ~17% WR — the same failure signature as the
week that triggered the 2026-07-04 recalibration. **The recalibration
never actually went live** because of a tick-unit mismatch between the
backtest runner (0.01 tick) and the live broker (0.001 tick). Fix
deployed 2026-07-20 18:14Z.

## The numbers (positions, all symbols)

| Window | N | Symbols | Directions | Net | WR |
|---|---|---|---|---|---|
| 6/30 – 7/3 | 14 | WTI | SHORT only | −$6.39 | 21% |
| 7/6 – 7/10 | 29 | WTI | SHORT only | **−$26.46** | 17% |
| 7/13 – 7/20 | 31 | WTI | SHORT only | −$20.49 | 19% |
| **6/30 – 7/20** | **69** | **WTI only** | **SHORT only** | **−$49.64** | **17.4%** |

Compare to the prior profitable week (6/22–6/28 per
[[wti-2026-07-04-recalib]]): 20 trades, 50% WR, **+$19.39**. The
edge flipped to bleeding the moment the regime + the broken stop floor
combined.

## Root cause chain (in order of impact)

### 1. `i_min_sl` 60 was meant to be $0.60 but live was $0.06

The 2026-07-04 recalibration set `i_min_sl = 60` with the assumption
"60 ticks × $0.01 tick = $0.60 floor". The live broker posts
**WTI `tick_size = 0.001`** (3-decimal pricing, verified via
`/api/v1/symbol-spec` on 2026-07-20). So the live floor became
`60 × 0.001 = $0.06` — 10× weaker than validated.

**Evidence:** every WTI signal since the 7/4 deploy had SL distance
$0.07–$0.55 (most $0.10–$0.30), all below the intended $0.60 floor.
Min observed: 0.07. Zone-based stops in a ranging market are
$0.05–$0.20, so the floor at $0.06 never bound and the strategy
behaved identically to the pre-recalibration 12-tick floor.

**Why backtesting was correct and live wasn't:** the local Pine
runner uses `tick_size=0.01` (the historical ThinkMarkets WTI
contract spec), producing the $0.60 floor. The live broker
(MT4) uses `tick_size=0.001` for the same symbol. **The unit
mismatch is in the deployment, not the math.** No backtest-runner
change needed; the runtime `pointSize` is correct — the input
value is the unit that was wrong.

**Fix:** `i_min_sl: 60 → 600` in `WTI_v2026-07-04-stops-fix.pine`.
600 × 0.001 = the validated $0.60 floor. **One-line change, same
math the 7/4 backtest already validated.**

### 2. Short-only into a +23% rally

WTI rose from $68.2 (7/6) to $83.7 (7/20) over the period. The
strategy is shorts-only by design (longs PF=0.51 in backtest). There
is no regime/trend filter, so every support break in an uptrend
became a stop-out.

**Combined effect:** 17% WR (vs. the designed 25-30%) + a 3.5:1 RR
that doesn't materialize when every "TP" gets run past by the
trend → net loss. This is the regime guard problem
(see "Open items" below).

### 3. No other symbol contributed

| Symbol | Trades | Reason |
|---|---|---|
| WTI | 69 | Trades (and bleeds — root cause #1) |
| XAUUSD | 0 | 9 signals fired, all silently rejected by EA's 1% risk cap. See [[suggested-lots-publisher-default-bug-2026-07-20]]. Fixed 7/20. |
| BTCUSD | 0 | H1 strategy: 44 breakouts → 0 signals. Filters reject everything. Under investigation. |
| USDINDEX | 0 | H1 strategy (deployed 6/27): 22 breakouts → 0 signals. Same class as BTCUSD. |
| SPX500 | 0 | Still on the flagged `v2026-06-08-m1-session-fix.pine` (rejected-config class). No signals since 6/29. |

## Real PnL warning
`commission=0` on every position record. The 6/27 weekly analysis
flagged this; still unverified. If the broker actually charges, real
PnL is materially worse than reported. Add an EA diagnostic
(`Print("order commission = " + OrderCommission())` once per order)
to confirm. Tracked.

## The fix (deployed 2026-07-20 18:14Z)

### `signal-api/strategy/WTI_v2026-07-04-stops-fix.pine`
- `i_min_sl`: 60 → 600
- Header updated to document the tick-unit rationale and the backtest
  provenance (PF 1.20 on 2-week, PF 1.06 on Q2 in-sample, PF 1.12 on
  2025-04 OOS — same numbers from [[wti-2026-07-04-recalib]]).

### ConfigMap + rollout
- ConfigMap `signal-api-strategy` updated with the new pine content.
- `kubectl rollout restart deployment/signal-api -n algotrade`
  (intermediate) → pod `signal-api-79664dbb78-9jjv5` running.
- New image `weekly-fixes-20260720` deployed at 18:14Z (carries the
  companion A2 suggested_lots fix — see
  [[suggested-lots-publisher-default-bug-2026-07-20]]).

### Verification (passive — first qualifying signal)
- Next WTI SHORT signal should have `|entry - stop_loss| ≥ $0.60`.
  If a signal fires with dist < $0.60, the fix is wrong; investigate
  immediately. The daily-trade-monitor 2026-07-21 morning run will
  report the first qualifying signal.
- First XAUUSD signal after 18:14Z should have
  `suggested_lots ≈ 0.03` and execute (not get EA-rejected).
- Expected: WTI trade count drops to ~1-3/day (the $0.60 floor + 2.5
  RR means breakouts need to be ≥ $1.50 in magnitude — rare in
  quiet sessions). WR returns to 25-30% design band.

## Open items (next deploy cycle)

| # | Item | Why | Priority |
|---|---|---|---|
| 1 | WTI regime guard | Shorts-only into a +23% rally bleeds even with the stop fix. Options: stand-down when price is above N-bar structure high; consecutive-loss cooldown; daily loss cap. Full 6-stage ladder required — no knee-jerk. | High |
| 2 | Verify `commission` is real | `commission=0` everywhere. Add EA diagnostic; ask user to confirm broker side. | High |
| 3 | BTC/USDINDEX/SPX500 zero-signal recovery | Per [[h1-strategy-starvation-2026-06-02]] and the SPX500 flagged-config issue. Needs per-symbol backtest cycle. | High |
| 4 | Push EA v2.09 (open_price fix) | Out-of-band. See [[ea-open-price-closed-sync-bug-2026-07-20]]. | Medium |

## Key learnings (do not rediscover)

1. **Tick-based parameters must be checked against the live
   `symbol-spec.tick_size`, not assumed from the backtest runner.**
   The backtest runner uses historical contract specs; live MT4 may
   differ. After any tick-based param deploy, verify the next live
   signal's SL/TP distance meets the expected floor **before**
   declaring success. The 7/4 open item "Verify first live signal
   uses SL ≥ $0.60" was never closed and cost 3 weeks of bleed.
2. **The strategy is designed for a regime, not all regimes.** A
   short-only S&R breakout bleeds in a sustained uptrend. A regime
   filter is structural, not a hack.
3. **When the same failure pattern recurs (low WR + close≈SL
   stop-outs), check whether the prior fix actually deployed.**
   The 7/4 fix had the right intent and the wrong unit.

## Data files
- `WTI_GMT+0_NO-DST_M1.csv` (86,829 rows, 2026-06-25 → 2026-07-20)
  used for continuity check. No price discontinuity; rally is real.
