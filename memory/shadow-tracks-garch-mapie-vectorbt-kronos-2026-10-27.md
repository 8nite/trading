---
title: Shadow tracks — HSI GARCH+MAPIE, vectorbt sweeps, Kronos baseline (2026-10-27)
date_modified: 2026-10-27
tags: [hsi, shadow, garch, mapie, vectorbt, kronos, polymarket, fund-manager]
status: active
related: [hsi-profitability-review-2026-10-19, fm2-core-harness-readiness-2026-08-27, polymarket-mirror-panel-2026-10-26]
---

# Shadow evaluation tracks (read-only, no live wiring)

User approved "do all in order" for the $0-cost tracks from the 12-repo benefit review.

## Track 1 — HSI GARCH + MAPIE shadow ✅ real libs

Script: `~/financial-assistance/hsi/scripts/shadow_garch_mapie.py`
Deps installed into HSI `.venv`: `arch 8.0.0`, `mapie 1.6.0` (+statsmodels).
MAPIE 1.x API break: `MapieRegressor` GONE. Use
`mapie.regression.regression.SplitConformalRegressor` /
`mapie.regression.time_series_regression.TimeSeriesRegressor`.

Result on 2534 HSI daily bars (2016→2026-10):
- GARCH(1,1) ann vol forecast **0.1955**, rv20 percentile 0.525 → regime MID.
- MAPIE SplitConformal-90: coverage **0.935** (nominal 0.90, slight overcover, honest), width 0.051, n=378.
- Fallback (pre-MAPIE) undercovered 0.55 — kept as proof the conformal layer matters.
- Output: `/tmp/opencode/hsi_shadow_garch_mapie.json`.
- Open issue: shadow gate (`width > 2σ → HOLD`) fires almost always (0.051 vs 2σ≈0.024). Needs calibration against walk-forward Brier before any `decision.py` use. Do NOT wire yet.

## Track 2 — vectorbt-style dense sweeps (partial ⏳)

Script: `/tmp/opencode/vectorbt_sweeps.py`. Output `/tmp/opencode/vectorbt_sweeps.json`.
`vectorbt 1.2.0` installed into HSI venv 2026-10-28; re-ran with `via=vectorbt` —
numbers identical to pandas fallback (best cw 0.042 @ floor 0.80, proxy labels),
proving the fast path is wired correctly for the real port.

A) FM-style floor sweep 0.50–0.80 step 0.01 on HSI momentum PROXY labels
   (NOT FM truth — mirrors `signals/replay.py` floors):
   best cw_return 0.042 at floor 0.80 (n=460, WR 53.3%). Proxy only.
   Real move: port grid to FM `replay labels + walk_forward` + engine fills.
B) Polymarket tape (24,081 micro-bet BUY rows, meta threshold stale 6c vs live 10c):
   mean edge 26.3c, p50 25.1c. Threshold tradeoff 5c→100%, 10c→89%, 15c→76%,
   20c→62%, 30c→38%.
   Size mix: **24,072 @5sh vs 9 @10/15sh** — the edge ladder was effectively
   inactive over this history slice (old regime). Don't claim ladder EV from this tape;
   per-fill EV by bucket needs fill→settlement join (next step).

## Track 3 — Kronos shadow (model RAN ✅, verdict: hold_shadow)

Script: `/tmp/opencode/kronos_real.py` (single origin) + `/tmp/opencode/kronos_walk.py`
(10-origin walk-forward). Outputs `/tmp/opencode/kronos_real.json`, `kronos_walk.json`.
- Naive 5d-drift baseline (30 origins × h1..5): MAE 293.7, dir-hit **0.43**.
- Kronos-mini (4.1M, CPU, s=8) single honest origin 2026-10-20: MAE 221 vs
  naive 685 → looked like a win on n=5 (anecdote).
- 10-origin walk-forward (s=1, origins 2026-08-14→2026-10-20, h=1..5):
  kronos **MAE 744.5, hit 0.28** vs naive **MAE 340.8, hit 0.50** →
  `hold_shadow`. Zero-shot mini loses systematically on HSI daily; single-origin
  win was luck. Next (opt-in): finetune pipeline in repo (`finetune/`) on HSI
  history, or drop. No blend use.
- Deps: isolated `/tmp/opencode/kronos_venv` (torch 2.14.1+cpu); parquet dodge:
  venv lacks pyarrow (wheel stalled) so scripts read `/tmp/opencode/hsi_tail500.csv`
  exported from the HSI venv.

## Promotion gates (all tracks)

None of these touch live (`decision.py`, `replay.py`, `strategy.py`, crons)
until: frozen-belief walk-forward shows Brier/cw improvement + n≥24 +
friction-aware recheck, per M4 rules.
