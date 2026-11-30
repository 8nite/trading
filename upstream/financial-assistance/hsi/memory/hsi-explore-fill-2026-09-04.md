---
title: HSI learning-budget explore fill — ~1 paper trade/day through NO_EDGE stretches (s5_explore)
date_modified: 2026-11-20
tags: [hsi, explore, paper-trading, no-trade, attribution, s5-explore]
status: active
related: [hsi-no-trade-limbo-v07u-2026-08-06, sleeve-registry, "[[hsi-eod-flatten-2026-10-19]]", "[[ai-team/2026-11-18-main]]", "[[ai-team/2026-11-19-main]]"]
---

# HSI explore fill (2026-09-04) — s5_explore

## Why
final_prob pinned ~0.49 (conf 0.01–0.02) since ~Aug 19: 283 NO_EDGE vs 44
CONVICTION_LOW skips in 14d, zero fills. No fills = no experience data to learn
from. Forcing S1 gates down to 1/day would trade pure noise under the S1 name
and corrupt M3/M4 attribution (S1 PF 0.3, evidence-backed null).

## What
Afternoon-run learning budget, separate sleeve:
- `strategy.explore_fill` in `config/settings.yaml` (`enabled`, `qty: 1`,
  `only_after_hkt: "14:00"`, `strategy_id: "s5_explore"`). Kill switch:
  `enabled: false`.
- `src/hsi/explore.py`: pure helpers (`day_lean`, `explore_direction`,
  `has_fill_today`, `today_decision_probs`) + assert self-check.
- `scripts/run_signal.py` §12b: fires only on HOLD with no SUBMITTED fill yet
  today. Bypasses ONLY the edge gates (band via `force_direction`, conviction
  by construction). Safety gates (event blackout, window, expiry, IV, risk
  blocks) all still apply. Fills journal as `s5_explore`, qty 1.
- Direction = day's strongest lean (max |final_prob − 0.5| across today's
  decision rows), fallback current run's prob sign.

## Attribution
S1 stats stay pure; dashboard groups `s5_explore` P&L separately with zero
dashboard changes (generic sleeve grouping in `lib/hsi.ts`). Monitor rows +
position monitor manage explore positions like any other.

## Gotchas
- HOLD-only: conviction-gated directional days get no explore fill. One-line
  change (`direction == "HOLD"`) if those days should also fill.
- Live verified 2026-09-04: dry-run clean; time gate correctly held at 09:12
  HKT; fire-path composition proven at prob 0.497 → PUT idea, qty forced 1.
  First real fill expected next HKT afternoon on a no-fill day.
- `tests/test_sim_replay_realism.py::test_val_hsi_003` fails on live-data
  seed-spread drift (unpinned sliding window) — unrelated, pre-existing class.

## Post-blackout ledger (11-16→11-18, first fills since 11-04)

- 11-16: forced CALL filled, EOD-flattened broker-confirmed −12 HKD (−8.39%),
  book flat. 11-17: forced PUT (HK.HSI261127P23400000 @228, DTE 10) filled,
  held overnight +34 unrealized — first overnight hold since the blackout
  (PUT sleeve holds by design, EOD-flatten is CALL-path only).
- 11-18: overnight PUT hit the +50% take rail at 03:00 UTC, broker-confirmed
  close 03:15 UTC at **+119 HKD (+52.2%)**, book flat (journal = pnl = 0 open).
  Running realized explore net ≈ +130 over 5 known fills (sidecar
  `explore_budget.json` still stamped 11-04 at s5_net +23.0 — refresh is the
  strategy's own write path, not a brief fix).
- 11-18 also first all-PUT s1 session (28/28 PUT, all sub-gate refusals on a
  −1.18% gap day, market-explained not stuck-blend); all-PUT count 1, no
  band-nudge trigger (needs ≥5 + backtest).
- 11-19: forced PUT (HK.HSI261127P22600000 @197, DTE 8, order 8601466) filled,
  held overnight −1 unrealized (−0.5%, 11 monitors, never near either rail) —
  second straight PUT-hold by design. Sidecar `explore_budget.json` self-healed
  via the strategy write path 09:00 UTC (`s5_net: 107.0, n=2` = −12 + 119
  reconciles); the stale-11-04 caveat above is resolved.
- 11-20: the 11-19 PUT resolved at the +50% take rail, broker-confirmed
  **+152 HKD (+77.2%)** — third straight PUT-hold-by-design win; see
  [[hsi-pnl-reconcile-s1-cap-2026-11-20]].
