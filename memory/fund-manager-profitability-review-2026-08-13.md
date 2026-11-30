---
title: Fund Manager profitability review — 2026-08-13
date_modified: 2026-08-13
tags: [fund-manager, review, profitability, execution, orders, signals, engine, workflow]
status: active
related: [INDEX, live-entry-price-iex-2026-08-13, intraday-snapshot-job-2026-08-13]
---

# Fund Manager profitability review (2026-08-13)

Market up, fund flat. Root cause: execution plumbing, not stock picking.

## Numbers (30d window)
- Fund equity +0.32% vs SPY +2.75% / IWM +2.78%. Down −1.6% since 8/5 peak.
- Book: 15 positions, 12 green, +$4.1k unrealized (+6.1%) on $67k. ~33% cash idle, $320k margin BP unused.
- 4 fills in 30 days; OPXS sat PENDING_NEW 2+ days. Account is **paper** (ALPACA_BASE_URL=paper-api.alpaca.markets).

## Root causes
1. Tiny funnel: 38 candidates → ~13/day → 0–2 signals → 2 buys/day cap → 4 fills/30d. No order lifecycle: nothing cancels/re-prices unfilled GTC limits → permanent no-fills in rallies.
2. Stale limit entries: entry = weekly latest_close (up to 5d stale) until IEX fix 2026-08-13 (`execution/orders.py get_live_entry_price`). Fix only covers new orders.
3. No sell side: `signals/engine.py:294` skips ALL SELL signals. Only exits = bracket TP (6×ATR) or −12% auto-exit. Winners can round-trip.
4. Technical score uses weekly yfinance bars (SIP blocked on Alpaca) → excludes in-progress week → lags rallies, suppresses BUYs.
5. No regime adaptivity: macro regime fetched but never wired to thresholds. Buy bar 0.35 always; STRONG_BUY 0.70 nearly never fires → all limit orders, no market.
6. Dead cron: `45 14 * * 1-5 main.py run` gets idempotency-skipped daily (13:00 ET run already done).

## Proposed fixes (priority order)
1. Order sync in snapshot_intraday.py: poll submitted orders, cancel+re-price unfilled >1d limits at live IEX (or market).
2. Deploy cash: max_positions 8→15, max buys/day 2→4, wider candidate universe (top-200 exists on stocks side).
3. Enable SELL execution + trailing stop (~25%) on winners.
4. Tech score: aggregate weekly from daily bars (include in-progress week).
5. Regime-aware: VIX<20 + bullish → threshold 0.35→0.25, market orders for top-quartile.
6. Remove dead 14:45 cron.

## Key file map (host: ~/financial-assistance/algo-trading)
- signals/engine.py — run_signal_pass: weights 0.5/0.2/0.3, thresholds 0.35/0.70, max_buys=2, 23h idempotency, held-ticker prefilter, 30d sold-cooldown, thesis overlay block, debate downgrade; SELL skipped (line 294)
- execution/orders.py — place_order (limit at live IEX price now), calc_position_size (ATR×3 stop / ×6 target, risk 2.5%), auto_exit_stop_violations (−12% + thesis check), no order-sync/re-price step
- execution/risk.py — circuit breaker / portfolio heat / VIX / existing-position checks; strategy_version.py live lookup of MAX_HEAT, RISK_PER_TRADE, VIX_THRESHOLD
- Cron: 13:00 ET trading-cron.sh (main.py run), 16:30 UTC sleeves_daily (research-only), hourly snapshot_intraday.py
- Deployed strategy v1.1-test: risk 0.05, maxpos 8 (ignored — 15 open)
