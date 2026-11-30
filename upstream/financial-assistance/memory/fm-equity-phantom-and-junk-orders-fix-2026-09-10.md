---
title: FM equity phantom + SPY junk-order fixes — 2026-09-10
date_modified: 2026-09-10
tags: [fund-manager, data-quality, risk-snapshots, phantom-equity, drawdown, orders, cleanup, ai-team, approvals]
status: active
related: ["[[fundmanager-architecture-v2-2026-06-14]]", "[[2026-08-06-thesis-overlay-alignment-exit]]", "[[ai-team/2026-09-10-main]]"]
---

# FM equity phantom + SPY junk-order fixes — 2026-09-10

Executed the two FM approvals raised by today's main brief
(`ai-team/2026-09-10-main.md`), both previously marked `needs-agent`.

## 1. `fm.appr-risk-snapshot-outlier-20260910` — applied

Root cause was two-fold:

1. **Unit bug**: `compute_max_drawdown()` (`execution/risk.py`) returns
   `max_dd_pct` in percent units (3.54), but `signals/agents/debate.py`
   consumed it as a fraction — `f"drawdown={dd:.1%}"` rendered 354% (and
   5346% on the phantom row). Fix: normalise at the debate ingestion point
   (`_get_strategy_health`, /100) so the formatter and the `>0.05` threshold
   are correct. `equity_report.py`'s own `-.2f}%` consumers keep percent
   semantics.
2. **Phantom row**: single bad `risk_snapshots` doc `2026-07-07 20:32:25`
   `source=eod equity=47036.78 daily_pnl=-53874.84` on a ~$100k account.
   Fix: `load_historical_equities()` now drops isolated >50% one-point
   phantoms (below BOTH neighbours) via `_drop_isolated_equity_phantoms`,
   mirroring the dashboard guard (`trading-dashboard lib/fm-guards.ts`).
   Sustained crashes are kept (a real drawdown has a neighbour near the low).
   The Mongo row is **excluded at read, not deleted** (evidence preserved;
   dashboard already filters it too).

Live verification (read-only): phantom dropped with warning; debate now
renders `drawdown=1.9%` (was 5346%); `build_equity_report(90d)` max_dd
1.86%.

Regression test: `tests/test_risk_equity_phantom.py` (isolated drop +
sustained-crash keep + percent→fraction normalisation). Full
`test_valuecell_adoption.py` + new file: 33 passed.

## 2. `fm.appr-spy-order-sync-20260910` + `fm.spy-junk-orders-cleanup-2026-09-09` — applied

The recurring `[SYNC] SPY order lookup failed (ValueError: badly formed
hexadecimal UUID string)` ×10/cycle came from 10 test-artifact rows in
`orders` (created 2026-09-03) with
`alpacaOrderId: "<MagicMock name='mock.submit_order().id' ..."`, all
`sleeve:hedge status:submitted`. UUID-parse fails on every sync; no real
broker linkage (verified 2026-09-09 + again today).

Action: copied the 10 docs to new collection `orders_quarantine` (with
`original_id`, `quarantined_at`, reason) plus a JSON backup at
`algo-trading/backups/spy-junk-orders-quarantine-20260910.json`, then deleted
them from `orders`. Verified 0 pending SPY rows remain.

Root cause worth fixing later: a test used a MagicMock trading client but
persisted mock order docs into the production Mongo — test isolation gap.
