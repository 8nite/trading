---
date_modified: 2026-10-07
tags: [graphify, tooling, debug, learned-pattern, memory-graph]
status: active
---

# graphify `--update`: Empty-Hash Manifest Rows Cause False 341-File Delta

## Symptom

Nightly `trading-cron.sh` → `opencode run "/graphify memory --update"` (10 min cap)
reported **341 changed files** every day, forcing a full-corpus re-extraction that
cannot finish inside the timeout and re-bills LLM extraction.

## Cause

`graphify-out/manifest.json` had **331 of 477 rows with empty
`semantic_hash`/`ast_hash`** (fallout from the 2026-10-06 root-convention change,
[[graphify-update-path-convention-ghosts-2026-10-06]]). `detect_incremental()`
treats an empty hash row as changed, so every run re-queued those 331 files even
though their content was already represented in `graph.json` (0 of 331 missing).

## True delta vs false delta (2026-10-07)

- Real changed/new files: **10** (8 never extracted + 2 with stale nodes)
- False positives: **331** (empty-hash rows whose nodes already exist)

## Fix

1. Re-extract only files with `mtime > graph.json mtime` or missing/stale nodes.
2. After the merge, stamp every empty-hash manifest row with the current content
   hash so `detect_incremental()` stops re-flagging it.
3. Keep `root='memory'` consistent across `detect_incremental`, `build_merge`,
   and `save_manifest` so keys never drift again.

## Detection one-liner

```python
empty = [k for k, v in manifest.items() if not v.get('semantic_hash')]
newer = [p for p in Path('memory').rglob('*.md')
         if 'graphify-out' not in p.parts and p.stat().st_mtime > graph_json_mtime]
```
If `empty` is large but `newer` is small, the manifest is lying — stamp, don't extract.

## Verification (2026-10-07 run)

- True delta extracted: 13 files (+ `ai-team/2026-10-07-main.md` via a second resumed
  session) — `market-learning/memory.md` split into 4 line-range chunks (12 → 206 nodes),
  fixing the truncated Oct 6 extraction.
- Final graph: **3330 nodes · 4336 edges · 448 communities** (239 shown, 209 thin).
- Manifest repair: all 331 empty-hash rows stamped (each verified to have nodes; 0 missing).
- Health check: 0 dangling / missing / collapsed edges. HTML + report regenerated.
- Cost ledger run 85 (host-agent extraction, unmetered): `files: 13`.

## Related

- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[MEMORY]]
