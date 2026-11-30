---
title: Fund manager order-sync + paper-flag bug fix — 2026-08-13
date_modified: 2026-08-13
tags: [fund-manager, orders, sync, alpaca, paper, execution, reprice, bugfix]
status: active
related: [INDEX, fund-manager-profitability-review-2026-08-13, live-entry-price-iex-2026-08-13]
---

# Order lifecycle sync + Alpaca paper-flag bug (2026-08-13)

Follow-up to the profitability review. Implemented fix #1 (order sync) and
found+fixed a live-breaking bug in the process.

## Bug found: paper flag flipped in IEX edit
`execution/orders.py get_trading_client()` had
`paper=os.getenv("ALPACA_PAPER", "false").lower() == "true"` (uncommitted IEX
edit) — ALPACA_PAPER is set NOWHERE → False → TradingClient hit the LIVE
Alpaca API with paper keys → every place_order would 401. Risk.py still
hardcodes paper=True (HEAD also had paper=True), so this was introduced by
the 2026-08-13 IEX change and would have broken the 13:00 ET run the same day.

Fix: `_paper_mode()` — derives from ALPACA_BASE_URL (paper-api in .env wins),
fallback ALPACA_PAPER env, default True (system is paper by design; a missing
flag must never send paper keys to live API).

## New: sync_orders() in execution/orders.py
Reconciles Mongo order docs (status "submitted") against Alpaca:
- FILLED → doc updated (status, filled_avg_price, filled_shares). First live
  run: OPXS reconciled — filled 558 @ 11.15 (doc had stale PENDING_NEW,
  entry_price 11.61 weekly close).
- Terminal (canceled/expired/rejected/stopped) → doc updated.
- Still open + limit + buy + age > ORDER_SYNC_MAX_AGE_HOURS (24h):
  re-price via cancel + new BRACKET at live IEX price, same stop_distance and
  reward:risk geometry (target = entry + stop_dist × rr). Atomic claim via
  status submitted→syncing (concurrent-run guard). Cancel-race check: if the
  old order filled between check and cancel, reconcile instead.
- reprice_count ≥ ORDER_SYNC_MAX_REPRICES (2) → cancel outright
  (cancel_reason reprice_exhausted) so next daily signal pass re-decides.
- Alpaca lookup errors: only HTTP 404 marks cancelled; auth/network errors
  retry next cycle (first test hit 401 from the paper-flag bug — did NOT mark
  cancelled).
- Env: ORDER_SYNC_MAX_AGE_HOURS (24), ORDER_SYNC_MAX_REPRICES (2).

Wiring: `scripts/snapshot_intraday.py` (hourly market hours) + start of
`signals/engine.py run_signal_pass` (daily, before candidates). Both non-fatal.

Tests (mocked Alpaca): reprice keeps geometry (12.50 entry, stop 8.02, target
21.45 from stop_dist 4.4754/rr 2), partial fill reprices only remaining qty
(60/100), budget-exhausted cancels. snapshot_intraday.py smoke run OK.

## Discovery: second (untracked) trade path
Alpaca shows market SELLs the orders collection never sees: BMI 29+28 sold
8/12-13, CALM 30 sold 8/12, LRN TP limit FILLED 8/6 — likely the
adaptive-trading skill / AI-team stock_tools path. Dashboard under-reports
activity. Follow-up: make that path write to `orders`.

## Key facts
- Alpaca paper: get_orders(status=QueryOrderStatus.CLOSED) needs
  GetOrdersRequest(status=...); plain get_orders() returns open only.
- Order status strings print as "OrderStatus.X" — split on "." for the raw
  state. APIError has .status_code (404 = not found).
