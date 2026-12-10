---
title: Equity daily rollup + retention preserves day-lasts (engine v4.61/v4.62) — 2026-12-10
date_modified: 2026-12-10
tags: [polymarket, engine, equity, retention, api]
status: active
related: [INDEX, equity-audit-2026-09-22, pilot-recon-retention-2026-12-01, unified-parity-v4.56-v4.57-2026-11-29]
---

# Equity daily series for dashboard 7d/30d P&L

Dashboard paper card needed true 7d/30d P&L; the raw equity curve cannot
supply week-old baselines (see dashboard-side record
`memory/polymarket-paper-window-pnl-2026-12-10.md` in trading-dashboard).

## Changes (v4.61-equity-daily → v4.62-equity-retention, deployed 2026-12-10)

- `EngineRepository.equity_daily(days=32, now=None)` in `engine/storage.py`:
  last sample per UTC day over trailing days —
  `ts IN (SELECT MAX(ts) ... GROUP BY date(ts,'unixepoch'))`, ascending.
- `GET /api/engine/equity?daily=1&days=N` in `api.py` (N 1..366, default
  32; invalid → 400). Without `daily`, behavior is unchanged
  (newest-window `?limit=`, max 100000). Old consumers unaffected.
- `prune_historical_telemetry`: equity delete now excludes each UTC day's
  last sample (`ts NOT IN (SELECT MAX(ts) WHERE ts < cutoff GROUP BY
  date(...))`) — day-lasts are kept indefinitely (~1 row/day); intraday
  samples past `ENGINE_DB_RETENTION_DAYS` (14) still deleted in bounded
  batches. Tape pruning unchanged.

Tests: `test_equity_daily_last_point_per_day` (test_api),
prune test updated in test_unified_parity (intraday old-day sample deleted,
day-last preserved). Full suite 692 passed (1 sigkill flake re-passed
standalone).

## Ops notes

- Deployed images: `v4.61-equity-daily` then minutes later
  `v4.62-equity-retention` (`sha256:a98ce225…`); pins bumped in
  `k8s/polymarket.yaml` (2 refs) + `k8s/polymarket-fetch.yaml`.
  Rollouts Ready 1/1, recovery clean (ticks flowing, latency green).
- Pre-v4.62 day-lasts before 2026-11-26 were already pruned — unrecoverable
  from `engine_equity`. A full 30d daily span exists from ~2026-12-26.
- Live verify: `?daily=1&days=32` → 15 points (Nov 26 23:59:59Z …
  Dec 10), ~2.6s via public ingress. Dashboard 7d tile exact; 30d tile
  intentionally null until span ≥29d (dashboard-side coverage rule).
