---
title: Fund manager deployment + sell-side + trailing stop — 2026-08-13
date_modified: 2026-08-13
tags: [fund-manager, deployment, sell-side, trailing-stop, regime, thresholds, cron]
status: active
related: [INDEX, fund-manager-profitability-review-2026-08-13, fund-manager-order-sync-2026-08-13]
---

# Deployment, sell side, trailing stops (2026-08-13)

Round 2 of the profitability review fixes. All in ~/financial-assistance/algo-trading.

## Deploy-cash changes
- `.env`: TOP_CANDIDATES 50→100 (ETL live-verified: 82 candidates in Mongo, was 38);
  SIGNAL_TOP_N=30 (main.py was hardcoded 20); MAX_BUYS_PER_DAY=4 (was 2);
  RISK_PER_TRADE 0.025→0.05 (matches deployed strategy v1.1-test; positions
  still capped at MAX_POSITION_PCT=8% equity).
- `main.py cmd_signals` now reads SIGNAL_TOP_N env.
- max_positions (8) is NOT enforced anywhere — get_live_max_positions() is
  dead code; portfolio_heat (MAX_PORTFOLIO_HEAT=0.18) is the real cap.

## Sell side enabled (was: all SELL signals skipped)
- `signals/engine.py`: SELL/STRONG_SELL now call `place_sell_order` (new in
  execution/orders.py): closes the live position (qty from Alpaca position,
  not ATR sizing), market or IEX-priced limit, one sell/ticker/day, writes
  order doc + reflection (exit_reason signal_sell). Long-only: no shorts.
- **Held-ticker prefilter removed**: held names stay in the pool (marked
  `held=True`), skip news (AV quota) and only SELLs are actionable — BUY
  decisions return None. Previously held candidates were dropped entirely, so
  sell signals were structurally impossible.
- 30d rebuy cooldown now works for signal sells too (reads side=sell orders).

## Trailing profit stops (new)
- `execution/orders.py trail_profit_stops()`: per-ticker HWM in Mongo
  `position_hwm`; activates at TRAIL_STOP_ACTIVATE=0.15; sells at market when
  price ≤ hwm×(1−TRAIL_STOP_PCT=0.25); dedup one sell/ticker/day; HWM resets
  if avg_entry_price shifts >0.5% (re-entry). Wired hourly
  (snapshot_intraday.py) + daily (engine). Live run wrote 14 HWM docs.
- Env: TRAIL_STOP_ACTIVATE=0.15, TRAIL_STOP_PCT=0.25.

## Regime-aware thresholds
- `get_decision(final_score, risk_on)` / `get_order_type(...)`: when
  cross-asset risk_regime == RISK_ON, or macro == EXPANSION (not RISK_OFF):
  buy bar 0.35→0.25, STRONG_BUY/market bar 0.70→0.60. risk_on computed in
  run_signal_pass from the pre-fetched market_context.

## Cron
- Removed dead `45 14 * * 1-5 main.py run` entry (always idempotency-skipped;
  the real 13:00 ET pass runs via fm-brief.sh main → scripts/trading-cron.sh
  → main.py run). Crontab backup: /tmp/opencode/crontab-backup-2026-08-13.txt.
  NOTE: trading-cron.sh sources ROOT financial-assistance/.env — vars set
  there shadow algo-trading/.env.

## Verified
- 8 unit tests pass: risk_on thresholds, held sell-only (news skipped, SELL
  placed), held buy-skip, sell no-position skip, sell with position (doc +
  reflection), trail trigger+HWM, trail dedup, below-activation no-sell.
- Weekly bars already include the in-progress week (yfinance 1wk verified
  AAPL 8/12 close on 8/13) → review fix #4 (daily→weekly agg) unnecessary.

## Follow-ups (not done)
- ~~Untracked sell path: adaptive-trading/AI-team market sells (BMI/CALM 8/12-13,
  LRN TP) never write to `orders` — dashboard blind spot.~~ **DONE same day**:
  `import_alpaca_orders()` in execution/orders.py mirrors every FILLED Alpaca
  order into `orders` (idempotent by alpacaOrderId, $setOnInsert, source
  `alpaca_import`). Runs hourly (snapshot_intraday) + daily (engine). Window
  ALPACA_ORDER_IMPORT_DAYS=14 — 7d missed bracket legs (TP leg submitted with
  the entry, filled days later; `after` filters on submit time). Live run
  imported BMI 28+29, CALM 30, LRN TP 57 — orders count 5→34. This also feeds
  the engine's 30d rebuy cooldown with foreign-path sells.
- algo-trading-backtest repo copies of engine/orders not synced with these
  changes (backtest binds params via env, may want alignment later).
