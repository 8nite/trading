---
title: Polymarket mirror shadow panel — 2026-10-26
date_modified: 2026-10-26
tags: [polymarket, prediction-market, dashboard, mirror, shadow]
status: active
related: [polymarket-live-results-2026-10-24, polymarket-live-halt-2026-10-25]
---

# Polymarket mirror shadow panel (dashboard image `polymarket-mirror-20261026`)

Paper-as-live oversight, enabled by the upstream shadow lane
(`prediction-market` memory `mirror-shadow-lane-2026-10-26`,
engine image `v4.49-mirror-lane`, `ENGINE_PAPER_MIRROR_LIVE=1` applied
2026-10-26 ~01:53Z — two planned Recreate rollouts: flag-only then image).

## What shipped (dashboard, read-only)

- `/polymarket` gained a **Mirror shadow** card between Live and Paper:
  recording on/off badge, accepts / gated-out / accepts-today / total chips,
  skip-funnel chips (top 10), newest-25 verdict table, honesty footnote
  (no-kill path — venue kills modeled offline; settled P&L via
  `mirror_live.py` Gamma pass, counts + funnel only, never dollar-truth).
- `lib/polymarket.ts`: `getPolymarketMirrorSummary()` (30s TTL +
  single-flight + 2.5s page budget, same pattern as live; funnel normalized
  from `[{reason: count}]` wire shape). `lib/cache.ts`: cached wrapper.
- Unavailable (404/pre-mirror engine) degrades to a muted note with the
  redeploy hint — live + paper unaffected.
- Tests: 1 new (`getPolymarketMirrorSummary` normalize + cold-404 reject).
  Full suite 199 green, `tsc` clean, `npm run build` green.

## Verify

- `curl -sf https://trading-dashboard.nexvision.cc/api/health` (polymarket ok)
- Engine: `/api/engine/mirror/status` → `mirror_enabled: true`
- Gate-1: pod anchor `polymarket-5db5bccf7f-67tzx` since 2026-10-26T01:53:25Z
  (planned double rollout); live still halted (114 fills, disabled);
  paper running (equity ~$62.9k).
