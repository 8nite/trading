---
date_modified: 2026-06-14
tags: [fundmanager, cron, scheduled, macrotilt, sleeve-engine, eod, attribution]
status: shipped
---

# FundManager — Cron Wire-up + MacroTilt + Sleeve Engine — Shipped 2026-06-14

## What was built

The three queued tasks from the previous session are now in production:

### 1. Cron Wire-up (3 new scheduled runs)

`scripts/fundmanager-cron.sh` (~165 lines) — a new shell wrapper that
bundles the FundManager read-only tasks (circuit breakers, sleeves,
macro brief, alerts, metrics) with proper lock + timeout + log rotation.

**3 new cron entries installed:**

```cron
# 8:00 AM ET — pre-market brief
0 8 * * 1-5 /home/herbert/financial-assistance/scripts/fundmanager-cron.sh

# 1:00 PM ET — embedded inside trading-cron.sh
# (calls fundmanager-cron.sh before the opencode session runs)

# 4:30 PM ET — end-of-day: snapshot + black-swan scan
30 16 * * 1-5 /home/herbert/financial-assistance/scripts/fundmanager-cron.sh --eod
```

**What the morning cron does (8 AM ET):**
1. Read circuit-breaker state (drawdown, VIX, manual kill)
2. Read sleeve P&L attribution
3. Generate + send macro brief to Telegram
4. Run alert rules (drawdown, VIX, zero-signal)
5. Flush metrics to MongoDB

**What the EOD cron does (4:30 PM ET) — adds:**
6. Run black-swan keyword scan on news
7. Run sleeve engine (refresh candidates + tag positions)
8. Write equity snapshot to MongoDB

**What the 1 PM cron does (in trading-cron.sh):**
- Same morning steps 1-5, but BEFORE the opencode session runs
- This way the opencode session can reference the macro context in its own daily report

`--dry-run` flag supported for manual testing (no Telegram send).

### 2. MacroTilt Sleeve (4th sleeve, regime-driven)

`algo-trading/sleeves/__init__.py` now defines `MacroTiltSleeve` (~190 lines):

- **Sector tilt map per regime**:
  - EXPANSION → +Tech, +Financials, +Discretionary, −Utilities, −Staples
  - TIGHTENING → +Financials, +Energy, +Materials, −Real Estate
  - STAGFLATION → +Energy, +Materials, +Staples, −Tech, −Discretionary
  - RECESSION → +Healthcare, +Staples, +Utilities, −Discretionary, −Industrials
  - TRANSITION/UNKNOWN → neutral
- **Universe**: 3 large-cap names per sector (33 tickers total) — XOM/COP/CVX, LIN/APD/ECL, etc.
- **Scoring**: sector tilt × 0.7 + 5-day momentum adjustment (penalize -5% moves, reward +5% moves)
- **Regime fetch**: cached for 1 hour via `get_macro_signal()` from `signals/macro.py`

`default_sleeves()` now returns **4 sleeves**: Momentum (40%) + Catalyst (30%) + Value (20%) + MacroTilt (10%).

Verified live: under STAGFLATION (current regime), MacroTilt surfaces XOM, CVX, COP (energy) with high scores. Under RECESSION it would surface JNJ, UNH, LLY (healthcare).

### 3. Sleeve Engine + Backfill (`scripts/run_sleeves.py`)

~250 lines. Runs the 4 sleeves against a candidate universe and:

1. **Loads universe** from MongoDB `candidates` collection (top-50 by ETL score), or falls back to a static large-cap list if empty.
2. **Scores each ticker against all 4 sleeves** in parallel (best score wins per ticker).
3. **Persists** ranked candidates to `sleeve_candidates` collection (one doc per day).
4. **Tags current open positions** with their best-fit sleeve, writes to `position_sleeve_tags` collection.
5. **Re-attributes P&L** via `attribute_pnl_by_sleeve()`.
6. **Optionally sends Telegram summary** (`--telegram` flag).

**CLI flags:**
- `--universe-limit N` — max tickers to score (default 50)
- `--backfill-only` — re-tag from prior candidates without re-scoring
- `--telegram` — send summary to Telegram
- `--no-persist` — dry run

**Performance:** 30 tickers → 50 seconds wall time (mostly yfinance network). 50 tickers is the realistic production limit without rate-limiting.

### Sleeve attribution — live result

Before backfill:
```
🎯 FundManager — Sleeve Attribution
Untagged — 12 pos, $49,479 (100% of book)
   Unrealized: +$3,601.12
```

After backfill (50-ticker universe):
```
🎯 FundManager — Sleeve Attribution
Momentum — 5 pos, $20,564 (43% of book)
   Unrealized: +$1,418
Value    — 3 pos, $13,865 (29% of book)
   Unrealized: -$738
Untagged — 4 pos, $13,729 (28% of book)   ← smaller names not in 50-ticker universe
   Unrealized: +$1,617
```

Attribution now answers: "of my +$2,297 unrealized, Momentum sleeve contributed +$1,418, Value sleeve cost -$738, untagged small-caps contributed +$1,617."

## Live state at end of session (paper account, 2026-06-14)

| Component | State |
|---|---|
| **Equity** | $99,518.44 |
| **Open positions** | 12 |
| **Sleeve coverage** | 8 of 12 positions tagged (66%); 4 untagged (smaller names) |
| **MacroTilt under STAGFLATION** | Overweight: Energy (XOM, CVX, COP) |
| **Circuit breakers** | Drawdown 0.04% (cleared since prior peak), VIX 16.2 (calm) |
| **Alerts** | None fired (no drawdown, no VIX spike) |
| **Black swan** | Clean (no crisis keywords) |
| **Active strategy version** | v1.1-test (test) + v1.0-default (deployed) |
| **Macro events** | CPI + PPI released 6.6h ago, FOMC in 3d |

## Verified end-to-end

```
[2026-06-15 15:04:28 EDT] [macro] Brief sent to Telegram
[2026-06-15 15:04:31 EDT] [metrics] Flushed
[2026-06-15 15:04:33 EDT] [eod] ✅ No black-swan signatures detected.
[2026-06-15 15:05:09 EDT] [eod] Sleeve engine completed
[2026-06-15 15:05:11 EDT] [eod] Snapshot: equity=$99,518.44 daily_pnl=$-1278.63
```

Trace ID `sleeves_daily-c2c2a30074ba` propagated through FRED fetch → 30
candidates scored → tags written → snapshot persisted — full traceability
across components.

## What's still in the backlog (not in this session)

- **Auto-hedge trigger**: when a macro event is <4h away and within the
  pre-event window, the brief recommends a hedge but the actual order is
  not placed. Per user: "we don't want high frequency trading" — keep as
  analysis-only.
- **Sleeve-aware PortfolioAggregator integration**: the `PortfolioAggregator`
  accepts `capital_per_sleeve` but the signal engine (`signals/engine.py`)
  doesn't yet call it. New sleeve engine runs daily but doesn't yet feed
  orders into the order placement path. This is the missing link that
  would make the multi-sleeve architecture actually generate orders.
- **MacroTilt universe refresh**: the static 3-large-cap-per-sector list
  is a deliberate v1. A more sophisticated version would dynamically pick
  top names by market cap + recent momentum.
- **Hedging engine auto-trigger from /halt**: when manual kill is set,
  we could auto-recommend a hedge; not implemented.

## File changes summary

| File | Action | Lines |
|---|---|---|
| `scripts/fundmanager-cron.sh` | create | 165 |
| `scripts/run_sleeves.py` | create | 250 |
| `scripts/trading-cron.sh` | edit | +15 |
| `algo-trading/sleeves/__init__.py` | edit (MacroTilt + helper) | +200 |
| `algo-trading/sleeves/__main__.py` | edit (import MacroTilt) | +1 |
| crontab | edit (3 new entries) | +7 |

**Net: +620 lines, 2 new scripts, 1 new sleeve class, 3 new cron entries.**

## Memory cross-references

- `fundmanager-architecture-v2-2026-06-14.md` — design
- `fundmanager-full-rebuild-2026-06-14.md` — previous session (all 6 phases)
- `fundmanager-cron-wiring-2026-06-14.md` — this file
