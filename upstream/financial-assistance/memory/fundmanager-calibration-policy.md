---
title: "Fund Manager — Calibration Policy & Frozen-Param Registry"
tags: [policy, calibration, backtest, anti-overfit, algo-trading, do-not-retune]
date_modified: 2026-07-22
status: active
related: [[fundmanager-backtest-harness-2026-07-09]], [[fundmanager-profitability-2026-07-22]]
---

# Fund Manager — Calibration Policy (do NOT re-tune without re-sweeping)

> **Reminder to future-self / any agent:** the params below are SETTLED on evidence. Do **not** change them from a hunch, a stale memory note, or a single live trade. "Calibrating back and forth" wastes effort and risks overfitting. Every param change goes through the backtest harness FIRST (§1) and is recorded here (§3). The ATR "2.5 = +135%" myth (§4) is the cautionary tale — it was wrong and cost a full sweep to debunk.

## §1 — Backtest-first rule (the "is it working" gate)
Before flipping ANY live param in `execution/orders.py`, `execution/risk.py`, or `.env` that affects sizing / stops / exits:
1. **Run the matching sweep** in `algo-trading-backtest/`:
   - stops/targets → `setsid .venv/bin/python -m backtest.sweep_stops` (debate-bypassed, ~10–15 min, writes `sweep_stops_results.json`)
   - pos%/heat → `python -m backtest.sweep` (`sweep_results.json`)
   - full validation → `python -m backtest.run1y` / `run5y` (with debate, slow)
2. **Sanity-check the output before trusting it.** If any config shows wild churn (100s of orders) or large negative returns in a normal window, the bars aren't loading — the old `−76% / 272 orders` garbage. The barstore yfinance fallback (2026-07-22) prevents this; if it reappears, bars aren't fetching (check Alpaca SIP + yfinance).
3. **Accept only on risk-adjusted terms:** return ↑ AND (Sharpe ≥ OR maxDD ≤) AND turnover not exploding. A return-only win is noise.
4. **Prefer the plateau's conservative edge:** if a neighbor gives ~same return with less churn/risk, pick it (that's why ATR=3.0, not 2.5).
5. **After flipping live**, confirm the next 09:45 ET signal run actually fires signals (yfinance fallback holds) — that's the live "is it working" check. No signals = data path broken, not a strategy problem.

## §2 — Frozen param registry (do not re-litigate without the trigger)
| Param | Value | Settled by | Re-sweep trigger |
|---|---|---|---|
| ATR_STOP_MULTIPLIER | **3.0** | `sweep_stops_run2` (1y bull 23–24): +42.1% Sh2.59 DD5.9% 30 ord | a bear/volatile-window sweep (5y incl 2022) |
| ATR_TARGET_MULTIPLIER | **6.0** | same (R/R 2.0) | same |
| MAX_POSITION_PCT | **8.0** | `sweep_results` config D | a pos/heat re-sweep |
| MAX_PORTFOLIO_HEAT | **0.18** | `sweep_results` config D | a pos/heat re-sweep |
| RISK_PER_TRADE | 0.025 | legacy default — **NOT swept recently (OPEN)** | a dedicated sweep |
| hold_suitability | advisory | `inject.py` disables it for backtest; live now logs-only | N/A — math fixed; never re-enable as a hard block (it blocks 100% of ATR-bearing holds) |
| signal weights (news/tech/fund) | 0.20/0.30/0.50 | `.env` | a weights sweep (OPEN) |

## §3 — On every param change, record here: param · old→new · sweep file+window · acceptance verdict.
- 2026-07-22: ATR_STOP 4.0→3.0 · `sweep_stops_run2.log` (1y 23–24) · +42.1% Sh2.59 DD5.9% 30 ord beats 4.0 (+35.4%) and 2.5 (+42.4% but 4× churn).

## §4 — Anti-patterns (do not repeat)
- **ATR "2.5 = +135%" myth.** A memory note claimed stop 4→2.5 gave +135% relative. On-disk `run5y_rollup` used stop4 (+31.7%); the only 2.5 test (`sweep_stops.log`) was broken garbage. The 2026-07-22 sweep proved stop2.5 (+42.4%) ≈ stop3 (+42.1%) on return but 4× churn + worse risk. **Treat un-reproduced memory claims about param values as suspect until re-swept.**
- **Don't eyeball-tune from one live trade.** n=1 proves nothing (the grid analysis: 3-trade samples are noise). Single winner/loser ≠ signal.
- **Don't flip-flop.** If a param was just swept and set, leave it for a full market cycle unless a new sweep on a *different regime* contradicts it. Re-deriving the same answer each time is the wasted effort this policy exists to prevent.

## §5 — Open calibration work (do these via §1, not by guess)
- RISK_PER_TRADE sweep (never done in the recent harness).
- ATR stop3 re-validation on a bear window (stop3 chosen on a bull window only).
- Weights sweep (news/tech/fund currently hand-set) — **PARTIALLY ADDRESSED** by the new
  `CALIBRATION_MODE` flag + rank-IC recalibration (architecture C1, 2026-08-21).
  See `algo-trading/memory/signal-calibration-2026-08-21.md`. The rank-IC
  recalibration (`compute_rankic_weights()`) can compute data-driven weights
  from rolling Spearman rank-IC, but needs forward-return time series. The
  static weights (0.20/0.30/0.50) remain the default until rank-IC data is
  available and the flag is turned on.
- Winner-trimming logic + sell-side enablement — structural, not a param; build + backtest, don't tune.
