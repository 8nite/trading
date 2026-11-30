---
title: M3 scrutiny round 2 repairs — serialization and FM count reconciliation
date_modified: 2026-08-27
tags: [m3, calibration, scrutiny, serialization, hsi, fund-manager, mongo-safety]
status: active
related: [m3-ranking-recommendations-2026-08-26, hsi-m3-calibration-sweeps-2026-08-26, fm-m3-calibration-sweeps-2026-08-27]
---

# M3 scrutiny round 2 repairs

## HSI serialization audit

`artifacts/backtests/calibration/hsi/audit-serialization.py` now compares
each interval with every earlier interval. The prior adjacent-only scan could
miss a nested run hidden inside a longer containing interval. The regression
tests in `calibration/hsi/test_audit_serialization.py` cover both containing
and exactly adjacent intervals. The current 70-run HSI log reports
`OVERLAPS: 0`.

## FM default database evidence

The protected database at `mongodb://localhost:27118/algo_trading_backtest`
was only read. Its current 18-collection count set is captured in
`artifacts/backtests/calibration/safety-snapshots/fm-db-counts-reconciliation.md`.
The original pre-snapshot had 243 `risk_snapshots`; the existing 400-day TTL
expired one historical document before the post capture, so the current live
count is 242. The original capture also had `llm_calls=0`, while the current
read-only count is 2. The canonical pre and post count files were reconciled
to this current read-only state and are byte-identical. Sentinel counts remain
`bt_daylog/bt_checkpoint/bt_equity_curve=753/753/753`, `orders=1400`, and
`signals=1805`. The original pre-capture and TTL explanation remain in git
history, `pre/fm-db-counts-original-20260826.txt`, and the reconciliation
record.

## Cross-system evidence

`artifacts/backtests/calibration/audit-serialization.py` was rerun after the
HSI audit repair and its output pair was regenerated. The resulting
`serialization-audit.json` and `serialization-audit.md` agree on 196 intervals
(MT4 86, HSI 70, FM 40), zero missing intervals, and `OVERLAPS: 0`.
