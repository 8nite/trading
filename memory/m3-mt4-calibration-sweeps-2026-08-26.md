---
title: MT4 Calibration Sweeps — m3-mt4-sweeps
date_modified: 2026-08-27
tags: [mt4, backtest, calibration, sweeps, m3, remote-replica, ledger]
status: active
related: [remote-engine-replica-2026-08-25, mission-m2-baseline-consolidation-2026-08-25, mt4-social-unknown-position-close-2026-08-24]
---

# M3 MT4 Calibration Sweeps (feature m3-mt4-sweeps)

**Status: COMPLETE with traceability repair, 2026-08-27.** The canonical evidence set contains
86 unique MT4 runs on the sanctioned replica (`herbert@192.168.50.232` port 3100,
executor=remote-replica), serialized one-at-a-time, with serialization audit **OVERLAPS: 0**.
The twelve completed SPX500 attempts whose directories were overwritten by the historical
resume-ID collision were replayed and assigned canonical slots; the pre-repair evidence is
retained under `artifacts/backtests/m3-mt4-sweeps/repair-backup/`.

## Artifacts (1:1 run ↔ ledger ↔ artifacts)
- Per-symbol: `artifacts/backtests/calibration/mt4/<SYM>/{sweeps.json, axes.md, runs/}`
  (SYMs: XAUUSD BTCUSD SPX500 WTI USDINDEX; runs = `m3cal-<sym>-NNN[-suffix]/W*.api.json.gz + summary.json`;
  SPX500 has 25 canonical records)
- Frozen spec: `artifacts/backtests/calibration/mt4/CAMPAIGN-SPEC.md`
- Drivers: `artifacts/backtests/m3-mt4-sweeps/{run-sweeps.mjs, build-sweeps-artifacts.mjs, audit-serialization.mjs, plan-stage2.mjs, repair-traceability.py}`
- Campaign log: `artifacts/backtests/calibration/mt4/logs/campaign.log` (each run has `port=3100`,
  `MEM ... memStart`, and `MEM ... memEnd`)
- Ledger: `~/signal-algo-trade/backtest-ledger.csv`, all rows `m3cal-*`, `main_change=m3-calibration`,
  with `executor=remote-replica port=3100` in notes. A durable snapshot is
  `artifacts/backtests/calibration/mt4/backtest-ledger.m3-canonical.csv` with its `.sha256` sidecar.

## Window strategy
1m symbols never ran the full year in one request — coarse stage used 9 ≤35d tiles whose union
spans the baseline year (2025-08-23→2026-08-21); aggregates are Σnet / Σgp/Σgl / max-DD-of-windows.
Full-window confirmation = the 11 baseline chunks; replication window = same shape shifted −32d.
H1 symbols (USDINDEX) use a single full-year request.

## Headline results (floor: n≥24 AND PF≥1.0)
- **BTCUSD signal=80** (`Min Zone Strength to Signal=80`): tiles n=176 net+21,294 PF1.23;
  full-window identical (+21,294/1.23/176); shifted-repl +23,579/1.23/182 → ROBUST. Known prior CONFIRMED.
- **BTCUSD sess 0700–1700**: full +14,243 PF1.2252 n96; repl +15,707 PF1.2223 n101 → robust.
  (1300–2100 session is strongly NEGATIVE −18,405 — avoid.)
- **USDINDEX rr=2.0 / signal=50**: pass floor on baseline window but FAIL shifted replication
  (PF 0.885 / 0.990) → NOT robust, do not promote.
- XAUUSD / SPX500 / WTI coarse sweeps: **evidence-backed nulls** (no variant cleared floor).
  Best XAUUSD improvement is session RTH 0300–1200 (−4889→−637, PF 0.49 still <1). SPX500 best
  levers sl-2000 (PF 0.62) and longs-only (PF 0.61) still losing. WTI brk-015 positive but n=10 <24.
- Corrupt-bar disclosure: XAUUSD tile W5 (2026-01-10..02-13) contains corrupt bars (see CAMPAIGN-SPEC §6);
  affects all XAUUSD tile aggregates equally, including baseline anchor.

## Gotchas learned (do not rediscover)
1. **Resume-ID collision repair**: content-keyed resumeIndex matched `(sym,cfg_id,stage)` but run IDs
   were sequential per symbol → after a mid-campaign abort+resume, six SPX500 IDs were reused across
   distinct attempts and twelve completed attempts no longer had unique summary directories. The driver
   now guards both occupied directories and the historical run-ID set; `repair-traceability.py` rebuilt
   the canonical 86-row bijection and retained the source files in `repair-backup/`.
2. Engine OOM-kills when RSS hoards >~5GB against 5.8Gi box → driver has ensureReplicaReady()
   between-config guard that restarts replica via documented lifecycle if health-down or RSS-hoard >3.5GB.
3. Multi-MB engine responses must be scp'd back as files (ssh stdout truncates at execFile maxBuffer).
4. Input binding keyed by exact .pine input TITLE strings; bogus titles silently ignored — always validate.
5. Campaign provenance: `run-sweeps.mjs` verifies the authoritative full
   `remote-replica/sync-manifest.sha256` (11,287 entries) before and after each campaign, and emits
   remote `free -h` start/end samples plus `executor=remote-replica port=3100` in all durable evidence.
