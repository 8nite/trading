---
title: Monorepo restructure — trading-dashboard vendors all subsystems
date_modified: 2026-09-10
tags: [monorepo, repo, git, hsi, fund-manager, mt4-signal, tradingchart, deploy]
status: active
related: [build-2026-07-20, k8s-deploy-2026-07-22, mission-trading-systems-2026-08-22]
---

# Monorepo restructure — 2026-09-10

`trading-dashboard` is now the monorepo for the trading stack and lives at
`https://github.com/8nite/trading-dashboard` (private, branch `main`).

## Layout

- Dashboard stays at repo root (no path changes → Dockerfile, k8s manifests and
  crons untouched).
- `systems/hsi/` ← `~/financial-assistance/hsi`
- `systems/fund-manager/` ← `~/financial-assistance/algo-trading`
- `systems/fund-manager-backtest/` ← `~/financial-assistance/algo-trading-backtest`
- `systems/mt4-signal/` ← `~/signal-algo-trade`
- `systems/tradingchart/` ← `~/tradingchart`
- `upstream/financial-assistance/stockAnalyst/` ← Stocks subsystem (source-only,
  added 2026-11-30 after the public-release scrub; was previously gitignored by
  `upstream/financial-assistance/.gitignore`).

## Rules

- Fresh source-only import, **no git history**. Host dirs remain the live
  working trees until migration is decided.
- Excluded and gitignored: `.env*`, `logs/`, `output/`,
  `data/raw|processed|state/`, `graphify-out/`, `.venv/`, `__pycache__/`,
  `*.csv`, compiled Go binaries, `node_modules/`, `import/`, `dist/`,
  `.mongodata/`. `systems/hsi/data/models/` is intentionally kept (the runner
  needs it).
- Re-sync command per system: `systems/README.md`.

## Commits / push

- `896f8cd` pending work: mirofish top layer, regulatory shadow, health/quality
  caching.
- `bb6d147` monorepo vendor (908 files, 19 MB); branch renamed `master` → `main`
  before first push; repo created with `gh repo create --private --push`.

## Gotchas

- `algo-trading` is a nested git repo (no remote) — strip `.git` on any future
  re-import.
- `algo-trading-backtest/.venv` is a symlink to `../algo-trading/.venv`, and
  `.mongodata/` is root-owned → rsync exits 23 unless both are excluded.
- `financial-assistance`'s `origin` URL embeds a GitHub token (`ghp_…`) in its
  `.git/config`; rotate/remove when convenient.
