---
date_modified: 2026-10-13
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# graphify memory --update 2026-10-13: Cron Cap Kill → Orphan Chunks Salvaged → Live Graph Now Workspace-Wide

## Outcome (landed 14:05 EDT)

- **graph.json: 13,606 nodes · 22,909 links · 981 communities** (prev 13,023 / 22,186 / ~892).
  All nodes carry `community_name`; 898 names reused by the ≥60% member-overlap rule, 83 derived.
  Health: 0 dangling, 0 self-loop (17 pre-existing self-loops from the workspace build were pruned).
- `GRAPH_REPORT.md` + `graph.html` regenerated (html = aggregated community view, >5000 nodes).
- Manifest healthy: `detect_incremental(Path('memory'))` = 3 changed (all *after* this run: the two
  files written during it plus the AI-team main memo). `graphify-out/chunks-20261013/` kept as evidence.

## Run timeline (10-minute cron cap is too small — the run had to be finished by hand)

- 13:29:20 cron (`trading-cron.sh`, PID 4000032, `timeout 10m`) launched `/graphify memory --update`.
- Delta: **11 documents, 0 deletions**; 6 extraction subagents dispatched at 13:35 into a **protected
  dir** `graphify-out/chunks-20261013/` (`plan.json` holds the file↔chunk map + ID prefixes).
- 13:39:20 cap killed the orchestrator (`opencode run`), **but the session and its subagents survived**
  — writers kept appending until ~13:57 (sizes grew 13:50→13:57; files were valid→invalid→valid).
- 13:59 quiescence confirmed (signature unchanged ~100 s + all valid) → merge at 14:00.

## Learned patterns (new)

- **The orchestrator can outlive the cap.** The cron `timeout` kills `opencode run`; the opencode
  session itself kept executing tool calls afterwards (the 10-12 note could only salvage chunks; this
  run proved full completion post-kill is possible when the session survives). Never assume
  cap-killed = dead session; check `ps` for the timeout wrapper before re-dispatching.
- **Protected chunk dir survives Step B0.** Subagents were told to write `chunks-20261013/chunk_NN.json`
  (not `.graphify_chunk_*.json`), so the skill's B0 cleanup can't delete salvageable work.
- **Interrupted chunks are the norm; quiescence gate must stay.** 4 of 6 chunks were invalid JSON at
  the first check and two grew for 6+ minutes after the other subagents had already reported done.

## World change: the live graph is now workspace-wide

- Repo-root `graphify-out/graph.json` was rebuilt by a **parallel session at 13:24–13:28 as a
  workspace graph** (`.claude` + `algo-trading` + `hsi` + `scripts` + `memory/`), so memory nodes now
  carry **`memory/`-prefixed `source_file`** keys. Incremental merges MUST use `root='.'`
  (not `root='memory'`) or the 2026-10-06 ghost-node class returns.
- The rebuild **wiped the deep `market-learning/memory.md` extraction** (698 nodes → 12 heading stubs,
  no backup anywhere on disk). Recovered this run by re-extracting the 3,293-line file in 4 line-range
  chunks → **389 nodes**. The old coverage checklist is unrecoverable; exhaustive re-extraction was the
  only option. `Trading Journal.md` 14 → 82 nodes; the 9 small docs gained 10–29 nodes each.
- `.claude/skills/market-learning/memory.md` is a **different, older file** (58 KB vs 619 KB, distinct
  inode) — not a symlink duplicate. Do not prune.

## Manifest lesson (new, important)

The root `manifest.json` is shared by two flows and its keys are **anchored to the manifest parent
(repo root)**: workspace rows are bare paths (`algo-trading/...`), memory rows need the `memory/`
prefix. A blanket "re-prefix every unprefixed key" (the 10-09 recipe) **breaks the 732 workspace rows**
— they then read as 732 deletions + phantom changes. Correct repair: prefix only keys whose
`memory/<key>` exists; revert the rest. Backup kept at `graphify-out/manifest.json.bak-20261013`.

## Ops still open

- `GRAPHIFY_TIMEOUT=10m` cannot fit this corpus; cap-kill is the default outcome. Raise it, or make
  the run resume-from-chunks by design (the 2026-10-13 pattern in this note).
- Duplicate orchestrators (cron + manual) still race on the same graph; no lock around the graphify stage.
- Corpus litter: `memory/.graphify_incremental.json` (stale 76 KB sidecar) and `memory/.graphify_stale`
  are still detected as code changes each run; deletion deferred (both are graphify artifacts).

## Related

- [[graphify-memory-update-2026-10-12]]
- [[graphify-memory-update-orphan-salvage-2026-10-12]]
- [[graphify-manifest-anchor-false-delta-rootcause-2026-10-09]]
- [[graphify-memory-update-coverage-checklist-2026-10-08]]
- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[MEMORY]]
