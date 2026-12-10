---
title: Polymarket paper 7d/30d P&L tiles + equity-daily endpoint — 2026-12-10
date_modified: 2026-12-10
tags: [polymarket, paper-trading, pnl, equity, retention]
status: active
related: [INDEX, k8s-deploy-2026-07-22, polymarket-paper-trades-2026-10-29]
---

# Polymarket paper 7d/30d P&L (dashboard card + engine daily series)

User asked for 7d/30d P&L in the Polymarket **Paper simulation** card. Two
hidden constraints made the naive version wrong; both are now fixed at the
source.

## Why intraday equity can never answer this

- `engine_equity` appends ~1 row/sec (observed ~31k/day). The raw curve
  endpoint serves the **newest** window: 20k points ≈ 0.64d, max-limit 100k
  ≈ 3d. No day ≥1d ago ever reaches the dashboard, so day-over-day on the
  chart series read a silent $0 — the overview rollup's Polymarket
  7d/30d had exactly this bug (empty `byDay30d`, totals 0).
- `prune_historical_telemetry` (`ENGINE_DB_RETENTION_DAYS=14`) deleted
  **all** equity rows older than 14d, day-lasts included — so even a daily
  series could never span 30d.

## Fix (engine v4.62-equity-retention, via v4.61-equity-daily)

Upstream `upstream/prediction-market` (692 tests green; one sigkill flake
re-passed standalone):

- `EngineRepository.equity_daily(days)` — last sample per UTC day over the
  trailing N days, one SQL `GROUP BY date(ts,'unixepoch')` MAX(ts) query.
- `GET /api/engine/equity?daily=1&days=N` (1..366, default 32) on the
  existing route; `?limit=` behavior unchanged.
- Retention prune now **preserves the last sample of every UTC day
  indefinitely**; only intraday samples older than the cutoff are deleted
  (~1 row/day forever). Caveat: day-lasts already pruned before v4.62 are
  gone — the preserved series starts 2026-11-26.

Deployed pins: `k8s/polymarket.yaml` (2 refs, gitignored machine-local) +
`k8s/polymarket-fetch.yaml`, both `v4.61-equity-daily` then
`v4.62-equity-retention` (digest `sha256:a98ce225…`). Rollout Ready 1/1,
0 restarts; recovery verified (running, ticks, latency med 241ms/p95 1.1s).
Note: an unplanned liveness-kill restart hit the old pod ~30 min before
this deploy — Gate-1 anchor was already reset; v4.61/v4.62 restarts are
planned and clean.

## Dashboard (image `paper-window-pnl2-20261210`, digest `sha256:18c42272…`)

- `lib/polymarket.ts`: `fetchSummary` also pulls `?daily=1&days=32` into
  `PolymarketSummary.equityDaily` (30s cache, same flight). Old engines
  ignore the param and return the raw curve → helper reads <2 distinct
  days → null. Graceful.
- `paperWindowPnl(equity, deposited, nowMs)` (pure, tested): same basis as
  `lib/pnl.ts` — last point per UTC day, day-over-day delta, noon-anchored
  window (mirrors `buildSystem`), single-day jumps >50% of lifetime
  deposited excluded as deposit steps. **Coverage rule:** a window returns
  null unless the series spans it (≥6d for 7d, ≥29d for 30d) — never a
  partial sum mislabeled as the full window.
- Paper card: `7d P&L` / `30d P&L` tiles (up/down colored) after realized
  P&L + footnote stating the equity day-over-day basis (includes unrealized
  marks). `lib/pnl.ts` Polymarket rollup now also reads `equityDaily`
  (overview partial-window convention unchanged — its 30d total shows the
  available-days sum until the series fills; the card tile is the strict
  one).

## Live verify (2026-12-10)

- `/polymarket` authed: realized $109,532.76 · **7d −$1,198.02** (matches
  `/api/pnl` polymarket `total7d` −1198.016 exactly) · **30d —** (honest:
  preserved series spans ~14d; tile goes live automatically ~2026-12-26
  once span ≥29d, no further deploy needed — retention now keeps day-lasts).
- Daily endpoint: 15 points Nov 26 → Dec 10 in 2.6s public-ingress.
- Dashboard `/api/health` polymarket ok; engine v4.62 Ready, 0 restarts.

Rollback: dashboard re-pin `k8s/deployment.yaml` to
`desk-overview-20261210`; engine re-pin both k8s yamls to
`v4.59-taker-floor` (daily endpoint is additive — old dashboard ignores it).
