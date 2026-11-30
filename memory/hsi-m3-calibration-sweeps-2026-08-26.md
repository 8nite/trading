---
title: HSI M3 Calibration Sweeps — S4 delta repositioning is seed-stable, conviction gate dominates
date_modified: 2026-08-27
tags: [hsi, calibration, m3, sim-replay, full-backtest, iv-gate, conviction-gate, sweeps, sleeve-registry]
status: active
related: [mission-trading-systems-2026-08-22, hsi-multi-strategy-plan, mission-m1-data-foundations-2026-08-23, hsi-iv-proxy-and-snapshots-2026-08-23]
---

# HSI M3 Calibration Sweeps (feature m3-hsi-sweeps, 2026-08-26)

Evidence root: `trading-dashboard/artifacts/backtests/calibration/hsi/` (axes.md is the master doc; committed at `ecc3d58`).

## What ran

47 sim_replay combos (full-year `--period 365`, frozen parquet+journal via new flag-gated `--hsi-history/--journal-dir`) + 12 three-seed runs + 4 full_backtest variants. The repair follow-up reran five affected rows, for 70 heavy runs logged ISO start/end (`logs/heavy-run-log.jsonl`, audit prints OVERLAPS: 0). Every full_backtest invocation took its own models snapshot→run→restore cycle; live `data/models/` byte-identical to mission start after the feature.

## Results that matter

1. **S1 and S2 are confirmed dead on this realism model** — best swept PF 0.305 (stop −35%) and 0.331 (deltas 0.40/0.20). Evidence-backed nulls; do not spend M4 effort there.
2. **S4 delta repositioning is the finding of the campaign**: credit spread at long −0.10Δ / short −0.20Δ passes ALL seeds {42,43,44} at PF 11.25/8.36/9.52 (net +363..+439), vs the live −0.20/−0.30 pair which flips by seed (PF 5.01/0.69/2.69 — the 2026-02-16→03-10 force-close decides seed outcomes). Mechanism: further-OTM strikes put the risk window out of reach of that single event. **Caveats: n=7–8 trades/year (below n≥24 floor), IV-proxy-driven gate (r=0.61), BS synthetic pricing.** Promotion decision belongs to M4.
3. **Repair finding: the S4 reduce band is reachable and proportionally modeled.** The old PF 0.07 result was invalid because the branch rejected every value below the block threshold. Replayed `[0.60,0.75)` and `[0.70,0.75)` rows now admit the intended half-size entries at PF 3.426 and 4.607 (n=7 each); a paired size 1.0/0.5 probe produced the same schedule and identical per-trade P&L percentages. The hard 0.75 block remains load-bearing for the live-gate baseline.
4. **full_backtest: the conviction gate (min_confidence 0.15) dominates combine thresholds**: 102→32 trades, hit 51→62.5%, Sharpe 1.44→3.02, PF 1.59→1.76. Thresholds 0.52/0.54 are inert under the gate (identical trade set) — no reason to touch signal_threshold in M4.

## Code changes (hsi repo, commit `5a47573`)

Additive flag-gated sweep axes in `scripts/sim_replay.py` (defaults == pre-M3 literals; bit-exactness proven vs pre-change anchor, sha256 `a532c77d…`) + `tests/test_sim_replay_m3_axes.py` (7 tests; suite 45 passed). Live runner does not import sim_replay; cron untouched.

## Gotchas for future workers

- The parquet gains intraday bars from the 15-min futures poller and the journal grows during HKT hours — any long campaign MUST pin both (frozen copies under `data-frozen/`) or results will drift mid-campaign (this bit the first anchor comparison).
- min-hold/noise-band exit-quality knobs are structurally inert on daily bars (hold_minutes = days×390 always exceeds thresholds; noise band requires hold <3h). Only giveback-arm moves anything, barely.
- Repair follow-up: S1 close-side TAKE fills now use `entry × (1 + take_pct)`; regenerated take=0.40 and take=0.75 rows show 1.40× and 1.75× trigger fills respectively. The default take=0.50 behavior remains unchanged.
