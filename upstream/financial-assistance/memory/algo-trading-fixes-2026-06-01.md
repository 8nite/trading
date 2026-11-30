---
date_modified: 2026-06-01
tags: [algo-trading, bug-fix, critical, signal-engine, listener, etl]
---

# Algo-Trading System Fixes — 2026-06-01

## Context

A system audit on June 1, 2026 discovered **two critical bugs** that had been silently breaking the trading pipeline since May 27, 2026. The system was running daily but generating **zero signals** for 5+ consecutive days, and a duplicate listener daemon was causing **double order execution**.

## Critical Bugs Found

### Bug 1: Weekly Bars `days=60` → Only 9 Bars (CRITICAL)

**Location:** `signals/technical.py` line 151

**Problem:** When the technical analysis was switched from daily to weekly bars on May 26 (per the hold-time analysis), the `fetch_bars()` call was left at `days=60`. With weekly bars, 60 calendar days = ~9 weekly bars. The minimum required is 26 (for MACD calculation).

**Impact:**
- **Every candidate** failed with `insufficient weekly bars: 9 (need 26)`
- **Zero signals generated** from May 27 through June 1 (5+ trading days)
- Signal pass completed in ~1.8 seconds (vs normal 14+ seconds) because all candidates were rejected immediately
- The system appeared to be running normally in logs but was completely non-functional

**Root cause:** The May 26 hold-time analysis recommended switching to weekly bars and the `fetch_bars()` function signature was updated to `days=365`, but the **call site** in `calc_technical_score()` was not updated — it still passed `days=60`.

**Fix:** Changed `fetch_bars(ticker, days=60)` → `fetch_bars(ticker, days=365)` in `calc_technical_score()`.

**Verification:** After fix, IDR fetched 53 weekly bars and produced a valid technical score of -0.0432.

### Bug 2: Duplicate Listener Daemon Causing Double Orders (CRITICAL)

**Location:** `algo-trading-listener.service` (systemd user service)

**Problem:** A systemd user service `algo-trading-listener.service` was running the Change Stream listener as a persistent daemon (PID 1535, running since May 22). Meanwhile, the May 16 fixes had already added **direct order execution** in the signal engine. This meant every signal was executed **twice**:
1. Directly by `signals/engine.py` (intended path)
2. Again by the Change Stream listener watching for `status="ready"` signals

**Impact — confirmed duplicate orders:**

| Date | Ticker | Direct Order | Listener Order | Extra Shares |
|------|--------|-------------|----------------|-------------|
| May 21 | CVSA | 39 shares | 236 shares | +236 |
| May 25 | USLM | 46 shares | 46 shares | +46 |
| May 25 | CRS | 11 shares | 11 shares | +11 |
| May 26 | DECK | 44 shares | 44 shares | +44 |
| May 26 | G | 157 shares | 157 shares | +157 |
| May 26 | CRS | 10 shares | 10 shares | +10 |

**Fix:**
1. Stopped and disabled the systemd service: `systemctl --user stop algo-trading-listener && systemctl --user disable algo-trading-listener`
2. Added `execution_path: "direct"` field to signal documents so the listener (if ever re-enabled) will skip already-executed signals
3. Updated listener filter to exclude `execution_path: "direct"` signals

## Additional Fixes

### Fix 3: ETL Preferred Share Filter

**Location:** `etl/candidates.py`

**Problem:** Preferred shares with hyphenated tickers (HIG-PG, REXR-PC) were passing through ETL into MongoDB candidates, then failing at bar fetch with `invalid symbol` errors.

**Fix:** Added hyphen check in ETL loop: `if "-" in ticker: skip`. Also added VIASP and IEHC to `DEAD_TICKER_BLOCKLIST` (no hyphen but 0 weekly bars on Alpaca).

### Fix 4: Execution Path Guard

**Location:** `signals/engine.py`, `listener/change_stream.py`

**Problem:** No mechanism to prevent the listener from double-executing signals already executed by the direct path.

**Fix:**
- Signal documents now include `execution_path: "direct"` when written
- After order submission, status updated to `"executed_direct"` (not `"ready"`)
- Listener pipeline filter: `"fullDocument.execution_path": {"$ne": "direct"}`

## Files Modified

| File | Changes |
|------|---------|
| `signals/technical.py` | `fetch_bars(ticker, days=60)` → `days=365` |
| `signals/engine.py` | Added `execution_path: "direct"` to signal docs; status update to `"executed_direct"` after order |
| `listener/change_stream.py` | Pipeline filter to skip `execution_path: "direct"` signals |
| `etl/candidates.py` | Hyphenated ticker filter; VIASP/IEHC added to blocklist; `skipped_preferred` counter in ETL log |

## Systemd Service Change

| Service | Action |
|---------|--------|
| `algo-trading-listener.service` | **Stopped and disabled** — no longer needed with direct execution |

## Signal Pipeline Status After Fixes

| Metric | Before Fix | After Fix |
|--------|-----------|-----------|
| Weekly bars fetched | 9 (insufficient) | 53 (sufficient) |
| Candidates processed | All rejected immediately | Full technical analysis runs |
| Signal pass duration | ~1.8s | ~6.7s |
| Signals generated (Jun 1) | 0 | 1 (IDR BUY, blocked by hold suitability) |
| Duplicate orders | Yes (6 confirmed) | No |
| Invalid symbol errors | 18/day | 0 |

## Hold-Time Analysis Fixes — Status

The May 26 hold-time analysis recommended 6 fixes. Status as of June 1:

| Fix | Status | Notes |
|-----|--------|-------|
| P0: Widen ATR stops (2→4×) | ✅ Applied | `orders.py` line 26 |
| P0: Auto-exit -5% → -12% | ✅ Applied | `risk.py` line 638 |
| P1: Rebalance weights (fund=0.50) | ✅ Applied | `engine.py` line 28 |
| P1: Weekly bars for technicals | ✅ Applied | `technical.py` — but had the days=60 bug (now fixed) |
| P2: Volatility holdability check | ✅ Applied | `risk.py` `check_hold_suitability()` |
| P2: Thesis-based exit override | ✅ Applied | `orders.py` `check_thesis_intact()` |
| P3: Raise BUY threshold (0.25→0.35) | ✅ Applied | `engine.py` line 34 |

## Portfolio Status (June 1, 2026)

- **Equity:** $99,598
- **Positions:** 12 (diversified across 7 sectors)
- **Deployed:** ~50.7%
- **Unrealized P&L:** +$2,912
- **Best performers:** MPTI (+24.8%), BLBD (+23.9%), NBIX (+21.2%)
- **Watch items:** NFG (-4.3%), CVSA (-3.5%), DECK (+0.5%)

## Lessons Learned

1. **When changing function signatures, grep all call sites.** The `days=60` → `days=365` change in `fetch_bars()` was applied to the function definition but not the call site. A simple `grep -rn "fetch_bars"` would have caught this.

2. **Legacy systems must be fully decommissioned.** The Change Stream listener was marked "LEGACY" in code comments but the systemd service kept it running. "Legacy" in code ≠ "stopped" in production.

3. **Monitor signal generation rate.** Zero signals for 5+ days should have triggered an alert. The system logged "signals=0" daily but no monitoring caught the anomaly.

4. **Duplicate log lines indicate double handler registration.** Every log line appeared twice — this was a symptom of `setup_logging()` being called at module level in `change_stream.py` while also being called in `main.py`.

---

*Fixes applied: 2026-06-01 ~16:30-16:40 ET*
