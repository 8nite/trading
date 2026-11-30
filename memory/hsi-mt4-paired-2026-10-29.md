---
title: Paired history for HSI + MT4 (Polymarket pattern port)
date_modified: 2026-10-29
tags: [dashboard, hsi, mt4, paired-trades]
status: active
related: [equity-curves-2026-10-29, hsi-pnl-windows-2026-10-29, polymarket-paper-trades-2026-10-29, k8s-deploy-2026-07-22]
---

# Paired history for HSI + MT4 — 2026-10-29

Same entry+exit+profit pattern as the Polymarket paper table (deployed
`hsi-mt4-paired-20261029`, digest `sha256:d2a1a7f…`):

- HSI `getHSIPairedTrades` (flat code-keyed outcomes, newest-exit-first,
  newest 50; refactored `matchHsiOutcomes` pure helper shared with sleeve
  attribution — aggregates byte-identical, 11 hsi tests green; entryTs =
  nearest open at-or-before close) replaces the fill-list "Trades (last 7
  days)"; open positions gain an Opened column.
- MT4 `buildMT4TradeHistory` (CLOSED+close_time, net =
  profit+commission+swap, legacy zero open_price → "—") +
  `buildMT4OpenPositions` (OPEN/status-less, floating) with page sections
  after Recon.
- FM already paired (same-day round trips); Stocks is a watchlist (no
  holdings) — deliberately untouched.

Verify: tsc + 19 hsi/mt4 + 15 polymarket vitest + build green; rollout
1/1, `/api/health` 200; authed `/hsi-options` shows paired rows (HK.HSI
codes), `/mt4-signals` shows both tables (1 open, floating +$7.35).

Rollback: re-pin yaml tag to `polymarket-paper-trades-20261029c` and apply.
