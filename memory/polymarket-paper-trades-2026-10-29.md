---
title: Polymarket paper trades table + open positions (two-table view)
date_modified: 2026-10-29
tags: [dashboard, polymarket, paper-trading, unrealized]
status: active
related: [polymarket-dashboard-2026-09-19, polymarket-mirror-settle-2026-10-28, k8s-deploy-2026-07-22]
---

# Polymarket paper trades table — 2026-10-29

Paper simulation card grew a per-window trades view (deployed
`polymarket-paper-trades-20261029`, digest `sha256:e7cbec97…`):

- `buildPaperTrades` + `getPolymarketPaperTrades` (`lib/polymarket.ts`,
  fills-1000 + tape-500 + positions + windows/verdict-fallback, 30s TTL +
  single-flight + 2.5s budget); `PaperTradesTable`, newest 50,
  WON/LOST/OPEN/CLOSED + SETTLED-partial `~profit` when the credit aged out
  of the tape window.
- Live verify: rollout 1/1, 116 windows (4 OPEN, 4 WON, 10 LOST,
  98 SETTLED-partial).

Follow-up `c` tag (dashboard `polymarket-paper-trades-20261029c`, digest
`sha256:47f3ea5f…` + engine `v4.51-pos-mark`, digest `sha256:2ed63266…`):

- History table filters to paired WON/LOST/CLOSED only (61 closed; 51
  UNKNOWN aged out of tape-500 counted, not shown). New Open positions
  table (window/side/shares/avg/cost/mark/unrealized/entered) fed by
  `positions` passthrough.
- UNKNOWN replaces dishonest CLOSED-with-holding; dropped the
  `/api/engine/windows` fallback (rode a full-state deep-copy, 60s+
  timeout, busted the 2.5s page budget).
- Engine: `GET /api/engine/positions` gains side-adjusted `mark_mid_cents`
  (`_position_mark`, null when unquoted/no-runtime; upstream `test_api.py`
  pinned). Marks verified live (DOWN 30@21¢ mark 16.5¢, UP 5@52¢ mark
  83.5¢, stale windows null).

Rollback: dashboard re-pin to `polymarket-paper-trades-20261029`, engine
re-pin to `v4.50-mirror-slotfix` (also revert
`upstream/prediction-market/k8s/polymarket.yaml`).
