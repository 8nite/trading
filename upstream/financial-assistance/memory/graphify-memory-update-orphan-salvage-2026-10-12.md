---
date_modified: 2026-10-12
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# graphify memory --update 2026-10-12: Orchestrator-Cap Saga + Orphaned-Subagent Salvage

## Outcome (landed 15:06 EDT)

Memory graph updated: **4,742 nodes · 7,425 edges · 488 communities** (prev 4,042 / 5,676).
Health check 0 dangling / 0 missing / 0 self-loop edges. `graph.html` + `GRAPH_REPORT.md` regenerated.
`detect_incremental` now reports **2 changed files** → manifest healthy for next run.

Per-file deltas (nodes): `market-learning/memory.md` 364 → **698**; `trading-journal/Trading Journal.md` 142 → **275**;
10-09 ai-team memos + decisions + fixes notes: 14–17 each (new); thesis files 5–11 each.

## What happened (4 concurrent orchestrator attempts, all cap-killed)

True delta was 21 files (20 docs + `market-signals/thesis_review_signals.json`), 0 deletions.

1. 13:21 — CLI path (`graphify extract` backend `opencode-go`): **all 475 chunks failed** with
   `MissingSessionID` — the CLI can't supply `x-opencode-session`; never use the library CLI path here, use the skill flow.
2. 13:22 — manual run, 600 s cap → killed mid-dispatch (1 chunk written).
3. 13:24 — `trading-cron.sh` run, 10 min cap → killed before dispatch finished. **Each cap-killed
   orchestrator left its subagents alive** (they run on the persistent service, not under `opencode run`).
4. 13:38 — 45-min manual run → killed at cap with chunks 01–06 on disk, **several truncated mid-write**
   (subagents write chunk files themselves; a kill can leave a file that is momentarily valid JSON, then
   invalid again after the next append — see pattern below). A later orchestrator (started ~14:56) re-ran
   the flow from scratch (Step B0 deleted all leftover chunks), completed extraction + merge + export at
   15:06, and cleaned up.

## Learned pattern: orphaned-subagent chunk salvage

- Skill-flow subagents that write their own chunk JSON survive their orchestrator's death and keep writing.
- Chunk files are therefore **intermittently valid**: parsing "ALL_VALID" once is *not* a stable signal.
  The writer appends/rewrites across multiple calls. Requirement before trusting chunks:
  **glob mtime/size signature unchanged for ≥ 3 minutes AND all files parse valid**.
- Re-extraction of `market-learning/memory.md` (3,269 lines) in 4 line-range chunks (≈817 lines each)
  with the 363-id coverage checklist + mandatory `market_learning_memory` hub node per chunk
  ([[graphify-memory-update-coverage-checklist-2026-10-08]]) yielded 553 nodes across chunks;
  TJ re-extract with 142-id checklist yielded 265 nodes. Both checklists are regenerable from
  `graph.json` (filter `source_file` per file), so do not store them as separate artifacts.
- Shrink guard (#479) tripped on the thin first extraction (projected 4,026 < 4,042) — same failure as
  2026-10-08. Fix by coverage-list re-extraction, NOT `--force`.

## Manifest / ops

- 515 manifest rows, **all `memory/`-prefixed**, 0 empty `semantic_hash` — the 2026-10-09 anchor fix
  ([[graphify-manifest-anchor-false-delta-rootcause-2026-10-09]]) held through this run; save_manifest
  wrote scan-root-relative keys again but the finish orchestrator re-prefixed.
- Cost ledger run: 21 files, 0 tokens (host-agent extraction, unmetered).
- Pre-update backup left at `/tmp/opencode/graphify-snap-20261012/` (graph.json + manifest + labels).

## Still open

- `memory/.graphify_stale` (0-byte file, since Jun 12) still detected as unclassified — delete it.
- ~1,635 weakly-connected nodes (possible documentation gaps) and duplicate community labels
  ("Order Book Integrity Issues" ×2) in GRAPH_REPORT — cosmetic; partial `--force` renormalize
  still deferred.
- Duplicate `opencode run` attempts on the same graph are now the norm (cron + manual both fire);
  consider a lock around the graphify stage in `trading-cron.sh`.

## Related

- [[graphify-memory-update-coverage-checklist-2026-10-08]]
- [[graphify-manifest-anchor-false-delta-rootcause-2026-10-09]]
- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[MEMORY]]