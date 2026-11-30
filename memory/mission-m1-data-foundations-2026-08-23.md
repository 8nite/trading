---
title: Mission M1 — Data Foundations Kickoff (Preservation Record + Disk Housekeeping)
date_modified: 2026-08-23
tags: [mission, backtest, m1, preservation-record, disk-housekeeping, fm-db, wti, hsi]
status: active
related: [mission-trading-systems-2026-08-22]
---

# Mission M1 — Data Foundations (preservation record + disk housekeeping)

First feature of the 1-year backtest/calibration/auto-promotion mission (`m1-preservation-record-and-disk`, milestone m1-data-backfill). Full evidence: `artifacts/backtests/m1-report.md` + `artifacts/backtests/preservation-record/` (this repo).

## Preservation record

`artifacts/backtests/preservation-record/` created **2026-08-23T19:17:25Z**, BEFORE any M1 data write. Seven element groups:
- WTI canonical CSVs sha256+size+lines (`US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv` 4.04MB/81,551 lines; `WTI_GMT+0_NO-DST_M1.csv` 5.74MB/115,609 lines)
- `iv_history.jsonl` sha256 (882 rows) + full `hsi/data/models/*` manifest incl. `hsi_model.metrics.json`
- FM default-DB collection table (18 collections; sentinels bt_daylog/bt_checkpoint/bt_equity_curve=753, orders=1400, signals=1805) — re-verified identical post-cleanup
- `git status --porcelain` baselines for financial-assistance (610 entries) + trading-dashboard (141); k8s configmap `signal-api-strategy` resourceVersion `23655685`; crontab snapshot (178 lines)

## Disk housekeeping (93% → 91%, 17G → 20G free)

Removed exactly 22 enumerated targets, **5.81 GiB total** (per-target bytes in `disk-cleanup-manifest.json`): /tmp/readiness-check + /tmp/val-readiness, superseded Playwright builds (1194/1208 chromium+headless, firefox-1495, webkit-2215, ffmpeg-1011), empty puppeteer chrome .67 dir, node-chromium zips, go-build (stale since Feb), pip/Homebrew/pnpm caches, bun install cache (2.1G), trading-dashboard `.next` (209M build), prisma/node-gyp/electron stale caches, typescript 5.7/5.8 tsserver caches.

**Kept deliberately**: `~/.npm/_npx` (warm cache for mission tool `npx dukascopy-node`), camoufox, huggingface model caches, ms-playwright chromium-1223 (current), google-chrome profile. No repo working-tree deletions — both git baselines re-diffed identical post-cleanup.

## Gotchas learned

- The running `next-server` PID 7666 is root-owned with cwd `/app/apps/frontend` (containerized app) — NOT this dashboard's dev server; port 3010 has no listener, so deleting `trading-dashboard/.next` is safe mid-mission.
- WTI 2026 CSV mtime advances daily ~02:00 (live cron collector appends rows) — its sha256 in the preservation record is point-in-time by design; the 2025 file is stable.
- df free space: report both GB-decimal and GiB (21.40 GB = 19.93 GiB at finish; `df -h` shows 20G).
