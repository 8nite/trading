---
date_modified: 2026-10-09
tags: [graphify, tooling, debug, learned-pattern, memory-graph]
status: active
---

# graphify 0.9.82 `--update`: Manifest Key Anchor Bug → Daily False "503 Files Changed"

## Symptom

Nightly `detect_incremental(Path('memory'))` reported **503 changed files** (whole corpus),
so the 10-min cron update never converged. Prior notes fixed the empty-hash variant
([[graphify-manifest-empty-hash-false-delta-2026-10-07]]) — hashes were healthy this time
(497 rows, 0 empty), yet every file was still "changed".

## Root cause (found 2026-10-09)

Key-convention mismatch between `save_manifest` and `load_manifest` in graphify 0.9.82:

- `save_manifest(..., root='memory')` wrote **scan-root-relative** keys: `MEMORY.md`, `ai-team/...`.
- `load_manifest('graphify-out/manifest.json', root=Path('memory'))` re-anchors relative keys
  via `_manifest_storage_anchor(manifest_path, root)` — which resolved them against the
  **graphify-out parent (cwd)**, producing `/home/herbert/financial-assistance/MEMORY.md`.
- The scan yields `/home/herbert/financial-assistance/memory/MEMORY.md` → **0 of 497 lookups hit**
  → `stored=None` → `changed=True` for every file.

Verified: `_manifest_storage_anchor` ignored the passed `root`; both `root='memory'` and the
absolute root produced cwd-anchored keys.

## Fix applied (2026-10-09)

Prefixed all 497 manifest keys with `memory/` so the storage-anchor resolves to the scan path.
Backup: `graphify-out/manifest.json.bak-20261009`.

```python
raw = json.loads(open('graphify-out/manifest.json'))
fixed = {(k if k.startswith('memory/') else 'memory/' + k): v for k, v in raw.items()}
```

Verification: lookup hit for `/home/.../memory/MEMORY.md` = True; `detect_incremental(Path('memory'))`
then returned exactly the **true 9-file delta** (down from 503).

## True delta — extraction status after 2026-10-09 run

8 of 9 extracted & merged same run (2 parallel subagents, host-agent unmetered):
5 ai-team memos, coverage-checklist note, `trading-journal/Trading Journal.md`,
`trading-journal/daily/2026-10-09.md` → 473 new nodes / 674 edges, 25 stale nodes replaced.

- Final graph: **4,042 nodes · 5,676 edges · 490 communities** (457 labels reused by 60% rule),
  health check 0 dangling/missing/collapsed. `graph.json` / `graph.html` / `GRAPH_REPORT.md`
  regenerated. Manifest stamped for the 8 files (keys kept in `memory/` convention).
- **STILL PENDING: `market-learning/memory.md`** (608 KB, row left unstamped so `detect_incremental`
  re-queues it). Needs the 4-chunk line-range + coverage-checklist workflow from
  [[graphify-memory-update-coverage-checklist-2026-10-08]], NOT a plain re-extract.

## ⚠️ Re-break warning

A future run's Step 9 `save_manifest(root='memory')` will write scan-root-relative keys again
and **re-introduce the false delta**. After every `save_manifest`, re-apply the `memory/` prefix
(or clear/re-stamp only genuinely changed rows). The durable fix is a library patch to
`_manifest_storage_anchor` (anchor should be `root`, not the graphify-out parent).

## Also observed

- Stale sidecar `memory/.graphify_incremental.json` (76 KB, Sep 23) sits inside the corpus and
  keeps getting detected as a code file; excluded from extraction this run, candidate for deletion.
- AST pass this run: +109 nodes / 130 edges from 7 changed code/data files (not yet merged).

## Correction (2026-10-12, graphify 0.9.82): the "re-break warning" did NOT reproduce

On 2026-10-12 (`/graphify memory --update`), three `save_manifest(..., root='memory')` calls
(one corpus-wide scan save + two subset saves) all wrote **`memory/`-prefixed keys directly** —
verified 0 unprefixed of 518 rows, and `detect_incremental(Path('memory'))` returned 0 changes
afterwards. `_manifest_storage_anchor()` (detect.py:2400) anchors stored keys to the manifest's
parent dir (repo root) when `root` is a subfolder, so `root='memory'` yields `memory/...` keys
that round-trip through `load_manifest`. The Oct-9 failure predates this storage-anchor write
path. Cheap guard for future runs: after any `save_manifest`, assert `0 keys lack the 'memory/'`
prefix (1-line check); do not blindly re-prefix.

Also verified this run: `build_merge(..., graph_path=...)` is **read-only** — the caller must
persist via `export.to_json(G, communities, path, community_labels=labels)` (enforces the #479
shrink guard). And `graphify cluster-only <path>` resolves its graph at `<path>/graphify-out/
graph.json` — for the memory corpus that is the vestigial `memory/graphify-out/` 192-node graph,
NOT the live one at repo-root `graphify-out/`; run cluster-only from the repo root on `.`, or use
the manual build/cluster/label/export Python flow (Step 4-5 style).

## Related

- [[graphify-manifest-empty-hash-false-delta-2026-10-07]]
- [[graphify-update-path-convention-ghosts-2026-10-06]]
- [[graphify-memory-update-coverage-checklist-2026-10-08]]
- [[MEMORY]]
