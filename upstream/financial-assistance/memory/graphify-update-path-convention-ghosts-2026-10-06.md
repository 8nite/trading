---
date_modified: 2026-10-06
tags: [graphify, tooling, debug, learned-pattern, memory-graph]
status: active
---

# graphify --update Ghost Nodes from Mixed `source_file` Conventions

## Symptom (found 2026-10-06, during `/graphify memory --update`)

After the incremental merge, 12 re-extracted files still had **380 stale nodes**
from earlier extractions surviving alongside their fresh nodes
(e.g. `market-learning/memory.md`: 210 ghosts + 12 new).

## Cause

`graphify build_merge` replaces a re-extracted file's old nodes by matching
`source_file`. Its normalizer only strips **absolute** prefixes:

```python
_norm_source_file(p, root)  # strips abs paths under root; a relative path is left as-is
```

The memory corpus has two legacy conventions in `graph.json`:

- `ai-team/2026-09-10.md` (root of the previous scan = `memory/`) — matches new re-extracts
- `memory/market-learning/memory.md` (root = project dir) — does **not** match
  `market-learning/memory.md`, so the old nodes were never replaced

## Detection

For an update run, compare changed files against surviving node sources:

```python
ghost_sources = {'memory/' + rel for rel in changed_rel
                 if 'memory/' + rel in {n.get('source_file') for n in nodes}}
```

## Fix applied

Before the Step 4 build, remove nodes/edges whose `source_file` is the ghost
variant of a re-extracted file (and drop hyperedge members pointing at removed
ids). Re-extracted files are replaced, never merged, so removal is safe.

## Prevention

After any `--update` on a corpus previously graphed with a different scan root,
run the detection snippet above and prune before reclustering. A full
`graphify extract --force` re-normalizes everything but costs a full re-extract.

## Verification (2026-10-06 run)

- 380 ghost nodes / 832 edges pruned, 2 hyperedges cleaned
- Health check: 0 dangling/missing/collapsed edges
- Final graph: 3021 nodes · 3967 edges · 446 communities

## Related

- [[opencode-cli-v2-flag-drift-2026-10-06]]
- [[MEMORY]]
