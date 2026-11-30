---
title: Fund Manager positions_value negative — Alpaca buying_power ≠ cash
date_modified: 2026-07-29
tags: [fund-manager, bug-fix, algo-trading, alpaca, risk_snapshots, positions]
status: active
related: [INDEX, build-2026-07-20, hsi-positions-fix-2026-07-28]
---

# Fund Manager positions_value was negative — Alpaca buying_power ≠ cash

## Symptom (2026-07-29)
Fund Manager page ([[INDEX]], Fund Manager section) rendered:
> Positions Value **-$235,987.54** (red / "down")

`fmtUsd` in `app/fund-manager/page.tsx:7` is faithful — negative sign + red
coloring is by design when the input is `< 0`. So the UI was correct; the
data was wrong.

## Root cause
`log_portfolio_snapshot()` in
`/home/herbert/financial-assistance/algo-trading/execution/risk.py:338`
computed:

```python
"positions_value": account["portfolio_value"] - account["buying_power"]
```

Alpaca `buying_power` is **not** cash. Per Alpaca's `TradeAccount` model
(`.venv/.../alpaca/trading/models.py:488`):

> `buying_power` — If multiplier = 2 then buying_power = max(equity −
> initial_margin(0) × 2). If multiplier = 1 then buying_power = cash.

On a margin account `buying_power ≈ 2× equity`, so `portfolio_value −
buying_power` is structurally ~ −1× equity. That's exactly the −235k seen.

## Fix (execution/risk.py)

`get_account()` now also exposes `cash`, `long_market_value`,
`short_market_value` (all `float(... or 0)` because Alpaca returns them as
Optional[str]):

```python
"cash": float(acct.cash or 0),
"long_market_value": float(acct.long_market_value or 0),
"short_market_value": float(acct.short_market_value or 0),
```

`positions_value` now derived from the actual MtM of open positions:

```python
"positions_value": account["long_market_value"] + account["short_market_value"],
```

This is a semantic exact match for the UI label "Positions Value" and is
independent of account type (cash vs margin) or leverage multiplier.

Sanity identity: `equity ≈ cash + long_market_value + short_market_value`.

## Runtime / deployment
The algo-trading engine is **not** a k8s deploy. It runs from host crontab:

```
45 14 * * 1-5  cd /home/herbert/financial-assistance/algo-trading && .venv/bin/python main.py run
```

(14:45 UTC = 9:45 AM ET, just after US market open.) `main.py run` →
`signals/engine.py:435` calls `log_portfolio_snapshot()`. No image build,
no `kubectl rollout`. **The next weekday 14:45 UTC run picks up the fix
from disk.** The dashboard itself only reads Mongo, so nothing to redeploy
on the dashboard side either.

## Caveats / follow-ups
- **Historical bad rows**: existing docs in `risk_snapshots` (TTL 400d)
  still carry the wrong value. The fund-manager page reads only the latest
  doc, so the UI self-corrects on the next snapshot. If retroactive
  cleanup is wanted, a one-shot `updateMany` recomputing
  `positions_value = portfolio_value − cash` against Alpaca history would
  do it — not done here.
- The `signals-compactor` CronJob and other readers of `risk_snapshots`
  only consume `equity` (see `getEquityCurve` in `lib/mongo.ts:195`), so
  the schema change is backward-compatible.
- Alpaca `cash` for a brand-new account with no settled funds could be 0
  even when longs exist; the `or 0` guard prevents NoneType errors but the
  computed `positions_value` would then equal `long+short` regardless,
  which is the intended behavior.
