# CLAUDE.md

This file provides guidelines for Claude Code (claude.ai/code) when working in this repository.

## Workspace Overview

This is the **financial-assistance** workspace — a high-level guide only. For details, check the `memory/` directory using the `/graphify` skill.

The workspace contains two trading systems:

| System | Purpose | Details |
|--------|---------|---------|
| **Fund Manager** | Paper trading, portfolio management, position sizing, risk caps, sleeve attribution | See `memory/fundmanager-*.md` |
| **HSI Option** | Hang Seng Index call/put prediction, options paper trading | See `memory/hsi-*.md` |

## Memory & Memorization

For durable context, rules, and information that needs to persist, write Markdown (`.md`) files to the `memory/` directory.

### Retrieval — Always use `graphify` first

1. Run `/graphify query "<your question>"` to search the knowledge graph
2. Read relevant nodes and edges from the graph output
3. For the full text of a specific note, read it directly from `memory/`

Graphify is preferred because:
- It finds connections between notes you might not think to look for
- It surfaces "surprising connections" across documents
- It identifies "god nodes" (most central concepts)
- It answers questions using structured graph relationships

### Writing new memory notes

- Save as `.md` files in the `memory/` directory
- Use YAML frontmatter with `date_modified`, tags, and `[[wikilinks]]`
- After writing, run `/graphify ./memory` to rebuild the knowledge graph

### Memory Consolidation — `retain`

The `retain` tool is a local, deterministic consolidation step that runs *between* the write step and the next graphify rebuild. It scans the `memory/` directory, parses frontmatter + wikilinks, and emits a queryable knowledge graph to `memory/graphify-out/consolidated.json`. Use it for fast, no-LLM queries about how memory notes are connected.

**Script**: `memory/retain.py`

**Usage**:
```bash
# Print a summary (node count, edge count, related pairs, orphans, tag counts)
python3 memory/retain.py --dir memory

# Write the full consolidated graph + related-pairs + orphans to disk
python3 memory/retain.py --dir memory --consolidate
```

**When to run retain**:
- After writing a batch of new memory notes (before triggering a full graphify rebuild)
- When you need to find duplicate or heavily-overlapping memories
- When you want to surface orphan notes (notes that no other note links to)
- As a low-cost pre-flight check before asking expensive LLM queries

**Output schema** (see `memory/graphify-out/consolidated.json`):
- `graph.nodes[]` — one entry per `.md` file: id, path, title, date_modified, status, tags, wikilinks
- `graph.edges[]` — wikilink edges: source -> target_slug
- `graph.tag_index` — tag -> list of node ids
- `graph.link_index` — wikilink target slug -> list of node ids
- `related[]` — pairs of nodes sharing tags/wikilinks, scored (1 per shared tag, 2 per shared wikilink)
- `orphans[]` — node ids with no incoming wikilinks

**Retain vs. graphify**:
- `retain` is fast, local, and deterministic. Use it for structural queries (orphans, duplicates, tag coverage).
- `graphify` is slow, LLM-driven, and rich. Use it for semantic queries (why these concepts connect).
- Run `retain` first to get oriented; run `graphify` when you need semantic depth.

## Keep This File High-Level

This file should stay short and stable. Don't add detailed instructions here — put them in `memory/` as topic-specific notes. This way the guide doesn't need frequent updates.
