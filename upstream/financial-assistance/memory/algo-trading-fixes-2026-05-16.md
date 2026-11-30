---
date_modified: 2026-05-16
tags: [algo-trading, bug-fix, risk-management, signal-engine, mongodb]
---

# Algo-Trading System Fixes — 2026-05-16

## Context

The system review on 2026-05-15 identified three critical issues that had been flagged repeatedly in prior reviews (since March 2026) but never fixed:

1. **Listener `signals_processed=0`** — Change Stream listener never used in production
2. **CALM blocked 3 days straight** — held tickers not pre-filtered from candidate pool
3. **Concentration risk** — no 5% equity cap, positions reaching 40%+ of equity
4. **MongoDB 600+ reconnects** — phantom replica set nodes causing constant topology errors

## Fixes Applied

### Fix 1: Direct order execution in signal engine (`signals/engine.py`)

**Problem:** The MongoDB Change Stream listener (`listener/change_stream.py`) was the intended execution path but was never started by the cron job. Signals were written with `status="ready"` and sat unconsumed.

**Fix:** After writing a signal to MongoDB, `process_candidate()` now immediately calls `place_order()` from `execution.orders` for buy-side signals. The listener is marked as LEGACY in `main.py`.

**Files changed:**
- `signals/engine.py`: Added `from execution.risk import get_trading_client` import; added order execution block after `col.insert_one(signal)` in `process_candidate()`
- `main.py`: Updated docstring to reflect new execution model; added LEGACY comment on `cmd_listen()`

### Fix 2: Pre-filter held tickers from candidate pool (`signals/engine.py`)

**Problem:** Already-held tickers (like CALM) stayed in the top-20 candidate pool, got scored every day, generated signals, then got blocked by `check_existing_position()`. This wasted AV quota and compute cycles.

**Fix:** In `run_signal_pass()`, before processing candidates, fetch open positions from Alpaca and exclude held tickers from the candidate pool. Logs which tickers were filtered.

**Code added in `run_signal_pass()` after loading candidates:**
```python
positions = get_trading_client().get_all_positions()
held_tickers = {p.symbol for p in positions}
candidates = [c for c in candidates if c["ticker"] not in held_tickers]
```

### Fix 3: 5% equity hard cap per position (`execution/orders.py`)

**Problem:** ATR-based Kelly sizing with wide stops (2× ATR) produced position values of 8-40% of equity. No guardrail existed.

**Fix:** After position sizing, check `sizing["position_pct_equity"] > 5.0`. If exceeded, block the order and update signal status to "blocked".

**Code added in `place_order()` after sizing:**
```python
MAX_POSITION_PCT = 5.0
if sizing["position_pct_equity"] > MAX_POSITION_PCT:
    reason = f"position_size_cap: {sizing['position_pct_equity']:.1f}% exceeds {MAX_POSITION_PCT}% max"
    # block and return
```

### Fix 4: Stop-loss violation scanner (`execution/risk.py`)

**Problem:** Positions like BMRN (-6.3%) and TDY (-6.1%) bled past -5% with no automated detection.

**Fix:** Added `check_stop_loss_violations()` function that scans all open positions and returns any with pnl <= -5%. Logs warnings for each violator.

### Fix 5: Sub-penny price rounding (`execution/orders.py`)

**Problem:** Bracket order prices could have sub-penny values (e.g., `87.095`), which Alpaca rejects.

**Fix:** Added explicit `round(..., 2)` on all `stop_price`, `target_price`, and `limit_price` values in both MarketOrderRequest and LimitOrderRequest constructors.

### Fix 6: MongoDB connection — phantom replica set nodes (`.env` + `db/mongo.py`)

**Root cause (verified via kubectl):**
- MongoDB runs as a **single-node** StatefulSet (`replicas: 1`) in the `mongodb` namespace
- The replica set config has only 1 member: `mongodb-0.nexvision.cc:27017`
- The `.env` URI listed **5 nodes** (`mongodb-0` through `mongodb-4` on ports 27017-27021) — 4 of which don't exist
- The pymongo driver tried to connect to all 5 seed hosts, failed on 4, and caused `ReplicaSetNoPrimary` errors every few minutes
- This produced 600+ reconnects over 8.5 days (~71/day)

**Fixes:**
1. **`.env`**: Simplified URI to single node: `mongodb://algo_trading:<password>@mongodb-0.nexvision.cc:27017/algo_trading?replicaSet=rs0&authSource=admin`
   - Also URL-encoded `#` → `%23` and `$` → `%24` in password (were unescaped before)
2. **`db/mongo.py`**: Added connection resilience settings:
   - `serverSelectionTimeoutMS=10000` (was default 30s)
   - `socketTimeoutMS=30000` (was default, explicit now)
   - `connectTimeoutMS=10000` (was default 20s)
   - `retryWrites=True`, `retryReads=True`

**Verification:** Connection test passes — 11 collections accessible, signals queryable.

### Fix 7: Bracket order expiry — DAY → GTC (`execution/orders.py`)

**Problem:** Bracket orders used `time_in_force=TimeInForce.DAY`, so stop-loss and take-profit legs expired at market close. Positions were held overnight with zero protection. Flagged in every review since Apr 7.

**Fix:** Changed both `MarketOrderRequest` and `LimitOrderRequest` to `time_in_force=TimeInForce.GTC`. Stop-loss and take-profit legs now persist until filled or manually canceled.

### Fix 8: BUY threshold lowered 0.30 → 0.25 (`signals/engine.py`)

**Problem:** 0.30 threshold produced 4+ consecutive zero-signal days. Best scores this week were 0.28-0.29 (HOLD).

**Fix:** BUY threshold already at 0.25 in code (line 34). SELL threshold tightened from -0.30 to -0.25 for symmetry.

### Fix 9: Signal weights rebalanced (`signals/engine.py` + `.env`)

**Problem:** News weight 0.30 on avg score 0.03 = ~1% effective contribution. Technical and fundamental were doing all the work.

**Fix:**
- News: 0.30 → 0.10
- Technical: 0.50 → 0.55
- Fundamental: 0.20 → 0.35

Both code defaults and `.env` updated.

### Fix 10: Auto-exit for stop-loss violations (`execution/orders.py` + `signals/engine.py`)

**Problem:** Positions like BMRN (-6.3%) and TDY (-6.1%) bled past -5% with no automated exit.

**Fix:**
- Added `auto_exit_stop_violations()` in `orders.py` — scans open positions, submits market sell orders for any with pnl <= -5%
- Hooked into `run_signal_pass()` in `engine.py` — runs auto-exit scan before generating new signals
- Uses `check_stop_loss_violations()` from `risk.py` (added in Fix 4)

## Remaining Issues (Not Fixed)

None — all identified issues from the 2026-05-15 review have been addressed.

## Files Modified

| File | Changes |
|------|---------|
| `signals/engine.py` | Direct order execution, held-ticker pre-filter, auto-exit hook, weight defaults, SELL threshold |
| `execution/orders.py` | 5% equity cap, sub-penny rounding, GTC bracket orders, `auto_exit_stop_violations()` |
| `execution/risk.py` | `check_stop_loss_violations()` function |
| `main.py` | LEGACY documentation for listener |
| `db/mongo.py` | Connection resilience timeouts + retry settings |
| `.env` | Single-node MongoDB URI, URL-encoded password, rebalanced signal weights |
