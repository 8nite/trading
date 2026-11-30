---
title: HSI 1-Year Baselines (M2) — sleeves fail promotion bar; trading_window config defect found
date_modified: 2026-08-24
tags: [hsi, backtest, baselines, sim-replay, full-backtest, iv-proxy, promotion, m2, settings-defect]
status: active
related: [hsi-multi-strategy-plan-2026-08-17, hsi-iv-proxy-and-snapshots-2026-08-23, mission-m1-data-foundations-2026-08-23]
---

# HSI 1-Year Baselines (M2) — 2026-08-24

Report: `artifacts/backtests/hsi-baseline-1y.md` + `hsi-baseline-1y.json`. Raw run outputs under `artifacts/backtests/m2-hsi-baseline/runs/`.

## Headline results

**sim_replay 365d × S1/S2/S4 × seeds {42,43,44}, realism v2 + exit-quality ON, journal-calibrated pessimistic slippage, S4 on the M1 IV proxy (`--iv-series data/processed/iv_proxy_history.jsonl`):**

| Sleeve | PF range (3 seeds) | Net range | All-seed verdict (net PF>1.3 ∀seeds) |
|---|---|---|---|
| S1 control | 0.23–0.24 | −8,861…−8,513 | NOT-PROMOTE |
| S2 spread | 0.11–0.14 | −1,238…−1,105 | NOT-PROMOTE |
| S4 ivsell | 0.69–3.02 | −166…+223 | NOT-PROMOTE (flips by seed; n=7–8 too small) |

The prior 63d numbers (S1 1.02 / S2 1.92 / S4 +305 @100% WR) were an artifact of a favorable window plus optimistic flat slippage. Under pessimistic fills over a year, premium-buying sleeves bleed; S4's edge is real-looking but seed-fragile with ~8 trades/year.

**full_backtest 1y:** as-found = 0 trades (config defect below). Corrected-window variant: **108 trades, 52.8% hit, Sharpe 1.27, PF 1.45, +0.250%/trade**, PUT-side carried profits; CLOSE_STOP carries all gross losses (−57.8pp vs takes +84.0pp); worst month 2026-07 (−10.3pp), best 2026-06 (+19.1pp). Hit rate replicates the 2026-07-13 doc (52.6%) almost exactly.

## CRITICAL footgun discovered: `strategy.trading_window` mis-nested in settings.yaml

Commit `afb81c8` (exit-quality layer A3, 2026-08-21) re-indented the `trading_window:` block so YAML nests it under top-level `exit_quality:` instead of `strategy:`. Consequences:
- `evaluate_trading_window()` sees an empty window list → refuses EVERY entry ("Outside permitted trading windows").
- Affects `full_backtest.py`, AND the LIVE runner (`run_signal.py:593`) — cron log shows 797 `time_window_blocked` warnings including passes inside configured windows since 08-21.
- No live trade lost yet only because every decision since then was NO_EDGE/CONVICTION_LOW anyway. But live entries are currently impossible even in allowed windows.
- Fix is a one-line re-indent of the block back under `strategy:` — M4-sanctioned settings change ONLY. Until fixed: any sim_replay/full_backtest entry-gated run shows 0 trades; don't misread it as "no edge".

M2 worked around it without touching the repo file via runtime injection wrapper: `artifacts/backtests/m2-hsi-baseline/full_backtest_windowfix_wrapper.py` (patches `load_settings` in both `hsi.config` and `full_backtest` namespaces — note `from x import y` binds early; patching one module is not enough).

## Other learnings

- Models snapshot/restore around every `full_backtest.py` invocation worked cleanly; archive at `m2-hsi-baseline/models-snapshot-check/hsi-models-snapshot-20260824T083223Z.tar.gz`; `hsi_model.metrics.json` pre/post hash `279238b8…`. Retrain side effect deletes `hsi_model_28d.joblib` each run (below-AUC) — restore brings it back.
- S4 tail coverage gap explained mechanically: proxy IV pctile < 0.75 from 2026-07-27 → gate correctly stops selling into low IV. Not a coverage bug.
- hsi pytest now has 2 data-drift-flaky tests (parquet grew via live collector to 2026-08-24): `test_val_hsi_002_seed_determinism` (rounded-PF collision on tiny default window) and `test_val_hsi_020_exit_quality_tunability` (retuned giveback params produce no exit change on new window). Pre-existing drift, not mission damage; 36/38 green.
- Heavy runs serialized with ISO timestamps in `runs/heavy-run-log.jsonl`; load polled <3.0 before each launch.
