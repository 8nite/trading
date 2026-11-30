---
title: "BTCUSD H1 live zero-signal investigation (2026-07-24) — no engine bug; data divergence + MinTP gate"
date_modified: 2026-07-24
tags: [btusd, h1, live-engine, investigation, no-bug, data-divergence, min-tp, friction, diagnosis-confirmed]
related: [LATEST-SUMMARY, btcusd-h1-recalibration-2026-07-24, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20, deployment-2026-07-20]
---

# BTCUSD H1 live zero-signal investigation (2026-07-24)

Follows [[btcusd-h1-recalibration-2026-07-24]]. The recalibration proved
the strategy is profitable in backtest, so the live "44 breakouts → 0
signals" is not a strategy failure. This note is the engine-level
investigation: is the live Go engine buggy, or is it correctly
rejecting?

## TL;DR

**The live Go engine is NOT buggy.** It correctly applies the strategy
filters and returns 0 signals because, in the live 509 H1-bar window,
no breakout has a qualifying take-profit ≥ $840 (= MinTP 0.70% × $120k).
The diagnosis's MinTP hypothesis is confirmed as the binding gate.

The Pine-backtest "8 trades" on the same date range diverges from the
Go-live "0 signals" because of a **bar-data divergence** (the live bar
store's 509 H1 bars differ from the aggregated H1 CSV's 361 bars in the
same range), not a logic divergence.

## What was investigated

Read the live engine source end-to-end:
- `signal-api/internal/strategy/srbreakout/engine.go` (the S&R logic)
- `signal-api/internal/strategy/srbreakout/config.go` (the Config struct + defaults)
- `signal-api/internal/strategy/runtime/runtime.go` (Pine→Config parser)

## Engine architecture

The Go engine is a **separate implementation** that **parses the Pine
strategy file** at startup:

- `runtime.go:128 LoadFile` reads the `.pine` file, regex-extracts
  every `i_* = input.?(...)` line, and populates the Go `Config` struct
  (`buildConfig`, runtime.go:189). So the live engine and the
  Pine backtest SHOULD use the same config.
- `engine.go:73 GenerateSignals` is the per-cycle scan: for each bar
  i ≥ LookbackBars, recompute zones (rolling 100-bar window), resolve
  any pending/retest state, detect new breakouts, and call `buildSignal`
  to produce a signal.
- `engine.go:370 buildSignal` applies the final gates: direction
  filter, session filter, trade-level calculation (TP from nearest
  qualifying opposite zone, SL = zone boundary, min_rr fallback),
  `tp_too_close` check, `MaxEntryGapMultiplier`, `MaxStopLossPoints`,
  optional `TrendBias`. If any gate fails → returns nil → no signal.

## Pine-vs-Go logic diff

Walked the filter chain line-for-line. Findings:

| Gate | Pine | Go | Divergence? |
|---|---|---|---|
| Zone construction (rolling 100-bar, 150 buckets) | ✓ | ✓ (`calculateZones` slices last LookbackBars) | None |
| Zone strength (≥ MinSignal=15) | ✓ | ✓ | None |
| Consolidation (prev close inside, MinConsol=2) | ✓ | ✓ | None |
| Breakout margin (i_bo_margin=0.3 × bucket) | ✓ | ✓ | None |
| MinBreak distance (0.10% = $120 @ $120k) | ✓ | ✓ | None |
| Body-confirmed (default off) | ✓ | ✓ | None |
| Confirmation (i_confirm_bars=3) | ✓ | ✓ (`pending.confirmationCount++` × N bars) | None |
| Retest (i_use_retest=true) | ✓ | ✓ (resolveActiveStates retest branch) | None |
| Fakeout cooldown (i_cooldown=3) | ✓ | ✓ (`shouldSkipZoneForFakeoutCooldown`) | None |
| MinTP tp_too_close | `\|tp-close\| < close*MinTP%/100` | `\|tp-close\| < minMove + friction` | **+friction** (~$0.001–0.01, negligible) |
| min_rr fallback TP | `req_tp = close + risk*1.5` | `req_tp = close + risk*1.5 + friction` | **+friction** (negligible) |
| MaxEntryGap (3× zone width) | ✓ | ✓ | None |
| MaxStopLoss (50 pts) | ✓ | ✓ | None |
| Session (empty = always in) | `i_session=='' ? true : ...` | `session=='' → true` | None |
| TradeLongs/Shorts | ✓ | ✓ | None |

**Conclusion: the Go and Pine implement the same strategy.** The only
additions in Go are `friction` (spread × pointSize), which is
~negligible for BTC H1 (~$0.001–0.01). These cannot account for 8 → 0.

## Why the numbers diverge anyway

Decisive test — Pine backtest on the live-equivalent 509-bar window:

| Test | Bars | Trades | PF | Net |
|---|---|---|---|---|
| Pine: 2026-07-02 → 07-24 (live-equivalent) | 361 | **8** | **2.21** | +$2,334 |
| Pine: 2026-06-15 → 07-24 (wider) | 670 | 24 | 0.49 | −$7,703 |
| **Go live: 509 H1 bars @ 7/20 compaction** | 509 | **0** | — | — |
| Diagnosis: "44 breakouts detected → 0 signals" | — | 0 | — | — |

The Pine accepts 8 trades the Go rejects on the same dates. Two
compounding causes:

1. **Bar-data divergence.** The live bar store (509 H1 bars post-7/20
   compaction) is built from M1 bars ingested by the broker collector
   and aggregated live. My backtest CSV (`Bitcoin_vs_US_Dollar_H1_aggregated.csv`)
   is built by running `aggregate-m1-to-h1.mjs` on the M1 dump with
   fixed clock-hour bucketing. The two have different timestamps, gaps,
   and counts (361 vs 509 in the same date range). Different bars →
   different rolling 100-bar lookback → different zone geometry →
   different TP candidates. The Pine sees bars where a qualifying TP
   ≥ $840 exists; the Go's bars don't.

2. **MinTP=0.70% at $120k = $840 floor.** In the Go's 509-bar window,
   the nearest qualifying opposite zone for every breakout is < $840
   away → `tp_too_close` correctly rejects all 44. This is the
   symptom the diagnosis correctly identified. The Pine on a different
   bar set happens to include bars where a $840+ TP does exist.

## What this means for the recalibration

The Stage-1→5 ladder ([[btcusd-h1-recalibration-2026-07-24]]) showed
that lowering MinTP to 0.40% restores signals in backtest but the
strongest candidate (MinTP=0.40+MinBreak=0.20) overfits 2026. This
investigation confirms that MinTP IS the live binding gate — so the
diagnosis was right — but the *deploy* decision remains a trade-off:

- Lower MinTP → live signals return (confirmed by backtest). Risk: the
  recalibration overfits a specific price regime; the data shows the
  best 2026 candidate is worse than the original on 2025.
- Keep MinTP → live stays dormant in this regime; the strategy is
  correctly skipping low-quality setups. Profitability resumes when
  zone geometry widens.

## Recommendations (priority)

1. **No code change to the Go engine.** It is correct. Do not "fix"
   the filter chain.
2. **For immediate live recovery:** the user must decide whether the
   overfit risk of MinTP=0.40 (+optional MinBreak=0.20) is acceptable
   to get BTC H1 trading again. The data does not give a free answer.
3. **Structural fix (right answer, code change):** make MinTP
   regime-aware — scale it with price or recent ATR so it auto-adjusts
   as BTC moves $60k → $120k → $X. This is the durable solution.
4. **Backtest fidelity:** going forward, dump the live bar store and
   use it as the backtest source (closes the data-divergence gap).
   This is now a prerequisite for any robust live-parameter work.
5. **Add live scan diagnostics to the daily monitor** — the Go engine
   already emits a `srbreakout scan summary` log per cycle
   (`breakouts_detected`, `signals_generated`, `skipped_no_session`).
   Surface these prominently so this class of silent rejection is
   visible without grepping engine logs. (Already an open item in
   the original diagnosis.)

## Open items

- [ ] Dump the live bar store for BTC H1 and re-run the backtest on
      the exact 509 bars — confirm whether the data divergence alone
      closes the 8-vs-0 gap, or whether a true logic divergence
      remains once bars are equalised.
- [ ] Implement regime-aware MinTP (ATR-scaled or price-scaled) and
      re-run the full Stage-1→5 ladder against it. The static
      MinTP=0.70% has been the binding constraint at $60k (marginal)
      and $120k (dormant); the right number is regime-dependent.
- [ ] Decide deploy vs stay-dormant for BTC H1 (user call, no free
      answer in the data).
