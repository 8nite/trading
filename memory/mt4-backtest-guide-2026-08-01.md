---
title: MT4 Signal Backtest Robustness Guide (cross-system pointer)
date_modified: 2026-08-01
tags: [mt4-signals, backtest, methodology, promotion, tradingchart, cross-system]
status: active
related: [INDEX, signal-algo-trade-backtest-robustness-guide]
---

# MT4 Signal Backtest — Robustness Guide Pointer

The MT4 signal strategy (`~/signal-algo-trade`) is backtested on the local
**tradingchart** runner (`/home/herbert/tradingchart`, systemd, port `:3000`) —
a TradingView mimic for full scriptable control. This dashboard observes the
live result; calibration happens upstream.

**Authoritative guide:** `~/signal-algo-trade/memory/backtest-robustness-guide.md`
(the canon — read it before any strategy work).

## Calibration ladder (escalate only on PASS; rollback to 2wk on FAIL)

```
2wk ──> 1mo ──> 3mo ──> 1yr ──> PROD (version bump)
 ▲ FAIL on any gate (not profiting / PF<1.0 / no trades 7d / DD breach) → rework at 2wk
```

- **PASS gate:** PF ≥ 1.0, net > 0, N ≥ {5,10,20,24} per gate, DD within cap.
- **FAIL → rollback:** rework one change at a time; if 3 attempts stall, do
  online research on the failing price-action mechanic (breakout confirm,
  retest, false-breakout, zone-strength, ATR exit) — translate to objective
  Pine rules, re-test on 2wk, keep only if PF +≥0.1.
- **Promote only when:** all 4 gates pass + robustness (stable region,
  walk-forward, no trade-concentration, regime coverage) + sustainability
  (friction +20% still positive, tail survivable) + tick-unit recheck vs live
  `symbol-spec.tick_size`.
- **Version bump → PROD:** archive `releases/pine/<SYM>/vYYYY-MM-DD-label/`,
  align `signal-api/strategy/<SYM>_*.pine`, append `backtest-ledger.csv`,
  write candidate note + update `LATEST-SUMMARY.md`, set 2–4wk live rollback
  gates, rebuild graphify.

## Why this matters to the dashboard

The overview's MT4 card + oversight detectors (WTI rolling WR<25%, signal
execution gaps, EA open_price=0, SPX500 collector spam) are *symptoms* of a
strategy that skipped a gate or hit a live rollback trigger. The guide's live
rollback gates (net<0 over 2wk, 0 fills 7d when not a dormant regime, WR
collapse >15pts) map directly to these detectors.

See [[INDEX]] §"Oversight detectors" and upstream `~/signal-algo-trade/memory/LATEST-SUMMARY.md`.
