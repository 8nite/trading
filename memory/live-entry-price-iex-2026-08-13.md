---
title: Live entry price via Alpaca IEX (was weekly latest_close) — 2026-08-13
date_modified: 2026-08-13
tags: [fund-manager, execution, alpaca, entry-price, iex, orders]
status: active
related: [INDEX, intraday-snapshot-job-2026-08-13, risk-snapshots-dual-writer-fix-2026-08-13]
---

# Live entry price via Alpaca IEX (was weekly latest_close)

## Problem
`execution/orders.py:place_order` priced limit orders off `signal.latest_close`
— the last WEEKLY bar close (yfinance fallback). Entry price could be up to a
week stale vs the live market (stale fills / no-fills on limit orders).

## Data subscription check (the user asked: is quota sufficient?)
- **SIP feed: BLOCKED** on this subscription — "subscription does not permit
  querying recent SIP data" (same error as recent historical bars).
- **IEX feed: WORKS** — `get_stock_latest_trade(symbol, feed="iex")` and
  `get_stock_latest_quote` return real-time data (~0.2s/call, verified on
  NVDA/IDR/LRN/GOOGL/QQQ).
- Volume: ~1 call per candidate per daily run (≤20/day). Alpaca data is
  rate-limited per-minute (not monthly quota) — ample headroom.

## Change (execution/orders.py, algo-trading + algo-trading-backtest copies)
New `get_live_entry_price(ticker)` — order of preference:
1. Alpaca **IEX latest trade** (real-time during market hours)
2. Alpaca **IEX latest quote midpoint**
3. `None` → caller falls back to signal's weekly `latest_close`

`place_order` logs `source=alpaca_iex_trade|alpaca_iex_quote_mid|weekly_close`
and persists `entry_source` on the order doc. ATR-based stop/target/sizing
logic unchanged — only the entry reference price changed.

## Notes
- Backtest repo copy synced wholesale (its sweeps rebind ATR multipliers via
  env and use a simulated broker, so no functional divergence).
- AI-team order path (`ai/tools/stock_tools.py:572`) passes explicit
  `limit_price` — untouched.
- Deploy: host crontab, no k8s. Takes effect on next 9:45 ET run.
- Caveat: IEX is a single-exchange tape (thinner than SIP); for limit orders
  this is fine — worst case the order doesn't fill.
