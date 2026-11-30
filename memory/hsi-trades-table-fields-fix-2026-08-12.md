---
title: HSI trades table empty fields — field-mapping fix (2026-08-12)
date_modified: 2026-08-12
tags: [hsi, dashboard, bug-fix, field-mapping, trade-history, dedupe, realized-pnl]
status: active
related: [INDEX, hsi-positions-fix-2026-07-28, hsi-no-trade-limbo-v07u-2026-08-06, hsi-decisions-tab-2026-07-24]
---

# HSI Trades table: dashboards instead of data — root cause + fix (2026-08-12)

## Symptom
HSI Options page showed an open position (fully populated) but the "Trades
(last 7 days)" table rendered only dashes (`—`) for symbol/side/price/pnl,
and Net PnL (7d) showed `$0.00` even though the 08-07 trade realized −245 HKD.

## Root cause
Field-name mismatch between journal writers and the dashboard reader:

- `execution.py` SUBMITTED rows write `code`, `direction`, `ask`, `mid`,
  `est_cost_hkd` — **never** `symbol` / `side` / `price` / `pnl`.
- `position_monitor.py` CLOSED rows are `kind:"monitor"` with
  `realized_pnl_hkd` — excluded entirely by `isRealTrade()` (lib/hsi.ts), so
  closed trades never appeared in history and realized PnL never hit the
  7d summary (which only summed `t.pnl ?? t.realized_pnl` over real trades).
- The Open Positions table had been fixed (07-28, `positionsFromJournal`
  maps code→symbol, entry_cost→entry_price, bid/ask→mark, pnl_pct→pnl) but
  the trades table never got the same mapping.

## Fix (lib/hsi.ts + app/hsi-options/page.tsx)
1. `isClosedTrade(t)` — true iff `kind:"monitor"` && status==="CLOSED".
   (CLOSING excluded; CLOSED supersedes it.)
2. `normalizeTradeRow(t)` — maps code→symbol, direction→side (PUT/CALL),
   ask/mid/current_bid→price (per-unit: `est_cost_hkd / qty` fallback),
   `realized_pnl_hkd`→pnl for closed rows. Entry rows keep pnl undefined.
3. `getHSITrades()` now includes `isRealTrade(t) || isClosedTrade(t)` rows
   through normalizeTradeRow (Mongo + file paths).
4. Summary pnl7 (both paths) adds a second pass over CLOSED rows summing
   `realized_pnl_hkd` — so Net PnL (7d) now shows −245.
5. `dedupeClosedRows` / `dedupeClosedAcrossDays` — position_monitor can
   re-confirm an already-closed order in a later day's journal (same
   order_id, e.g. 08-07 close re-written 08-10). Dedupe by
   `code:order_id`, keeping the chronologically EARLIEST day's row. Without
   this, realized PnL double-counts (−490) and history shows a phantom exit.
6. Page side coloring: SELL → down, BUY/LONG → up, PUT/CALL → muted (was
   everything non-BUY/LONG red).

## Deployed
- Image: `registry.nexvision.cc/8nite/trading-dashboard:hsi-trade-history-20260812`
- `kubectl apply -f k8s/deployment.yaml` + rollout — 1/1 ready, verified live.

## Gotchas (do not rediscover)
- **The two reads of the journal must agree on what "trade" means.**
  `isRealTrade` = entry rows (kind absent/trade); `isClosedTrade` = confirmed
  closes; `positionsFromJournal` treats CLOSED/ERROR as position-enders.
  Any new journal row kind must be classified in all three.
- SUBMITTED rows have NO kind key — do not "fix" that by adding
  `kind:"trade"` to execution.py without rechecking isRealTrade semantics.
- Close rows can reappear on later days (re-confirmation). Always dedupe by
  order_id, earliest wins — cross-day, not per-day.
- `est_cost_hkd` is TOTAL (ask × qty); per-unit price = est_cost/qty when
  ask/mid absent.
