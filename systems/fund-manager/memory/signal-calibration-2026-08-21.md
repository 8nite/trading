---
title: "Signal Calibration (C1) — rank-transform, Platt, rank-IC weights"
date_modified: 2026-08-21
tags: [fund-manager, calibration, rank-transform, platt-scaling, rank-ic, weights, flag, rollback]
status: active
related: [backtest-lab-repair-2026-08-16, fundmanager-calibration-policy]
---

# Signal Calibration — Architecture C1 (2026-08-21)

Cross-sectional rank-transform + Platt scaling + quarterly rank-IC weight
recalibration. Behind `CALIBRATION_MODE` env flag (default **off** = legacy
weighted blend bit-identical, golden fixture regression in
`tests/test_calibration.py`).

## What was built

### `signals/calibration.py` (new module, pure functions — no sklearn/scipy)
- **Rank-transform**: cross-sectional `(rank-1)/(n-1)` per factor (fund/news/tech),
  average ranks for ties. Outlier value (e.g. 99.0) gets same rank as 2.0 →
  neutralizes dominance.
- **Platt scaling**: logistic regression via IRLS (Newton-Raphson), no sklearn
  dependency. `P(win) = sigmoid(a*composite + b)`.
- **Isotonic regression**: PAVA algorithm (numpy only). Selected only when
  label count > `CALIBRATION_ISOTONIC_THRESHOLD` (default 1000).
- **Rank-IC weights**: rolling 252d Spearman rank-IC per factor vs 5-10d
  forward returns → inverse-variance weighting → clip [0.1, 0.7] +
  renormalize to sum 1.0 (iterative clip-and-renormalize for strict bounds).
- **Cold start**: when labels < `CALIBRATION_MIN_LABELS` (default 200) →
  `INSUFFICIENT_LABELS` skip-code, uncalibrated (legacy) thresholds used,
  pipeline continues without fabricating probabilities.
- **Report artifact**: JSON + Markdown report in `output/calibration/` with
  calibrated thresholds as P(win), calibration curve (≥2 bins), factor
  weights, Platt/isotonic params. `calibration_report_latest.json/md`
  always kept current.
- **Artifact**: `data/calibration.json` — weights + Platt params + thresholds,
  loaded by `engine.py` when `CALIBRATION_MODE=on`.
- **Labeled data extraction**: reads from backtest repo mongo (port 27118,
  read-only) — joins signals (scores) to filled buy/sell order pairs.

### `signals/engine.py` (modified)
- `CALIBRATION_MODE` flag added (default off).
- `process_candidate(cal_ctx=...)`: when cal_ctx provided, uses pre-computed
  rank-transformed scores + calibrated weights + Platt P(win) + calibrated
  decision thresholds. When None (flag off), legacy blend unchanged.
- `_build_calibration_context()`: pre-computes raw scores for all candidates,
  rank-transforms cross-sectionally, loads calibration artifact, builds cal_ctx.
- `run_signal_pass`: calls `_build_calibration_context()` when
  `CALIBRATION_MODE=on`, passes `cal_ctx` to `process_candidate`.
- P(win) remapped to [-1,1] via `2*p_win - 1` for downstream compatibility
  (social overlay, dedup, debate, execution all unchanged).
- RANK_CONCENTRATION buy bar uses calibrated threshold when cal_ctx active.

### `scripts/fundmanager-cron.sh` (modified)
- Step 5b: runs `python -m signals.calibration --check` — logs calibration
  status (engaged with P(win) thresholds when on; skipped when off).

### Tests: `tests/test_calibration.py` (34 tests, all pass)
- VAL-FM-001: golden fixture regression (CALIBRATION_MODE=off bit-identical)
- VAL-FM-002: rank-transform neutralizes outlier (OUT not top-1 under RT)
- VAL-FM-003: Platt report artifact with P(win) thresholds + curve ≥2 bins
- VAL-FM-004: rank-IC weights [0.1, 0.7], sum 1.0, inverse-variance ordering
- VAL-FM-017: cold start skip-code + isotonic branch >1k labels
- VAL-FM-018: --check on/off engagement evidence

## Current fit state (2026-08-21)
- 109 labeled round-trips from backtest repo (58.7% win rate)
- Below `CALIBRATION_MIN_LABELS=200` → cold start (INSUFFICIENT_LABELS)
- Platt fit with lowered min (50) works: a=-4.32, b=2.33 — interestingly
  negative `a` (higher composite → lower P(win) in current data; may indicate
  mean-reversion effect or scoring inversion; needs more labels to confirm)
- Quarterly rank-IC recalibration runnable on demand via
  `compute_rankic_weights()` (needs factor/forward-return time series)

## Rollback
**One-line rollback**: `CALIBRATION_MODE=off` (or unset the env var).
The legacy weighted blend (0.20/0.30/0.50) runs bit-identical when off,
verified by golden fixture in `tests/fixtures/calibration/golden_legacy.json`.

## Commands
- Fit: `cd algo-trading && .venv/bin/python -m signals.calibration --fit`
- Check: `cd algo-trading && .venv/bin/python -m signals.calibration --check`
- Test: `cd algo-trading && .venv/bin/python -m pytest tests/ -k calibration`
- Dry-run: `CALIBRATION_MODE=on bash scripts/fundmanager-cron.sh --dry-run`
