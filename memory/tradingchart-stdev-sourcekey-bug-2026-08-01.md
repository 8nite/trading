---
title: Tradingchart Engine Fix — ta.stdev/variance/bb/cci null from lost _sourceKey (2026-08-01)
date_modified: 2026-08-01
tags: [tradingchart, engine, pine, builtins, stdev, bugfix, backtest-correctness]
status: fixed-verified
related:
  - "[[awesome-systematic-trading-port-g1-verdicts-2026-08-01]]"
  - "[[STRATEGY-PORT-PLAN]]"
---

# Engine Fix: `ta.stdev`/`ta.variance`/`ta.bb`/`ta.cci` returned null

## Symptom

Scripts using `ta.stdev(ret, N)` got `null` whenever the script also called
`ta.sma(ret, ...)` anywhere, regardless of order. Isolated `ta.stdev(close, 60)`
worked; `ta.stdev(ret, 60)` + `ta.sma(ret, 60)` in the same script → stdev always
null. Values were also silently WRONG when they did return (depended on how many
other builtins were in the script).

## Root cause

`server/pine/builtins.js` — `ta.stdev`/`ta.variance`/`ta.bb`/`ta.cci` delegated the
mean computation to an inner `env.callFunc('ta.sma', [source, length], ctx, ...)`.
The inner call built a **fresh args array** (`[source, length]`) that never carried
`_sourceKey`, so the inner `ta.sma` fell back to the shared `_arg0` series slot
(`ctx.getSeries(args._sourceKey || '_arg0', source)`).

Consequences:
- `_arg0` is shared by ALL builtins that lose their source key → polluted by every
  inner-callFunc user (macd, atr, stoch, bb, cci, stdev, variance).
- `_arg0` accumulated entries only from getSeries pushes (≈37 by bar 95), so any
  inner sma with length > ~37 returned null → outer stdev/bb/cci null.
- When not null, results were garbage (mixed sources).

## Fix (2026-08-01, `server/pine/builtins.js`)

1. `ta.stdev`, `ta.variance`, `ta.bb`, `ta.cci`: compute mean/sum-of-squares
   **directly** from the already-keyed series (`ctx.getSeries(args._sourceKey || '_arg0', ...)`)
   — no inner callFunc, no `_arg0` dependency. Population variance via
   `sumSq/len − mean²`, clamped ≥ 0.
2. `ta.macd`: inner ema calls pass `_sourceKey = args._sourceKey`; the signal-line
   ema gets a unique per-call slot (`macdline_<callId>`).
3. `ta.atr`: inner rma gets `_sourceKey = atr_tr_<callId>`.
4. `ta.stoch`: inner highest/lowest get explicit keys (`args._sourceKey2 || 'high'`,
   `stoch_low_<callId>`).

## Verification

- Engine output vs raw-CSV Python ground truth (WTI26 daily, LB=60, last bar):
  - `mu`(sma ret) = −0.189620 ✓
  - `sig`(stdev ret) = 2.757431 ✓ (was null before fix)
  - `sig`(stdev close) = 7.805063 ✓
- No regression on prod S&R strategies (identical pre/post fix):
  - BTCUSD H1 2025-06-01→2026-06-01: 216 trades, Net +22,834 (both)
  - BTCUSD H1 1yr preset: 259 trades, Net +19,678 (both)
  - XAUUSD 1wk-shock: 7 trades, PF 2.186 (matches documented 2.19 baseline)
  - WTI stops-fix M1 Apr 2026: 6 trades, runs clean

## Impact on awesome-systematic-trading ports

**WTI skewness port's "IE=0 always" was THIS bug, not a port bug.** `sig` was null
→ `if not na(mu) and sig > 0` never true → tail-count loop never ran → `ie=0` →
filter always PASS → long held entire window. After fix the loop computes real
IE values (1, 1, 0, −1 at bars 61/70/90/97 on WTI26 daily). The strategy still
cannot pass gates: WTI26 has only 98 daily bars → LB=30/60 + monthly evaluation =
3–4 evaluations max → N unreachable. Verdict stays FAIL on data depth (was:
"FAIL — WTI data"), now with the port itself verified correct.

## Re-check guidance

Any prior backtest numbers from before 2026-08-01 that used `ta.stdev`,
`ta.variance`, `ta.bb`, `ta.cci`, `ta.macd`, `ta.atr`, or `ta.stoch` should be
re-run — they may have been null or wrong. Prod S&R strategies (atr-based) verified
identical, so live numbers stand.

## Notes

- `bb[0]` array-indexing on a variable returns null (evalIndex treats `var[0]` as
  series history offset, not array index) — separate pre-existing limitation, not
  fixed here. Use the whole array and destructure with tuple syntax if needed.
- Debug instrumentation: use `process.env.ENGINE_DEBUG` in builtins (works in the
  systemd service via `EnvironmentFile`); console.log goes to journalctl.
