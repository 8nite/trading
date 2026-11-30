---
title: WTI M1 gap backfill — merged canonical CSV + engine wiring
date_modified: 2026-08-23
tags: [wti, m1, backfill, dukascopy, tradingchart, csv, backtest-data]
status: active
related: [mission-trading-systems-2026-08-22.md, INDEX.md]
---

# WTI M1 gap backfill (2026-08-23, mission M1)

## What exists now

- `$MERGED` = `~/signal-algo-trade/WTI_GMT+0_NO-DST_M1_merged.csv` — ONE continuous
  canonical WTI M1 series 2025-03-02 → present (~492k rows). Built from
  `US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv` ∪ Dukascopy gap fill (2025-05-27→2026-04-01)
  ∪ `WTI_GMT+0_NO-DST_M1.csv`. Both originals untouched (hashes in
  `trading-dashboard/artifacts/backtests/preservation-record/wti-csvs.sha256`).
- Toolchain: `~/signal-algo-trade/scripts/wti-backfill/` (stdlib python; uv venv with pytest).
  CLI: `backfill` (idempotent fetch+merge), `validate` (full data-quality gate → PASS),
  `seam --dates ...` (2026 feed-basis measurement), `holes2026` (2026-region hole inventory,
  read-only disclosure tooling). Cache: `~/.cache/wti-backfill/`.
- Engine: `WTI` in `~/tradingchart/server/services/csv-loader.js` now maps to the merged file
  (backup `csv-loader.js.pre-wti-merge-20260823` next to it; applied via
  `systemctl --user restart tradingchart.service`). WTI26/WTIMAY26 unchanged.
- Report: `trading-dashboard/artifacts/backtests/m1-report.md` §W1–W8 (reproduction commands inside).

## Key facts (do not rediscover)

- **Jetta raw endpoint decode**: `times`=cumulative minute-offset deltas; OHLC=same-field
  chained int deltas → scalar+cumsum×0.001; volumes are per-bar ×1e-6, NOT cumulative.
  Calibrated bit-exact vs dukascopy-node on 2025-11-14.
- **Single-day dukascopy-node calls return 0-byte files** (known bug): use ≥3-day windows or
  the jetta endpoint. Multi-month bulk works fine (~294k rows in ~5 min).
- **Feed-absent minutes are normal** for this instrument: ~19–26 min/day missing as scattered
  zero-tick gaps (present in the pre-mission verified files too). Maintenance break = CME
  17:00–18:00 ET ⇒ missing hour 21:00 GMT (DST) / 22:00 GMT (winter).
- **Three volume bases coexist** (documented, never normalize): Dukascopy units (gap rows,
  ~100–170× larger), signal-api tick volume (2026 file), lots-ish (2025 file, ≈1/135 of duka).
- **2026 basis seam**: 2026 feed prints LOWER than Dukascopy by −4.81 (Apr 1) decaying to
  −0.60 (Jul 15); time-varying; NO adjustment anywhere.
- **Nightly 02:00 cron** (`sync-signal-api-bars-to-csv.mjs`) atomically rewrites the 2026
  file from signal-api; re-run the backfill CLI to fold new tail minutes into `$MERGED`.

## Gotchas

- **2026-region hole inventory (FULL disclosure, VAL-DATA-021 fix 2026-08-24)**: the live
  2026 signal-api feed lost minutes on 45/99 weekdays in Apr–Aug 2026 (~16,020 min, elapsed
  convention; 44 days / 15,963 min strict) — recurring 05:59→12:20 May band, big holes
  2026-08-19/20, micro-dropouts 23:5x. All inherited verbatim by `$MERGED` (merge innocence
  byte-proven); jetta HAS the data; do NOT backfill the 2026 region (basis-offset risk at
  hole boundaries). Full per-hole windows: `m1-report.md` §W3a,
  `preservation-record/wti-backfill-breaks.json → holes_2026_disclosure`,
  `preservation-record/holes-2026.json`. Re-derive:
  `cd ~/signal-algo-trade/scripts/wti-backfill && .venv/bin/python -m wti_backfill.cli holes2026`.
  M2 WTI chunks over Apr–Aug 2026 will see these missing bars — treat as known feed gaps.
- The live 2026 file's older named outages (2026-04-02 morning, 2026-05-13 morning) are part
  of that same inventory, not separate events.
- `US_Light_Crude…csv` first row is 2025.03.02 **23:00** UTC (Sunday open) — don't expect
  midnight starts; sessions open at 22:00/23:00 GMT.
- `python3 -m pytest` doesn't exist system-wide (PEP-668); use the tool's `.venv`.
