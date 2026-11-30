---
title: "Fund Manager profitability pass — 2026-07-22"
tags: [algo-trading, profitability, bugfix, alpaca-sip, atr, var, hold-gate, dashboard]
date: 2026-07-22
status: active
related: [[2026-07-21]], [[fundmanager-backtest-harness-2026-07-09]]
---

# Fund Manager profitability pass — 2026-07-22

Triggered from trading-dashboard oversight session ("increase fund-manager profitability now that dashboard oversees everything"). Edits are in `~/financial-assistance/algo-trading/` (paper mode).

## Context verified (do not rediscover)
- **System was producing ZERO signals** (Jul 15–21): Alpaca paper tier blocks SIP bars; `signals/technical.py` `fetch_bars()` raised → `engine.py:112` `return None` for every candidate. Confirmed live.
- **Review cron is NOT broken** (memory `2026-07-20-w29-issue-scan` was stale): `scripts/algo-trading-review.sh:76` is correct; log shows `[2026-07-21 20:32] review Completed successfully`. Don't re-fix.
- Paper account 2026-07-21: equity $99,436, unrealized +$2,386, 48% deployed, 12 positions.

## Fixes applied (all verified: py_compile + functional)
1. **`signals/technical.py` — yfinance fallback in `fetch_bars()`.** Alpaca primary, yfinance weekly fallback on any failure/empty. Tested: AAPL/NVDA → 53 weekly bars; SMLR (delisted) → empty (correct). **Unblocks the entire signal engine at zero cost.** Highest-impact fix.
2. **`execution/risk.py` — `compute_var()` parametric path.** Was `NameError`: `_norm_ppf` was defined (indentation) *inside* `compute_var` AFTER its use, and the function's `return {...}` was orphaned after the misplaced `def`. Moved `_norm_ppf` to module level, restored return. Now returns dict (tested). `equity_report.py:63` + `risk.py:896-898` were silently getting None/exceptions.
3. **`execution/risk.py` — `check_hold_suitability()` units.** `atr` is WEEKLY; old code did `atr*sqrt(hold_days)*2` (scaling weekly vol by sqrt of days) → overstated swing ~sqrt(5), blocked nearly every hold. Fixed to `sqrt(hold_days/5)` (trading weeks). Verified: atr=2 swing $21.9→$9.8.

## Fix applied (behavior-preserving)
4. **`execution/orders.py` + `.env` — ATR knob wiring.** `orders.py:27` hardcoded `ATR_STOP_MULTIPLIER=4.0`; `.env:109=2.5` was **never read** (dead config; `strategy_version.get_live_atr_stop_multiplier()` exists but is never called from orders). Wired to `os.getenv(..., "4.0")`; set `.env` to `4.0` to **preserve current behavior**. Knob now actually works.

## DECISIONS RESOLVED (2026-07-22, sweep-driven)

### ATR_STOP_MULTIPLIER: flipped 4.0 → 3.0 (NOT 2.5). Target stays 6.0 (R/R 1.5 → 2.0).
Ran `backtest/sweep_stops.py` after porting a yfinance DAILY-bar fallback into `backtest/barstore.py` (Alpaca SIP-blocked → sweep previously produced garbage -76%/272 orders). Window 2023-07-09..2024-07-09, debate-bypassed, config-D caps (8%/18%), hold-gate disabled by inject:

| stop/tgt | return | Sharpe | maxDD | deploy | orders |
|---|---|---|---|---|---|
| **4.0/6.0 (was live)** | +35.4% | 2.46 | 5.88% | 74.7% | 25 |
| **3.0/6.0 (CHOSEN)** | **+42.1%** | **2.59** | **5.88%** | 79.7% | **30** |
| 2.5/6.0 | +42.4% | 2.55 | 6.28% | 79.7% | 128 |
| 2.0/6.0 | +42.2% | 2.57 | 6.52% | 79.4% | 113 |
| 2.0/4.0 | +35.9% | 2.43 | 6.42% | 77.5% | 85 |
| 1.5/4.5 | +31.5% | 2.18 | 5.79% | 72.3% | 120 |

**stop3 wins**: highest Sharpe, tied-lowest DD, +6.7% over stop4 at equal DD + equal low turnover. **stop2.5 debunked**: same return as stop3 but 4× churn (128 vs 30 orders) + worse DD/Sharpe. The old "+135% from 2.5" memory claim was an artifact, not real. Plateau at stops 2.0–3.0 (~+42%). **Caveat**: validated on a 1y bull window; the 5y run5y (+31.7%) used stop4 and spans the 2022 bear — re-run sweep on other regimes before treating stop3 as universally dominant. Files: `orders.py:27` default + `.env` ATR_STOP_MULTIPLIER both = 3.0.

### Hold-suitability gate: made ADVISORY in live (`risk.py` run_all_checks).
Confirmed `backtest/inject.py:70` ALREADY disables `check_hold_suitability` with a comment describing the exact bug I found ("scales daily vol by sqrt(30)... blocks 100% of 30-day holds"). So the validated runs had the gate OFF; live had it ON (return-killer). `run_all_checks` now evaluates + logs it but does not block. Combined with the earlier units fix (sqrt(weeks)), it's correct AND non-blocking — moves live toward the validated config.

### Also done for the sweep
- `backtest/barstore.py`: added `_fetch_yfinance()` daily-bar fallback (Alpaca SIP → yfinance), cached to Mongo like the Alpaca path. This is what made the sweep trustworthy (smoke went from -76% garbage to +3%/2mo sane).

## Open profitability levers (not yet addressed)
- Sell-side disabled (`engine.py:293-294`) — only -12% auto-exit / bracket can close.
- No winner trimming (MAX_POSITION_PCT enforced only at order time; CRS 5.9%, SEIC 5.3%, NFG 5.1% live).
- Thesis-intact override lets losers run (`risk.py:214-242`: fund_score>0 blocks -12% exit).
- Orphaned modules not in live order path: sleeves (`sleeves/__init__.py`), circuit breakers (halt only, never trim — `risk/circuit_breakers.py`), vol/corr sizing (`risk/sizing.py`).
- `walk_forward.py` PARAM_GRID tunes low-impact knobs only (omits ATR_STOP/RISK_PER_TRADE/HEAT).
- Cash drag 48% (capital starvation from wide stops + held-ticker pre-filter + 30d cooldown + max 2 buys/day).

## Method notes
- `algo-trading-backtest/` is a FULL COPY of the repo (symlinked `.venv`), with `backtest/` harness + run logs. Stop-sweep = `backtest/sweep_stops.py` (rebinds `_o.ATR_STOP_MULTIPLIER` per config, debate-bypassed, config-D caps).
- Barstore cache collection: `bt_daily_bars` (per-ticker `bars` + `window`); only refetches missing tickers from Alpaca.
