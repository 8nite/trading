---
title: MT4 Forward-Test Fixes — EA v3.18, 90d/Per-Symbol Analytics, Same-Bar Dedup & USDINDEX SL/RR
date_modified: 2026-12-04
tags: [mt4, ea-v318, synthetic-bars, usdindex, dedup, lot-sizing, equity-curve, forward-test]
status: deployed-verified
related: [INDEX, k8s-deploy-2026-07-22, mt4-profitability-overhaul-2026-11-14, equity-curves-2026-10-29, mt4-quarantine-lane-2026-10-27]
---

# MT4 Forward-Test Fixes (2026-12-04)

Following a full 759-trade Demo audit (`executor-11646892`: 30d `+$415.88` PF `1.14` vs 90d `-$496.78` PF `0.94`, maxDD `$1,721.16`), kept `WTI` (`WTI:LONG`) and quarantine lanes active per user direction so forward-test data continues accruing, and fixed all underlying server, strategy, EA, and dashboard visibility issues.

## Changes Shipped

1. **`signal-api` (`upstream/signal-algo-trade`, image `signal-api:mt4-forward-fixes-20261204`)**:
   - **Same-bar duplicate `OPEN` dedup (`server.go:hasPublishedSameBarOpen`)**: suppresses price-drifted same-`SignalTime` re-emissions within the 5m TTL window without enabling `RISK_GATE_DUPLICATE_WINDOW`.
   - **Equity-aware sizing (`server.go:computeSuggestedLots`)**: sizes risk off `min(balance, equity)` when `equity > 0`.
   - **Safe non-managed order default (`config.go` + `deployment.yaml`)**: `defaultEACloseNonManagedOrders = false` and `EA_CLOSE_NON_MANAGED_ORDERS="false"`.
   - **`USDINDEX` tick-unit SL & R:R fix (`USDINDEX_v2026-09-30-learn.pine` + `deployment.yaml`)**: `i_min_sl` `20 -> 250` (`0.250` pts @ `point=0.001`, ~4.2x broker spread; fixes `4.0–9.4` lot oversizing & `OrderSend 130`), `i_min_rr` `1.0 -> 1.5`, plus `EA_SYMBOL_RISK_MULT` `USDINDEX:0.5`, `EA_SYMBOL_RISK_CAP_USD` `USDINDEX:35`, `EA_LOSS_COOLDOWN` `USDINDEX:3h` (learn-mode flow settings preserved).
2. **`SignalTrader` EA `v3.18` (`ea/SignalTrader.mq4`, served via `GET /api/ea`)**:
   - **Premature `:30s` synthetic-bar fix (`UploadLatestClosedBar`)**: `synthAnchor + 90 -> synthAnchor + 150` and abort when `missed < 1` (since `synthAnchor` stores bar `open_time` `T`, closed at `T+60s`, next bar closes at `T+120s` + 30s grace = `+150s`). Stops ~11,500 fake `"Synth fill ... (no MT4 ticks)"` logs/day and mid-bar scans when MT4 ticks are live.
   - **H1 poll support (`PollCloseSignal`)**: removed hardcoded `&timeframe=M1` so fallback polling covers `H1` (`BTCUSD`, `USDINDEX`) and `M1` alike.
   - **Pre-`OrderSend` microstructure guards (`ExecuteSignal`)**: `MODE_STOPLEVEL`/crossed-stop check, spread-vs-SL ratio guard (`<= 0.35`), `AccountFreeMarginCheck`, and `g_cfgCloseNonManagedOrders = false` default.
3. **Dashboard 90d Curve & Per-Symbol Forward-Test Breakdown (`lib/mt4.ts`, `app/mt4-signals/page.tsx`)**:
   - Added `summarizeMT4ForwardTest()` + `tests/mt4-forward-analytics.test.ts`.
   - `/mt4-signals` now renders a side-by-side **90-day cumulative realized P&L curve** next to the 30-day curve and a **Forward-Test Performance by Symbol & Direction (30d vs 90d)** table (`Trades`, `WR`, `PF`, `Net`, `90d DD`, `Lane`).

## Follow-up 2026-12-04 — forward-table verification (same day)

The per-symbol table aggregates **all** closed signal-api positions, while the
"Trade History (paired)" table below it is capped at the newest 50 rows. A row
like `BTCUSD SHORT / live / 30d` (21 trades, `+$577.14`) therefore could not be
reconciled from the page — only 8 of its 21 tickets were visible, which looked
like the numbers were invented.

- Added `filterMT4ClosedTrades()` (`lib/mt4.ts`) + per-row **Verify 30d / 90d**
  links (`?symbol=&direction=&lane=&days=#trade-history`). The filtered view
  lists every matching trade and its aggregate; BTCUSD SHORT live 30d renders
  exactly 21 trades / `+$577.14` (same as the row), 90d exactly 37 / `+$621.27`.
- Data was checked against the raw `/api/v1/positions` payload: 21 distinct
  tickets, no duplicates/overlaps, and the all-time closed sum (`-$812.20`)
  reconciles with the demo balance (`$5,839.10` from a ~`$6,651` start). The
  trades are genuine.
- Footnote now states the source is **demo account `executor-11646892`** and
  that "live" means main lane (magic `26032601`), not a real-money account —
  anyone checking a live broker history will find nothing by design.
- Default history header labels W/L and net as **all-time** so the visible 50
  rows are not mistaken for the aggregate.
- Deployed `trading-dashboard:mt4-history-verify-20261204`
  (`sha256:7f3348c20908d1fa217c89f20ae8152a93ae77d5869b8d9af518028c2c8ae42c`):
  rollout 1/1, 0 restarts, `/api/health` 200 (`mt4: ok`); live filtered URLs
  render 21 trades / `+$577.14` (30d) and 37 / `+$621.27` (90d).

Tests: `filterMT4ClosedTrades` unit test (symbol/direction alias/lane) +
existing forward analytics; `tsc` + `246/246` vitest + `npm run build` green.

## Deploys & Verification

- `signal-api:mt4-forward-fixes-20261204` (`sha256:d78940ef64f033cf24b85f005bce131a4892b8201216ab10025361c70854115b`) + `signal-api-strategy` ConfigMap: `go test ./... && go vet ./...` green; `/healthz` 200 OK (`warnings: null`, 5 symbols fresh), `/api/v1/config` serves `close_non_managed_orders: false`.
- `trading-dashboard:mt4-forward-fixes-20261204` (`sha256:e6f9b750eb7908f3c807eb8135b3fbdbf3a140425519d76d0542d2e01f81f2fb`): `tsc --noEmit`, `33/33` vitest (`245/245` tests), `npm run build` green; live `/api/health`, `/api/ea` (`v3.18`), and `/mt4-signals` verified.

See also: `upstream/signal-algo-trade/memory/deployment-forward-fixes-2026-12-04.md`
