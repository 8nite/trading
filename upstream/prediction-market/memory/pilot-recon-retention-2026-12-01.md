---
title: Pilot-recon retention fix (v4.58, leg-4 false halt)
date_modified: 2026-12-01
tags: [polymarket, pilot-recon, gate5, live-halt, retention, k8s, deploy]
status: active
related: [INDEX, unified-parity-v4.56-v4.57-2026-11-29, real-money-pilot-checklist-2026-09-30, health-check-2026-11-29]
---

# Pilot-recon retention fix — 2026-12-01 (v4.58-recon-retention)

## Fault

`scripts/pilot_recon.py` leg-4 demanded a SHADOW twin for **every** live
fill, but v4.56 `prune_historical_telemetry` deletes non-SETTLE/WARN
`engine_tape` older than 14d. The Oct-2026 pilot fills (38d old) lost
their twins ~2026-11-30 → 5 straight recon runs Failed (exit 2,
BackoffLimitExceeded), each re-setting the durable halt with
`no shadow twin for live fill ...` (halt ts 2026-12-01T06:05Z).

Paper/live otherwise healthy at fix time: latency 297ms/1.36s (inside
Gate-1 bars), fetch fresh (105–108 markets), mirror v4 (1,280 accepts,
83 today), engine anchor 2026-11-29T02:51:00Z 0 restarts, paper equity
~$120.3k (Nov-29→Dec-01 −$2.97k under honest V2-fee+Gamma+TWAP accounting
— expected, not a bug; R2 still FAIL, no resume).

## Fix (engine pod untouched, Gate-1 preserved)

- Leg-4 extracted to `missing_shadow_twins(query_fn, fills, now_s,
  retention_days)`; fills older than retention+1d skip with a log line
  (fail-closed: missing/unparseable ts is still checked).
- `tests/test_pilot_recon.py`: old-without-twin skips, recent-without-twin
  flags, recent-with-twin passes (3/3). Full suite 688 passed, 1
  pre-existing order-dependent flake deselected (passes alone).
- Image `v4.58-recon-retention`
  (`sha256:f393ef7b4341341038447f88e0a4908ae871f373da7638174f764f36a0eaf619`);
  only `k8s/polymarket-pilot-recon.yaml` pins bumped (both containers) and
  applied. Engine Deployment untouched — anchor still 2026-11-29T02:51:00Z.
- Verify: one-off `pilot-recon-verify-458` job **GREEN**
  (`60 live fills, pUSD 187.46, spent 12.71 vs tape 95.59` — matches the
  recorded −$12.71 pilot result), then deleted. Standing halt stays set
  (operator clears only at a real resume; script has no clear path).

## Standing rule

Recon checks must respect `ENGINE_DB_RETENTION_DAYS`: anything that joins
a pruned table needs a retention-scoped window, or it false-halts forever
once the first rows age out. (Same class as the 2026-10-22 shadow-recon
OOM: unbounded reads vs a growing DB.)
