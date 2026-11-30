---
title: Graphify Update Nov 12
date_modified: 2026-11-12
tags:
  - graphify
  - kb-refresh
  - background
status: active
related:
  - MEMORY
  - ai-team/proposals
---

# Graphify Update Nov 12

Background KB refresh, no transcript (session ses_e34d03bf ended without one).
One new durable finding distilled; everything else verified already-covered or mechanical.

## New: sleeve aggregator targets-then-rejects illiquid names (2nd consecutive EOD run)

- [[ai-team/proposals]] gained a 2026-11-11 entry: the sleeve aggregator assigns
  real target weights to names the technical/liquidity gate rejects in the same
  run. EOD 11-10: RSRV targeted ~20% then rejected (low liquidity / no technical
  data). EOD 11-11 (`sleeves_daily-ea927c11df0a` → `aggregator-0c83642ea6c1`):
  40 scored, 5 aggregated (G +1.00, RSRV +1.00 ~20%, AVNT +0.46, CTAS +0.39,
  QDMI +0.31); then RSRV (`weekly_avg_vol=500`) and QDMI (`weekly_avg_vol=6,321`)
  rejected for low liquidity + no price/ATR data. DRY-RUN: 0 submitted.
- Candidate fix (open, TBD by deep retro): pre-filter the scoring universe on
  `weekly_avg_vol` minimum, or carry the liquidity verdict into the aggregator
  so rejected names get weight 0 with reason instead of a target-then-skip.
- Related: [[graphify-memory-update-2026-11-10-eod-nightly]] (first RSRV instance),
  [[graphify-memory-update-2026-11-11-eod-nightly]] (40-scored DRY-RUN-0 leg).

## Verified already-covered (dedup, no new note)

- `market-learning/memory.md` Yahoo roundup backfills (Oct 29, 30 / Nov 02–06)
  + Oct-13 env-var name correction (`LLM_DEBATE_VARIANT`): covered by
  [[graphify-memory-update-2026-11-06-midday]].
- Thesis timestamp-only refresh (11-07) + `thesis_review_signals.json` regen:
  covered by [[graphify-memory-update-2026-11-07]].
- `trading-journal/trades-structured.json` 74-line diff: pure path migration
  (`/home/herbert/financial-assistance/` → repo-relative monorepo path), zero
  semantic change; noted in [[graphify-memory-update-2026-11-11]].
- `MEMORY.md` working-tree diff: index backfill rows for existing Oct-30→Nov-11
  notes + wording fixes (`opencode` → `llm`); no new facts.
- `proposals.md` 2026-11-04 news-provider whole-class failure entry: covered by
  [[graphify-memory-update-2026-11-04-main]].

## Graph refresh

- Ran `retain.py --consolidate` (local, deterministic structural refresh).
- Stamped `graphify-out/manifest.json` for this note (`ast_hash` = md5;
  `semantic_hash` set — inline host-agent extraction, edges via wikilinks above).
- Per #2015, unstamped semantic rows left untouched so the next `--update`
  re-queues rather than drops them.
