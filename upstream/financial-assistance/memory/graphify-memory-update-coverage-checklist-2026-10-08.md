---
date_modified: 2026-10-08
tags: [graphify, tooling, memory-graph, learned-pattern]
status: active
---

# graphify memory --update 2026-10-08: Coverage Checklist Fixes Recall Regression

## Run

- True delta: 9 docs, 0 deletions — 5 `ai-team/2026-10-07*` + `2026-10-08-morning`, `market-learning/memory.md`, `trading-journal/Trading Journal.md`, `trading-journal/daily/2026-10-08.md`, and the manifest-fix note from 2026-10-07.
- `market-learning/memory.md` (598 KB / 3,225 lines) re-extracted in 4 line-range chunks (1–807, 808–1592, 1593–2408, 2409–3224).

## Problem: extraction recall regression would trip the shrink guard

- First pass (standard prompt, no checklist): only 138 unique market-learning nodes vs 206 prior → projected graph size 3,320 < 3,330 → `to_json` #479 shrink-guard refuses to write graph.json.
- Standard extraction favors theme-level concepts; ~130 prior concepts (entity/event nodes: Boeing, Broadcom, FOMC Minutes Catalyst, entity tickers, …) had no match.

## Fix: re-extract with the prior concept list as a coverage checklist

1. Dump prior concepts for the file (`id | label`) to `graphify-out/.graphify_ml_coverage.txt`.
2. Re-dispatch the 4 chunks with: "be exhaustive, ~50 concepts per 800 lines; for checklist concepts present in your line range, reuse the exact ID; if two checklist entries are the same concept, pick one canonical ID".
3. Instruct every chunk to include the file hub node (`market_learning_memory`, label "Market Learning Memory", file_type `document`) so cross-chunk edges resolve.

Result: 369 unique market-learning nodes, 201/206 checklist coverage, only 3 near-duplicate pairs (all pre-existing in the old graph), 0 dangling endpoints.

- Final after folding this note + 3 same-day `ai-team` memos into the graph: **3,636 nodes · 5,059 edges · 465 communities** (+306 nodes vs the 3,330 baseline); health check 0 dangling/missing/collapsed edges.

## Community labeling at scale (label continuity)

- Old `graph.json` nodes carry `community` + `community_name`. For a new partition, reuse the old name when one old community covers ≥60% of the new community's members: 227 reused, 24 hand-named, 207 thin auto-derived. Re-runnable pattern for future `--update` runs.

## Manifest / ops

- Manifest healthy after the previous repair: 494 rows, 0 empty `semantic_hash`. `root='memory'` kept consistent across `detect_incremental` / `build_merge` / `save_manifest`.
- Cost ledger run 86: 0 tokens (host-agent extraction, unmetered), 9 files.

## Still open

- Mixed `source_file` conventions persist: 2,068 legacy `memory/`-prefixed nodes remain alongside the post-fix relative nodes. A full `graphify extract --force` re-normalizes everything — defer until a low-stakes window.

## Related

- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[graphify-manifest-empty-hash-false-delta-2026-10-07]]
- [[MEMORY]]
