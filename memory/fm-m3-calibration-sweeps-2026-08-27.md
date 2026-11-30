---
title: FM M3 calibration sweeps — fast-mode axes complete
date_modified: 2026-08-27
tags: [fund-manager, fm, calibration, m3, backtest, sweeps, mongo-safety]
status: active
related: [mission-trading-systems-2026-08-22, profitability-research-round2-2026-08-14, fund-manager-day-trade-guard-2026-08-20]
---

# FM M3 calibration sweeps

Feature `m3-fm-sweeps` completed the fast calibration campaign against the
exact M2 window **2025-07-01 → 2026-06-30**. Evidence is under
`artifacts/backtests/calibration/fm/`: `axes.md`, 28 JSON sweep results in
`sweeps/`, the serialized per-run logs in `logs/`, and the campaign driver and
state files.

## Coverage and safety

- 28 planned final runs completed successfully: decision thresholds (BUY
  0.30/0.40/0.45 and STRONG 0.60/0.65), fund:tech ratios
  0.6:0.4/0.5:0.5/0.4:0.6, `MAX_BUYS_PER_DAY` 2/3/4/6,
  trailing/chandelier parameters, `RANK_MIN_MARGIN` 0.05/0.15/0.25, and
  `REGIME_TREND_GATE` on, with explicit off control.
- Every final command uses a distinct `MONGO_DB=mission_m3fm_*` scratch
  database and `BACKTEST_SKIP_DEBATE=1`. The five dotted-name preflight
  attempts were rejected by Mongo before collection access and were retried
  with sanitized scratch names; both attempts remain timestamped in the audit
  log. One separate interrupted attempt is also bounded and documented there.
- All 40 recorded intervals have ISO start/end markers and the campaign
  serialization audit is **`OVERLAPS: 0`** (34 successful replays plus the
  documented rejected/interrupted attempts). No chunks were used because each
  fast replay covered the full year.
- The existing redacted `artifacts/backtests/calibration/safety-snapshots/pre/`
  snapshot from 2026-08-26T05:44Z was used as the pre-state reference and was
  not re-taken. The protected FM sentinel counts remained
  `753/753/753`, orders `1400`, signals `1805`.

## Scrutiny repair (2026-08-27)

The FM fast-mode replay path was repaired after scrutiny found two aliasing
hazards:

- `backtest.inject.install()` now assigns a named deterministic stub directly
  to both `signals.news.get_news_score` and `signals.engine.get_news_score`,
  then asserts the engine binding returns score `0.0`, zero articles, and the
  `backtest_no_historical_news` source. This prevents an already-imported
  engine from reaching live yfinance news.
- `backtest.sweep_cal._wrap_thresholds()` now also replaces
  `signals.engine.get_order_type` with the parameterized STRONG bar, including
  the original risk-on `-0.10` offset. Focused coverage is in
  `tests/test_sweep_cal.py`.

All six threshold variants were rerun in isolated scratch databases with
`BACKTEST_SKIP_DEBATE=1` over `2025-07-01..2026-06-30`; their JSON artifacts
and command/interval logs were refreshed. Metrics stayed equal to the prior
rows because no trade in this window fell into the formerly incoherent routing
band. The required post count snapshot is at
`artifacts/backtests/calibration/safety-snapshots/post/fm-db-counts.txt`.
The original pre-capture had 243 `risk_snapshots` and `llm_calls=0`; one
document expired naturally under its existing TTL before the post capture,
leaving the read-only live count at 242, while the live `llm_calls` count was
2 at reconciliation. The canonical pre file was reconciled to the current
live state so pre/post are now byte-identical; the original capture and
rationale are recorded in
`artifacts/backtests/calibration/safety-snapshots/fm-db-counts-reconciliation.md`.
No replay targeted or wrote to the default database.
## Findings

- The strongest raw result is chandelier ATR×5: +54.37%, PF 6.318, 22
  closed trades, but it is below the `n >= 24` ranking floor.
- The chandelier `CHAN_MIN_GAIN=0.05` run has +36.12%, PF 2.247, and 42 trades,
  making it the principal sample-size-eligible exit candidate for the ranking
  feature. The live-flags anchor remains +39.05% with PF 3.556 and 33 trades.
- The combined threshold probe BUY 0.38 / STRONG 0.65 reached +25.49%, PF
  3.863, but only 15 trades. Lower BUY bars preserved more trades; higher BUY
  bars and rank margins quickly reduced sample size.
- Rank-IC recalibration was **skipped**: `extract_labeled_data()` found 18
  labels, below `CALIBRATION_MIN_LABELS=200`, and
  `fit_calibration()` returned `uncalibrated / INSUFFICIENT_LABELS`.

Absolute returns remain subject to the M2 replay limitations: news is zeroed
and fund/tech weights are renormalized, non-price context is not point-in-time,
and all results are debate-skipped. Ranking and any M4 decision must apply the
sample-size floor and re-run the selected candidate with debates.
