---
title: Intraday snapshot job + latest-equity display — 2026-08-13
date_modified: 2026-08-13
tags: [fund-manager, risk_snapshots, intraday, cron, equity, decision-latency]
status: active
related: [INDEX, risk-snapshots-dual-writer-fix-2026-08-13]
---

# Intraday snapshot job + latest-equity display (2026-08-13)

## Problem
Fund manager equity/risk data was only captured ONCE per day (~17:00 UTC at
the end of the 9:45 ET signal run). The dashboard "Equity" card showed the
daily-run value (e.g. $99,921.51 @17:03) even after the EOD job wrote a newer
number ($100,148.69 @20:32), and nothing was captured intraday at all.

## Changes
1. **`algo-trading/execution/risk.py:log_portfolio_snapshot(source="daily")`** —
   added optional `source` tag ("daily" | "intraday"); included in the
   snapshot doc.
2. **NEW `algo-trading/scripts/snapshot_intraday.py`** — hourly market-hours
   job: `log_portfolio_snapshot(source="intraday")` + `auto_exit_stop_violations()`
   (enforces the −12% stop intraday instead of next-morning; broker-side stops
   still cover new orders). Self-contained (dotenv loads via module imports;
   sys.path bootstrapped for cron).
3. **crontab**: `0 13-19 * * 1-5` UTC (= 9 AM–3 PM ET hourly, weekdays) →
   `cd /home/herbert/financial-assistance/algo-trading && .venv/bin/python scripts/snapshot_intraday.py`
   → `logs/snapshot_intraday.log`. EOD job at 20:30 UTC completes the day.
4. **Dashboard** `lib/mongo.ts getFundOverview`: new `latestEquity`/`latestEquityTs`
   = newest snapshot of ANY source (intraday/daily/eod); `latestRisk` unchanged
   (full snapshot for buying_power/positions_value cards). Fund-manager page +
   overview card show `latestEquity`.

## Decision-latency profile (what is and isn't stale)
- **Equity / risk** — now live-ish: hourly during market hours (was daily).
- **Stop-loss enforcement** — broker-side stops real-time for new orders;
  auto_exit now also hourly (was daily).
- **Technical score** — WEEKLY bars by design (switched 2026-05-26 for
  monthly/quarterly holding). Alpaca market-data subscription rejects recent
  SIP bars ("subscription does not permit querying recent SIP data") → the
  code silently falls back to yfinance weekly bars. `latest_close` = last
  weekly close → **limit entry price can be up to a week stale** relative to
  live market. NOT changed (execution change, deliberate).
- **Fundamental score** — nightly stockAnalyst refresh (17:30 UTC
  run-all-cron.sh). ~16h stale at the 9:45 ET run by design.
- **Signal cadence** — one pass/day (9:45 ET), 23h idempotency guard +
  per-day signal dedup prevent intraday re-decisions.

## Follow-up candidates (not done)
- Price the limit entry off a live quote (`get_latest_trade`) instead of
  weekly `latest_close` in `execution/orders.py:place_order` — would remove
  the week-old entry price. Verify first whether yfinance weekly bars include
  the in-progress week.
- Re-run decision pass intraday (e.g. 12:30 ET) if more responsiveness wanted
  — needs idempotency-guard + dedup changes.

## Deploy
Image `registry.nexvision.cc/8nite/trading-dashboard:intraday-snapshot-20260813`
(k8s ns `trading`, rolled out). Verified live: Equity card $100,127.67 @
2026-08-13T08:31 (manual intraday run).
