---
title: HSI learning-budget explore fill — ~1 paper trade/day through NO_EDGE stretches (s5_explore)
date_modified: 2026-09-04
tags: [hsi, explore, paper-trading, no-trade, attribution, s5-explore]
status: active
related: [hsi-no-trade-limbo-v07u-2026-08-06, sleeve-registry]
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
