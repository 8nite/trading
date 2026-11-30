---
title: Per-tab equity curves (MT4 / HSI / Polymarket paper)
date_modified: 2026-11-04
tags: [dashboard, equity-curve, mt4, hsi, polymarket, sparkline, fund-manager, spx]
status: active
related: [build-2026-07-20, polymarket-dashboard-2026-09-19, k8s-deploy-2026-07-22]
---

# Per-tab equity curves — 2026-10-29

User asked: every tab that has trades should display its equity curve
(`/mt4-signals` was missing one).

## What shipped (deployed 2026-10-29 as `equity-curves-20261029`)

- New pure helpers `lib/equity.ts`: `cumulative()` (running sum of daily
  nets) + `downsample()` (even-stride cap for the 20k-point paper series).
- New dumb card `components/EquityCurve.tsx` (title + summary node +
  fluid Sparkline + footnote; empty state when no closed trades).
- `lib/pnl.ts`: `getMT4Pnl` / `getHSIPnl` now exported (single source of
  truth — tab curves match the Overview rollup by construction).
- `/mt4-signals`: cumulative realized P&L (USD, profit+commission+swap),
  30d/7d + trades + WR summary.
- `/hsi-options`: cumulative realized P&L (HKD, realized_pnl_hkd), closes + WR.
- `/polymarket`: absolute paper equity levels (engine series, ≤400 pts) +
  equity/realized summary; footnote warns steps may include deposits.
- `/fund-manager`: already had a 30d equity curve (vs SPX) — untouched.

## Deliberately no curve

- Live Polymarket pilot: no equity history exists (single cash-reconciled
  realized number + count/notional ledger) — panel unchanged.
- Social: closed social trades carry no P&L (entry + exit reason only);
  their P&L lands in MT4 recon. No curve possible until P&L is tracked.
- Stocks / MiroFish / News / AI Team: no trades (analysis / advisory only).

## Verify

- `npx tsc --noEmit` clean; `npm test` 30 files / 215 tests green
  (incl. new `tests/equity.test.ts`: cumulative + downsample).
- Deployed 2026-10-29 (`equity-curves-20261029`,
  `sha256:8edac266…`): rollout 1/1, `/api/health` overall ok, authed
  curl confirms the Equity Curve card + sparkline SVG on all four tabs.
- `.dockerignore` footgun found + fixed during this deploy: stray
  root-owned `.mongodata`/`.mongodb` dirs under `upstream/` broke the
  docker build-context sender; both patterns now ignored.

Follow-up: [[hsi-pnl-windows-2026-10-29]] extended the HSI tab with
30d/overall windows + the 91d read-window fix (code only, not deployed).

## 2026-11-04 follow-up: FM curve since inception (deployed `fm-equity-inception-20261104`)

- `getEquityCurve(days?)`: no arg now returns full history since inception
  (first snapshot 2026-05-31) instead of 30d (`lib/mongo.ts`, `lib/cache.ts`
  passthrough; the 32d `pnl.ts` caller untouched).
- `getSpxHistory` switched from Yahoo `range=` to `period1/period2` so any
  window returns daily bars without range-bucket surprises; `/fund-manager`
  sizes SPX days from `ec[0]` + 5d buffer (sequential fetch, needs first
  point) and headers `since inception · 2026-05-31 → 2026-11-04 · 112d`
  with since-inception % returns (live: Portfolio −2.32% vs SPX).
- Lesson: Yahoo `range=Nd` buckets unpredictably for large N — prefer
  explicit `period1/period2` + `interval=1d` for benchmark alignment.
