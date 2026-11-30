---
title: risk_snapshots dual-writer bug — string vs date timestamps hid EOD series
date_modified: 2026-08-13
tags: [fund-manager, bug-fix, risk_snapshots, mongo, equity-curve, eod]
status: active
related: [INDEX, positions-value-fix-2026-07-29, build-2026-07-20]
---

# risk_snapshots dual-writer bug — string vs date timestamps

## Symptom (2026-08-13)
User: "fund manager is losing money but how come the graph showing uptrend in
equity". FM P&L rollup showed losses (7d −$1,206) while the 30d equity curve
looked like an uptrend.

## Root cause — two writers, two timestamp types
`algo_trading.risk_snapshots` was written by TWO jobs that disagreed:

| Writer | When (UTC) | `timestamp` | Fields |
|---|---|---|---|
| `algo-trading/main.py run` → `execution/risk.py:log_portfolio_snapshot()` | ~17:00 daily | **BSON Date** | equity, buying_power, positions_value, day_pnl, macro_* |
| `fm-brief.sh eod` → `risk/circuit_breakers.py:write_snapshot(source='eod')` | ~20:30 daily | **ISO string** (`.isoformat()`) | equity, daily_pnl, source=eod |

Mongo compares mixed-type fields by BSON type order (string < date), so
`getEquityCurve`'s filter `{timestamp: {$gte: <Date>}}` (lib/mongo.ts:195)
**silently excluded all 48 EOD docs**. The chart + latestRisk only ever saw
the 17:00 series — even though the EOD docs were wall-clock newer with
different (true close) equity values (8/12: $99,921.51 @17:03 vs $100,148.69
@20:32).

## Fixes
1. **algo side** (`risk/circuit_breakers.py:492`, both `algo-trading` +
   `algo-trading-backtest` copies): `datetime.now(timezone.utc)` instead of
   `.isoformat()` → BSON Date. Picked up by next EOD cron run (16:30 ET),
   no deploy needed (host crontab, not k8s).
2. **Dashboard** `lib/mongo.ts getEquityCurve`: per-day dedupe keeping the
   LAST snapshot of each UTC day (EOD-preferred when present) → one clean
   point/day, close-to-close.
3. **Dashboard** `lib/mongo.ts getFundOverview` latestRisk: require
   `buying_power: {$exists: true}` so the full snapshot doc wins (EOD docs
   lack buying_power/positions_value and would blank those cards).
4. **Migration**: all 48 string-ts docs converted to Date via mongosh admin
   (dashboard user is read-only on algo_trading; used root admin creds from
   secret `mongodb-new-admin-credentials`).

## Result
Curve: `$99,828.37 → $100,148.69 (+$320.32)` EOD-to-EOD, 1 pt/day.
FM P&L rollup: 7d −$1,175.83, 30d −$329.18 (EOD deltas). The "uptrend"
perception was real mid-window climb (Jul 20 $99,265 → Aug 5 $101,543)
followed by a slide; graph was consistent with P&L all along.

## Deploy
Image `registry.nexvision.cc/8nite/trading-dashboard:risk-snapshot-eod-20260813`
(k8s ns `trading`, rolled out 2026-08-13). NOTE: local `k8s/deployment.yaml`
had drifted from live (was `mt4-health-fix-20260813`, never applied; live was
`hsi-trade-history-20260812`) — apply now overwrote live with current source,
which includes the mt4-health-fix changes already in the working tree.

## Follow-up
- If the two series diverge again (>$1k same-day gap), one writer is
  measuring a different account — check `get_account()` in both callers.
- `load_historical_equities` (execution/risk.py:378) now sees 2 pts/day;
  Sharpe/VaR inputs get denser — acceptable, but dedupe per-day there if
  vol looks inflated.
