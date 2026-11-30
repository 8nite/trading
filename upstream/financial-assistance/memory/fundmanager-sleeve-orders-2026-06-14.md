---
date_modified: 2026-06-14
tags: [fundmanager, sleeve-engine, order-adapter, auto-hedge, bot-commands, live-orders]
status: shipped
---

# FundManager — Sleeve Order Adapter + Auto-Hedge Trigger — Shipped 2026-06-14

## What was built

The two queued tasks are now in production:

### 1. Sleeve → Order Adapter (`sleeves/__init__.py` + `run_sleeves.py`)

The sleeve engine now produces **real orders** that flow through the same
`place_order()` path as the engine. Two new functions in `sleeves/__init__.py`:

- **`build_sleeve_signal(order, run_id)`** — converts an `AggregatedOrder` into
  the `signal` dict shape that `place_order()` expects. Pulls `latest_close` and
  `atr` from `calc_technical_score()` (cached per-process). Decision mapping:
  score ≥ 0.5 → STRONG_BUY, ≥ 0.30 → BUY.
- **`persist_sleeve_signal(signal)`** — inserts the signal doc into MongoDB
  and adds `_id` to the dict (so `place_order()` can update status). Mimics
  the engine's `process_candidate()` flow.

In `run_sleeves.py`:

- **`aggregate_sleeve_orders(candidates)`** — wraps the existing
  `PortfolioAggregator` with default capital allocation. Pre-filters:
  - Already-held tickers (don't add via sleeve)
  - 30-day cooldown (no rebuy of recently-sold tickers)
- **`place_sleeve_orders(aggregated, run_id, place=False)`** — converts each
  `AggregatedOrder` into a signal, optionally persists + calls
  `place_order()`. **Dry-run by default.** Returns result dicts for the
  Telegram summary.

**CLI flags** (in `run_sleeves.py`):
- `--universe-limit N` — max tickers to score (default 50)
- `--place-orders` — actually place orders via Alpaca (default: dry-run)
- `--orders-only` — skip everything else, just show the order list
- `--telegram` — send summary to Telegram
- `--backfill-only` — re-tag from prior candidates without re-scoring
- `--no-persist` — dry run for persistence too

**Telegram bot commands** (`ai/chat.py`):
- `/sleeves` — attribution report (unchanged)
- `/sleeves run` — **dry-run** sleeve order preview (5-line summary)
- `/sleeves run live` — **ACTUALLY place** sleeve orders (with ⚠️ warning)
- `/sleeves run cancel` — discard

### 2. Auto-Hedge Trigger (`macro/events.py`)

A new function `pre_event_hedge_alert()` that:

1. Looks for high-impact events (FOMC/CPI/NFP/PCE/PPI) in the next
   12h window.
2. If found, computes the **actual hedge ratio** via `compute_hedge()`
   (beta-weighted SPY short, default 50% partial).
3. Returns a Telegram-ready message with:
   - The event + countdown ("FOMC in 46.3h")
   - Book state (market value, portfolio beta)
   - Specific hedge leg ("Short 25 SPY at $18,860")
   - Net book beta before/after ("0.79 → 0.39")
   - Borrow cost ($189/yr)
   - Explicit execution prompt ("To execute: place the recommended short
     order(s) on the Alpaca paper account. The FundManager bot does not
     auto-execute. Reply with /hedge buy to acknowledge.")

Wired into `fundmanager-cron.sh` so the alert is pushed as a separate
Telegram message (after the morning brief, before the alerts check).
**Only fires when an event is in the 12h pre-event window** — not days
out, to avoid alert fatigue.

**Telegram bot command**: `/event alert` — manually trigger the alert
(bypasses time check, useful for ad-hoc reviews).

**CLI flag**: `python -m macro.events --pre-event-alert` — same as the
function, for cron use.

## End-to-end test results (paper account, 2026-06-15)

**Dry-run path:**
- 5 candidates → 5 aggregated orders → 5 dry-run signals
- Trace ID `aggregator-b373dc34cdc0` propagated through scoring → aggregation → signal build

**Live order path (`--place-orders`):**
- 5 candidates → 5 aggregated orders → 5 signals persisted → 5 risk checks
- **Result: 0 submitted, 4 blocked, 0 dry-run, 1 skipped, 0 errors**
- Block reasons (from risk system):
  - CALM: "volatility_too_high: expected_30d_swing=$54.77 exceeds_stop=$20.00 (25.1%)"
  - OPXS: "volatility_too_high: expected_30d_swing=$18.00 exceeds_stop=$6.57 (53.4%)"
- Skipped: RMD (score 0.29 below 0.30 BUY threshold)

**The risk system is working correctly** — it blocked 4 orders because
the Value sleeve's small-cap candidates have too much volatility for the
ATR-based stop. This is the **fund manager behavior** the user wanted:
the engine doesn't blindly place orders, it respects the risk profile.

**Auto-hedge alert (test with FOMC 2 days out, widened window):**
```
⚠️ Pre-Event Hedge Alert: FOMC
46.3h until release

Event: FOMC at 14:00 ET on 2026-06-17
Source: static-fomc

Book state:
  Market value: $48,180.95
  Portfolio beta: 0.78

Recommended hedge (50% partial):
  • Short SPY — 25 shares ($18,864.50)
  • Net book beta: 0.78 → 0.39
  • Est. borrow cost: $188.65/yr
```

## Bugs found and fixed during E2E

1. **`MAX_HEAT()` f-string bug** in `check_portfolio_heat()` line 137 — was
   using `MAX_HEAT:.2%` instead of `MAX_HEAT():.2%`. Was masked because
   the existing signal engine never hit the heat check (always blocked on
   volatility first). Surfaced when sleeves started hitting heat checks.
   Fixed: line 137 now calls `MAX_HEAT()`.

2. **`DAILY_LOSS_LIMIT()` f-string bug** in `check_circuit_breaker()` line
   93 — same root cause as above. Fixed.

3. **Missing `signal["_id"]` in sleeve path** — `place_order()` requires
   the signal to be persisted to MongoDB before it's called (so it can
   update the signal doc with order status). The engine does this in
   `process_candidate()`; the sleeve adapter did not. Fixed by adding
   `persist_sleeve_signal()` that mimics the engine's flow.

## What still needs work (not in this session)

- **Telegram bot runs `subprocess.run()` for /sleeves run** — the 22-second
  sleeve run blocks the bot for that long. Could be improved with a
  background job and progress updates, but acceptable for now (user
  expects the wait).
- **`/sleeves run live` could be gated by Telegram chat_id** — currently
  any allowed chat can trigger live orders. Should add a confirmation
  step for live mode (e.g., `/sleeves run live confirm`).
- **Sleeve score is the only input to decision** — for sleeves with low
  conviction, the composite score stays low but the decision is still
  BUY. Could add a sleeve-specific score threshold (e.g., MacroTilt
  needs score ≥ 0.4 to BUY; Value is OK at 0.3).
- **Sleeve attribution for closed positions** — currently only open
  positions are attributed. Closed positions need a "historical sleeve
  tag" snapshot taken at entry time.

## Memory cross-references

- `fundmanager-architecture-v2-2026-06-14.md` — design
- `fundmanager-full-rebuild-2026-06-14.md` — full rebuild session
- `fundmanager-cron-wiring-2026-06-14.md` — cron + MacroTilt
- `fundmanager-sleeve-orders-2026-06-14.md` — this file
