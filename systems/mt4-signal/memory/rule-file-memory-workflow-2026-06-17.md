---
title: Rule File Memory Workflow Upgrade (2026-06-17)
date_modified: 2026-06-17
tags: [rule-file, AGENTS.md, CLAUDE.md, memory, workflow, zcode, opencode, graphify]
status: applied
related: [Knowledge-Source-of-Truth, LATEST-SUMMARY, signals-jsonl-compaction-procedure-2026-06-15]
---

# Rule File Memory Workflow Upgrade (2026-06-17)

## Why

The old `### Source of Truth` section in `CLAUDE.md` (symlinked from `AGENTS.md`, read by both opencode and zcode) was too weak to enforce memory discipline. It said only "search memory first" and "write it back to memory/" — no before/while/after workflow, no warning against catch-all files, no topic-specific folder guidance, no graphify pass.

Observed symptom: during the 2026-06-17 session, the agent began writing a custom `signals.jsonl` compaction shell script from scratch instead of following the already-documented SOP at `memory/signals-jsonl-compaction-procedure-2026-06-15.md`. The weak rule file did not make consulting that SOP mandatory.

## What changed

Replaced the `### Source of Truth` bullet list in `CLAUDE.md` with a 4-step **memory workflow** modeled on `~/cathy-ai/AGENTS.md`'s "Memory Usage" section, adapted to this repo's real structure:

1. **Before starting** — search `memory/` + read relevant notes; consult `graphify-out/GRAPH_REPORT.md` for architecture; **follow documented SOPs instead of inventing new approaches** (explicit callout).
2. **While working** — update promptly; **do not append to a catch-all file**; choose topic-specific paths:
   - backtests → `memory/backtest/<INSTRUMENT>/<run_or_candidate>.md`
   - deployments → `memory/deployment-<topic>-YYYY-MM-DD.md`
   - incidents → `memory/<topic>-YYYY-MM-DD.md`
   - standing procedures → `memory/<topic>.md`
   - monitor summaries → `memory/daily-monitor-` / `memory/weekly-log-analysis-`
   - rolling handoff → `memory/LATEST-SUMMARY.md`
3. **Before reporting back** — final memory pass; run `graphify update memory --obsidian` (or manual wikilink fallback).
4. **Artifact alignment** — strategy files, releases, ledger, progress, INDEX all stay in sync with memory.

## Discovery: zcode rule-file discovery

- zcode uses the **same** `AGENTS.md` discovery as opencode. No separate "zcode config" is needed for memory wiring.
- Proof: the session's system-reminder loaded the full `AGENTS.md` → `CLAUDE.md` contents into context automatically.
- `AGENTS.md` remains a symlink to `CLAUDE.md`, so a single edit covers both tools.

## Graphify invocation for this repo

Two layers exist and they are NOT the same — this caused confusion during the edit:

- **`graphify` CLI** (uv tool at `~/.local/bin/graphify`): the `update <path>` subcommand only re-extracts **code** files. Running `graphify update memory --obsidian` printed "No code files found - nothing to rebuild" and did **not** refresh the markdown knowledge graph.
- **`/graphify` skill** (`~/.zcode/skills/graphify/SKILL.md`): the full markdown→graph pipeline. `/graphify memory --update` does incremental markdown re-extraction; `/graphify memory` does a full rebuild. This is what actually refreshes `graphify-out/graph.json` and `GRAPH_REPORT.md` for memory changes.

The rule file (step 3) now documents this distinction so future sessions don't waste a step running the CLI on a markdown-only dir.

## Verification

- `readlink AGENTS.md` → `CLAUDE.md` (symlink intact)
- Section renders with numbered workflow, folder examples, fenced `graphify` command, artifact-alignment bullets
- No other sections of `CLAUDE.md` touched

## Followup

- Consider creating `memory/MEMORY.md` top-level index (cathy-ai has one; this repo currently does not). Low priority — `LATEST-SUMMARY.md` + graphify wiki cover the indexing role for now.
