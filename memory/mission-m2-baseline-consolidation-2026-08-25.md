---
title: Mission M2 baseline reports consolidation & closing QA
date_modified: 2026-08-25
tags: [mission, backtest, m2, mt4, hsi, fund-manager, serialization, safety-invariants, qa]
status: active
related: [mission-trading-systems-2026-08-22, mission-m1-data-foundations-2026-08-23, hsi-baselines-1y-2026-08-24, hsi-trading-window-fix-2026-08-24]
---

# M2 Baseline Reports Consolidation (feature m2-reports-consolidation, 2026-08-25)

Closing QA feature for milestone `m2-baselines`. All three M2 reports
(`artifacts/backtests/{mt4,hsi,fm}-baseline-1y.md`) were verified end-to-end
against their JSON artifacts, the MT4 ledger, live Mongo/k8s/cron state, and
each other. No heavy runs were launched (load gate 9+ all session).

## Verification results (all PASS)

- **Report completeness (VAL-BTR-001)**: headline tables, degradation
  disclosure, loss concentration (per-symbol/sleeve/position + monthly nets +
  MT4 max-DD windows), and priors comparison present in all three. Added an
  explicit "Degradation disclosure" label to the MT4 report §4 (it had the
  content under different wording) so keyword-based validators find it.
- **Numbers artifact-matched (VAL-BTR-002)**: aggregate net/trades recomputed
  from chunk rows for 5/5 symbols (exact); PF recomputed from gross figures;
  engine aggregates spot-checked from `runs/*.api.json.gz`; HSI seed tables
  re-read from `baseline-seed{42,43,44}.json`; FM numbers vs metrics/detail
  JSONs; SPY +22.25% recomputed live from `bt_daily_bars` (610.85→746.77).
- **Drift found & fixed**: MT4 report §5 monthly bullets said XAUUSD June MTM
  ≈ −8,396 but the JSON says **−8,444.08** — corrected with basis wording.
  Filled a `bars≈?` placeholder in §7 (BTCUSD = 7,141 H1 bars). Noted that
  `aggregates.json` / `campaign-summary.json` named in §8 don't exist on disk
  (the authoritative artifact is `mt4-baseline-1y.json`).
- **Nightly-cron hash drift is expected**: `US_Dollar_Index_..._M1.csv` sha
  changed since campaign time ONLY by appended post-window rows (mtime =
  nightly rewrite; last in-window row 2026.08.21 23:59 intact). BTCUSD source
  still matches. Campaign-time hashes remain the VAL-BT-010 record; explained
  in the report's consolidation note.
- **Serialization (VAL-BTR-005)**: joint cross-system audit of 45 M2 heavy
  runs (35 MT4 interval files + 8 HSI heavy-run-log entries incl. the
  trading-window-fix verification run + 2 FM log headers): **OVERLAPS: 0**.
  Machine-readable: `artifacts/backtests/m2-serialization-audit.json` (has a
  copy-paste recomputation script). FM intervals touch exactly at 02:55:48Z.
- **Safety invariants (VAL-BTR-003)**: configmap resourceVersion still
  `23655685`; crontab identical to preservation record; FM default DB
  753/753/753/1400/1805 unchanged; `git diff k8s/` shows only the pre-mission
  image-tag edit; financial-assistance settings.yaml delta = pre-mission v07y
  flip + sanctioned committed fix 579e8b6; engine diff limited to the
  csv-loader WTI alias carve-out (backup file beside it); `algo-trading/.env`
  untouched. Each report now carries its own consolidation safety note.
- **M1→M2 integration**: WTI gap chunks traded (c4/c5 closed trades inside
  former gap; c0–c3 entries-but-no-exits disclosed), merged CSV has rows on
  gap spot dates, S4 used flag-gated IV proxy for full-year coverage
  (r=0.6085 n=54 documented), no report claims real-IV or un-degraded feed
  coverage where proxy/backfill/degraded modes were used.

## Gotchas for future workers

- The three M2 reports each embed a "consolidation verification note"
  (2026-08-25); later features should extend those notes rather than rewrite
  headline tables.
- `$ART/fm-*-metrics|equity-curve.json` are byte-identical copies of the ones
  in `m2-fm-baseline/`; the `-detail.json` pair exists only in
  `m2-fm-baseline/`.
- HSI models dir hashes match the M2 snapshot manifest 6/6 as of this pass
  (`hsi_model.metrics.json` = 279238b8…).
