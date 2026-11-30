---
date_modified: 2026-10-12
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# graphify memory --update 2026-10-12: Orphan-Agent Async Chunk Race + Coverage Recovery

## Run

- True delta: 21 files, 0 deletions, 573,936 words (market-learning/memory.md 3269 lines, 600 KB).
- Cron wrapper (600s cap) **killed the run at 13:32**; server restart mid-run orphaned extraction agents.
- Finished manually after restart; final cron wrapper already dead, no time cap remained.

## Chaos: chunk files written asynchronously by orphaned agents

Pre-restart subagents marked "aborted" actually **kept running** and re-wrote
`.graphify_chunk_*.json` long after their tool results returned (some were richer than
the original dispatch, e.g. chunk_02 went 174 → 258 nodes). Consequences:

- `glob('graphify-out/.graphify_chunk_*.json')` returned different sets on each check;
  a mid-write file produced `JSONDecodeError` at merge time.
- A naive merge at 14:34 used only 6 of 14 chunks → ML coverage dropped to 140/364 and
  4,176 nodes (shrink-guard territory).

**Fix pattern (must use every run):**
1. After dispatch, WAIT for quiescence — re-list chunk mtimes until unchanged (~2-3 min).
2. Freeze: `cp graphify-out/.graphify_chunk_*.json graphify-out/frozen/`, validate every
   file parses as JSON before merging; skip-and-retry any BAD one.
3. Merge in deterministic order: main chunks first, recovery chunks last (dedup keeps
   first-seen label per ID).
4. Delete frozen/ and live chunk files at cleanup.

## Coverage recovery (the 120 missing ML concepts)

First pass gave only 244/364 ML checklist coverage (chunks too conservative). Recovery
pass: wrote the missing ID list to `graphify-out/.graphify_ml_missing_full.txt`, re-ran
the 4 line-range chunks with "reuse exact id if concept appears in your range" →
**363/364 final**. (The old `source_location` format is `lines X, Y` — regex must be
`lines (\d+)`-aware, only ~40% of nodes carry it, so give all chunks the full list.)

## Final state

- Graph: **4,742 nodes · 7,425 edges · 488 communities** (up from 4,042/5,676/490).
  Labels: 466/488 reused from old communities via the ≥60% overlap rule.
- Health check: 0 dangling/missing/collapsed/self-loop edges. ML: 363/364 concepts.
- `graph.json` + `graph.html` + `GRAPH_REPORT.md` regenerated; manifest 515 keys, all
  `memory/`-prefixed (anchor-bug workaround re-applied after `save_manifest`).
- Next-run `detect_incremental` delta = **1 file** (`ai-team/2026-10-12-main.md`, a
  file written after this run's detect — sanity-clean).

## Related

- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[graphify-memory-update-coverage-checklist-2026-10-08]]
- [[graphify-manifest-anchor-false-delta-rootcause-2026-10-09]]
- [[MEMORY]]