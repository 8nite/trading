---
title: HSI tab 7d / 30d / overall PnL
date_modified: 2026-10-29
tags: [dashboard, hsi, pnl, journal]
status: active
related: [equity-curves-2026-10-29]
---

# HSI tab 7d / 30d / overall PnL — 2026-10-29

Follow-up to [[equity-curves-2026-10-29]]: the `/hsi-options` stat grid
showed only 7d PnL (and mislabelled it `$`). Now shows all three, HKD:

- 7d + 30d from `HSISummary` (`netPnl7d`, new `netPnl30d` — entry rows +
  deduped confirmed closes, computed in both the Mongo and file paths).
- Overall from `getHSIStrategyPnL().totalRealized` (already fetched for the
  page) — identical by construction to the TOTAL REALIZED card below it.

## Read-window fix (the important part)

`push-hsi.py` upserts a rolling **90d** journal so the dashboard's true
total covers the 3-month window, but `mongoHSITrades()` read only
`pushedAt >= now-31d` (checkpointed old days age out of the filter), so
"overall" would have just duplicated 30d. Read window widened 31d → 91d.
All consumers window down by date, so 7d/30d numbers are unchanged.

## Verify

- `tsc` clean; full suite 30 files / 217 green (new `summarize` window +
  dedupe tests in `tests/hsi.test.ts`).
- Initially code-only; deployed same day (`hsi-pnl-windows-20261029`,
  `sha256:c63f9901…`, see below).
- Deployed 2026-10-29 (`hsi-pnl-windows-20261029`, `sha256:c63f9901…`):
  rollout 1/1, all three PnL labels confirmed live on `/hsi-options`
  via authed curl.
