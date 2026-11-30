---
title: FM analysis accuracy improvement plan — dashboard-side correctness first
date_modified: 2026-09-05
tags: [fund-manager, accuracy, analysis, dashboard, plan]
status: active
related: [fund-manager-profitability-review-2026-08-13, fm-m4-promotion-2026-08-27, fm2-core-harness-readiness-2026-08-31, fm-guards]
---

# FM analysis accuracy plan (dashboard repo, 2026-09-05)

## Diagnosis (from memory + graphify + code probes)

The Fund Manager looks less accurate than it is because the **dashboard's own
analysis layer distorts the picture** — before any question of prediction
skill or profitability:

1. Open-position counts miss `ACTIVE` ledger rows (only `OPEN`/`open`).
2. Calibration panel can show "calibrated" from an explicit `calibrated=false`
   doc, prefers the dev seed DB over the host DB, and silently substitutes the
   sell threshold for a missing risk-on threshold.
3. Decision-journal dedupe (`ticker:asOf:status`) can drop distinct same-day
   signals for one ticker.
4. Equity-vs-SPX chart matches any nearest SPX date at any distance, fills
   leading gaps with a fabricated `0`, and hides a missing benchmark silently.
5. MiroFish hit-rate treats `prob_up = 0.5` as "down" and invents a `0.5`
   zero-baseline when the stored baseline is absent.
6. Same-day round-trip detector counts unfilled `submitted` orders and can
   fabricate `0` PnL when fill prices are absent.
7. Synthetic records (`TESTCAL`, `MagicMock` order ids) render indistinguishably
   from real orders.

Upstream engine concerns (debate-prompt field mapping, buy-cap accounting,
`TESTCAL`/`MagicMock` contamination at the source) live in
`~/financial-assistance/algo-trading` and are **out of scope** here — handed
off in §5, not edited.

## Checklist (completed 2026-09-05 — typecheck + 80/80 tests green)

- [x] 1. Positions: count `OPEN` + `ACTIVE` (any case) in `getFundOverview` and `getFundPositions` (`lib/mongo.ts`)
- [x] 2. Calibration: host DB takes precedence; `calibrated` only on explicit `true` or `platt`/`isotonic` mode; missing risk-on renders `—`, never the sell value (`lib/fm-oversight.ts`, `app/fund-manager/page.tsx`)
- [x] 3. Journal: dedupe key includes action; newest-first order kept (`lib/fm-oversight.ts`)
- [x] 4. Benchmark: SPX fetch has a timeout; page shows "benchmark unavailable" when SPX is missing and caps nearest-date matching at 5 days with leading-gap backfill instead of `0` (`lib/spx.ts`, `app/fund-manager/page.tsx`)
- [x] 5. MiroFish eval: `>= 0.5` predicts up; zero-baseline Brier only over rows that actually store a baseline (`app/fund-manager/page.tsx`)
- [x] 6. Round trips: filled-evidence orders only; skip trips with no fill prices on either leg instead of reporting `0` PnL (`lib/mongo.ts`)
- [x] 7. Synthetic flag: `TESTCAL` / `MagicMock` orders get a visible badge in Recent Orders (`app/fund-manager/page.tsx`)
- [x] 8. Pure helpers (`isSyntheticFmOrder`, `isFilledFmOrder`, `alignBenchmarkToEquity`) live in `lib/fm-guards.ts` with unit tests (`tests/fm-accuracy.test.ts`)
- [x] 9. Validate: targeted vitest run + `tsc --noEmit` green; no live writes, no upstream edits

## Gates (each fix)

- Unit test proves the corrected behavior on the documented bad shape.
- `tsc --noEmit` passes; targeted vitest files pass.
- No change to live trading, cron, k8s manifests, or upstream engine code.

## Upstream handoff (not this repo)

- Debate-prompt field mapping, daily buy-cap accounting of rejected signals,
  risk-debate HOLD/sizing enforcement, and source cleanup of `TESTCAL` /
  `MagicMock` records belong to `~/financial-assistance/algo-trading` and need
  a separately authorized cross-repo change.
