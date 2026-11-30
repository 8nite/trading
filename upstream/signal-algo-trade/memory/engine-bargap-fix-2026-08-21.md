---
title: tradingchart engine bar-gap stop-fill realism fix (architecture B2)
date_modified: 2026-08-21
tags: [engine, backtest-realism, bar-gap, tradingchart, val-mt4, prod-gate]
status: deployed-verified
related:
  - "[[backtest-robustness-guide]]"
  - "[[LATEST-SUMMARY]]"
  - "[[Algo-Trading-Architecture]]"
---

# tradingchart engine bar-gap stop-fill realism fix (B2)

## What changed

The tradingchart Pine engine (`~/tradingchart/server/pine/strategy.js`,
`StrategyEngine.processBar`) previously filled **stop-loss orders at the trigger
price** even when the triggering bar **opened beyond the trigger** (a gap-through
bar). Real markets fill at the bar's open in that case — strictly worse for the
trader. This made backtests optimistically bias stop-outs and is the realism
hole architecture B2 targets.

**The fix** (~15 lines, `strategy.js` stop-loss branch):

```js
// Stop-loss hit. Bar-gap realism (architecture B2): if the bar
// OPENS beyond the stop trigger (gap-through), fill at the bar's
// open (worse for the trader), not the trigger price. On a non-gap
// bar (open on the safe side of the trigger), fill at the trigger
// as before — so gap-free windows produce identical results.
const gapThrough = isLong
  ? bar.open < exitOrder.stopPrice   // long stop below; gap-down opens below trigger
  : bar.open > exitOrder.stopPrice;  // short stop above; gap-up opens above trigger
fillPrice = gapThrough ? bar.open : exitOrder.stopPrice;
```

The exit `comment` is tagged `SL HIT (gap-fill)` when the fill differs from the
trigger, so gap-fills are visible in trade logs.

## Scope / live-impact

- The tradingchart engine (`:3000`) is a **backtest engine only** — it is NOT a
  live trading path (signal-api is the live path). The fix makes backtests more
  realistic; it does not touch live order routing.
- No feature flag needed: the fix is the correct backtest behavior. There is no
  "old realism" mode to preserve for live; old behavior was a bug.
- **Rollback (one-liner):** revert `strategy.js` to fill `exitOrder.stopPrice`
  unconditionally in the stop-loss branch (remove the `gapThrough` block), then
  `systemctl --user restart tradingchart.service`.

## Deploy

- Fix written to `~/tradingchart/server/pine/strategy.js` (working tree; repo is
  not git-tracked — no commit per user directive).
- `systemctl --user restart tradingchart.service` (explicitly authorized for this
  deploy; service normally left alone). Restarted 2026-08-21 18:16:55 EDT;
  healthcheck `curl http://localhost:3000/api/backtest/symbols` OK.
- Engine loads `StrategyEngine` via static ESM import at startup, so a restart
  is required to pick up the fix (no hot-reload).

## Validation evidence (VAL-MT4-009 / 010 / 011)

### VAL-MT4-009 — synthetic gap-bar test (engine-level)
`~/tradingchart/scripts/tests/test-bar-gap-stop-fill.mjs` — **20/20 assertions pass**.
Run: `node ~/tradingchart/scripts/tests/test-bar-gap-stop-fill.mjs`.
Proves: gap-through long/short fills at `bar.open` (≠ trigger); non-gap fills at
trigger; boundary (open==trigger) fills at trigger; old-vs-new P&L delta is
strictly worse for the trader on a gap-through stop-out.

### VAL-MT4-010 — backtest ladder re-runs logged to ledger
5 post-fix 1mo runs appended to `backtest-ledger.csv` with
`main_change=bar-gap-fill` (run-and-log-backtest.mjs):

| run_id | instrument | window | trades | PF | net |
|---|---|---|---|---|---|
| bargap-xauusd-1mo-post | XAUUSD | 1mo (M1) | 15 | 1.170 | +33.72 |
| bargap-wti-1mo-post | WTI | 1mo (M1) | 26 | 1.950 | +7.75 |
| bargap-usa500-1mo-post | USA500 | 1mo (M1) | 437 | 0.540 | -2038.10 |
| bargap-btcusd-h1-1mo-post | BTCUSD | 1mo (H1) | 33 | 0.620 | -8613.66 |
| bargap-usdindex-h1-1mo-post | USDINDEX | 1mo (H1) | 9 | 1.900 | +1.62 |
| bargap-wti-1wkshock-post | WTI | 1wk-shock (M1) | 10 | 4.170 | +6.62 |
| bargap-btcusd-h1-1wkshock-post | BTCUSD | 1wk-shock (H1) | 16 | 0.740 | -2871.06 |

(7 rows total: 5 mandatory 1mo ladder re-runs + 2 extra 1wk-shock gap-free
checks for VAL-MT4-011.)

Strategy files (untouched, sha256-stable): `XAUUSD_v2026-05-22-recalibrated.pine`
(M1), `BTCUSD_v2026-05-28-h1.pine` (H1), `SPX500_v2026-07-29-minsl-fix.pine`
(M1, symbol USA500), `USDINDEX_v2026-06-27-h1.pine` (H1),
`WTI_v2026-08-14-overlap-session.pine` (M1, inputs `Min Stop Loss (ticks)=60;
Trading Session (ET)=0300-1100`).

### VAL-MT4-011 — no regression on gap-free windows
Pre-fix baselines captured at `/tmp/bargap-prefix-<sym>-1mo.txt` (service was
running old code, started before the fix; no revert needed). Post-fix outputs at
`/tmp/bargap-postfix-<sym>-1mo.txt`.

**Gap-free windows — IDENTICAL metrics (proves the fix is conditional):**

| strategy | window | pre vs post |
|---|---|---|
| WTI | 1mo (M1) | IDENTICAL (PF 1.950, 26t, +7.75, avg loss 0.55) |
| WTI | 1wk-shock (M1) | IDENTICAL (PF 4.170, 10t, +6.62, avg loss 0.52) |
| BTCUSD | 1mo (H1) | IDENTICAL (PF 0.620, 33t, -8613.66, avg loss 1069.88) |
| BTCUSD | 1wk-shock (H1) | IDENTICAL (PF 0.740, 16t, -2871.06, avg loss 1205.22) |
| USDINDEX | 1mo (H1) | IDENTICAL (PF 1.900, 9t, +1.62, avg loss 0.45) |

≥2 gap-free windows per ≥2 strategies (WTI and BTCUSD each have 2: 1mo +
1wk-shock). The 1wk-shock pre-fix baselines were captured by temporarily
reverting the `gapThrough` block on disk, restarting the service, running,
then restoring the fix + restarting.

(Metric-only diff excludes the non-deterministic execution-time line; all
P&L/PF/trade/win-rate/avg-win/avg-loss/DD fields match exactly.)

**Gap windows — differences correlate with gap-through bars:**

| strategy | window | pre → post | what changed |
|---|---|---|---|
| XAUUSD | 1mo (M1) | PF 1.230→1.170, net +44.77→+33.72 | same 15 trades, same 46.7% WR, same avg win 33.90; **avg loss 24.07→25.45** (gap-fills worse) |
| USA500 | 1mo (M1) | PF 0.550→0.540, net -1988.48→-2038.10 | same 437 trades, same 39.8% WR, same avg win 13.86; **avg loss 16.73→16.92, max DD 2037→2087** (gap-fills worse) |

The signature: trade count + win rate + avg win are **invariant**; only
exit-price-dependent fields (net, PF, avg loss, max DD) move — exactly what a
gap-fill (worse stop-out price, no change in trade selection) produces. This
proves the fix is conditional on gap-through bars and does not alter trade
selection.

## Gotcha for future workers

- The running service caches the engine at startup (static ESM import). After
  editing `server/pine/strategy.js`, **restart** `tradingchart.service` for the
  change to take effect in API backtests. The in-process engine test
  (`test-bar-gap-stop-fill.mjs`) imports the file directly, so it always
  reflects the on-disk code — use it as the fast correctness check, then
  restart for API-level runs.
- Pre-fix vs post-fix comparison requires the service to run the *old* code for
  the pre arm. Because the service loads the engine once at startup, the clean
  way to capture a pre-fix baseline is to run against a service started *before*
  the fix landed (no source revert needed). If the fix is already live, revert
  the `gapThrough` block on disk, restart, capture, then restore + restart.
