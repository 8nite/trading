---
title: HSI profitability levers — regime filter, EOD accounting fix, MiroFish collection
date_modified: 2026-11-14
tags: [hsi, profitability, regime-filter, calibration, exits, mirofish, measurement]
status: active
related: [hsi-mirofish-gate-news-actionability-2026-11-14, hsi-eod-flatten-2026-10-19, hsi-event-gating-upgrade, sleeve-registry]
---

# Profitability levers (2026-11-14 analysis → implementation)

## Analysis (journal 06-05→11-06, n=42 closes + 2,096 decisions)

- Lifetime **−724 HKD, expectancy −17/trade, WR 42.9%**. s1_control 10 trades
  −1,030; s5_explore 32 trades **+306** (only profitable sleeve).
- Exits: STOP 14/14 lost (−2,550, median hold 20h — genuine adverse moves,
  not noise); TAKE 6/6 (+1,506); TRAIL 7/7 (+301); EOD 4 (+72).
  Worst 6 closes all s1 PUT stops Jun–Aug (−2,030).
- Entries: 81.5% HOLD; directional fires hit **34%** next session.
- Signal 1d→7d IC: final −0.10→−0.34, model −0.15→−0.23, ta/futures
  negative, news −0.07→+0.04 (noise), **macro +0.17…+0.21 at every horizon**
  (sole stable carrier). Model monthly IC: −0.27 Sep / −0.17 Oct /
  **+0.79 Nov** (regime-unstable, not uniformly bad).
- Killed hypothesis: agreement-gated sizing — split-agreement fires hit 46%
  vs 30% weak/majority. NOT implemented.
- MiroFish HSI: zero real runs (2 dry-runs). FM pilot t1 n=9 brier 0.248 vs
  0.266 baseline (weak +, tiny n), t5 worse.

## Implemented

1. **Regime-adaptive model weight** (`src/hsi/regime.py`, wired in
   `scripts/run_signal.py` §9a, config `strategy.regime_filter`): trailing
   20-session model IC → scale 1.0 if IC ≥ −0.05 else clip(1+3·IC, 0.25, 1).
   Only shrinks, cold start = status quo, scaled weight journaled.
   Live check 11-14: IC +0.160 → scale 1.0 (recent evidence healthy).
   Tests: `tests/test_regime.py` (6 pass).
2. **CLOSE_EOD accounting fix** (`src/hsi/pnl.py` `_CLOSE_ACTIONS` + regression
   test): EOD-flatten closes (11-04 +115 etc.) were invisible in realized P&L.
3. **MiroFish collection armed + seed fix**: HSI rehearsal cron
   `MIROFISH_ENABLED=0→1` (weekday 06:00); sidecar UP (36 sims), FM resolver
   green (61/61). First live run failed at prepare — 0 graph entities because
   the 3d news window was empty after the outage (`news_count: 0`, 809B seed).
   Fixed `scripts/mirofish-rehearsal.py build_seed()` with a stale-flagged
   fallback to the most recent 12 rows (6.8KB seed); verification re-run fired
   11-14. Second run: entities extracted, sim ran, but report step exceeded
   the 90min budget → cron tuned to `MIROFISH_MAX_ROUNDS=6` +
   `MIROFISH_TIMEOUT_MIN=120` (collect-only depth; consistency over richness
   for Brier purposes). Third run: sim stalled with zero progress — root cause
   found in sidecar API (`/start` docstring): HSI driver omitted
   `wait_for_commands`, defaulting true = waits for interactive frontend
   commands forever in headless cron (FM passes false). One-line fix applied.
   Fourth run: sim completed 6/6 rounds in 18s — but the driver polled
   run-status on the "status" field, which that endpoint never returns (only
   "runner_status"), burning the budget on a finished sim (FM poll already
   handles this via status_key). Same status_key fix applied. Fifth run
   11-14 20:19 UTC: FIRST GREEN — status ok, verdict sentiment +0.85 /
   panic 0.25 / vol high / conf 0.65, gate normal, ingested + traced +
   opportunity hook posted (stale-seeded, pipeline proof only).
   Gate stays shadow; first evaluable verdicts land next week.
4. Lever 3 verified standing (EOD on, PUT+CALL open, 4 EOD closes); lever-2
   stop-width tuning rejected (20h median holds + breakeven math).

## Open

- `test_val_hsi_003_pessimistic_slippage_sweep` fails on pristine settings too
  (sliding-window replay data) — pre-existing, unrelated.
- Re-verify EOD asymmetry + regime filter at n=50 decisions.
- Promotion path for MiroFish sizing: walk-forward Brier vs baseline ≥20 sessions.
