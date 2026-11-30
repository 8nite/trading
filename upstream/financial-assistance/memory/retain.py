#!/usr/bin/env python3
"""Memory consolidation script.

Scans the memory/ directory, extracts frontmatter and wikilinks from each markdown
file, builds a knowledge graph, finds duplicate or related memories, and outputs
a consolidation report.

Usage:
    python retain.py [--dir PATH] [--output PATH] [--consolidate]

Options:
    --dir PATH         Memory directory to scan (default: ./memory)
    --output PATH      Output file for the knowledge graph
    --consolidate      Write the graph to disk
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def extract_frontmatter(content: str) -> tuple[dict, str]:
    """Extract YAML frontmatter from a markdown file.

    Supports both scalar values and list values. List values are returned as
    a list of strings (without the leading '- ').
    """
    if not content.startswith("---"):
        return {}, content
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content
    fm: dict = {}
    lines = parts[1].strip().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if ":" not in line:
            i += 1
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value in ("", ">", "|") and i + 1 < len(lines):
            collected: list[str] = []
            j = i + 1
            while j < len(lines) and (
                lines[j].startswith("  ")
                or lines[j].startswith("\t")
                or lines[j].startswith("- ")
            ):
                item = lines[j].lstrip(" -\t")
                if ":" in item and not item.startswith("http"):
                    break
                collected.append(item)
                j += 1
            if collected:
                fm[key] = collected
                i = j
                continue
        fm[key] = value
        i += 1
    return fm, parts[2].strip()


def extract_wikilinks(body: str) -> list[str]:
    return re.findall(r"\[\[([^\]]+)\]\]", body)


def extract_inline_tags(body: str) -> list[str]:
    return re.findall(r"(?:^|\s)#([A-Za-z][\w-]*)", body)


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    return re.sub(r"[\s_-]+", "-", text)


def _as_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        v = value.strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1]
            return [t.strip() for t in inner.split(",") if t.strip()]
        return [t.strip() for t in v.split(",") if t.strip()]
    return []


def build_graph(memory_dir: Path) -> dict:
    files = sorted(memory_dir.glob("*.md"))
    nodes = []
    edges = []
    tag_index: dict[str, list[str]] = defaultdict(list)
    link_index: dict[str, list[str]] = defaultdict(list)

    for fp in files:
        content = fp.read_text(encoding="utf-8", errors="replace")
        fm, body = extract_frontmatter(content)
        tags = _as_list(fm.get("tags", ""))
        inline_tags = extract_inline_tags(body)
        wikilinks = extract_wikilinks(body)
        all_tags = list(dict.fromkeys(tags + inline_tags))
        node = {
            "id": fp.stem,
            "path": str(fp.relative_to(memory_dir.parent)),
            "title": fm.get("title", fp.stem),
            "date_modified": fm.get("date_modified"),
            "status": fm.get("status"),
            "tags": all_tags,
            "wikilinks": wikilinks,
        }
        nodes.append(node)
        for t in all_tags:
            tag_index[t].append(fp.stem)
        for w in wikilinks:
            target = w.split("|")[0].strip()
            target_slug = slugify(target)
            link_index[target_slug].append(fp.stem)
            edges.append({"source": fp.stem, "target": target_slug, "type": "wikilink"})

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "memory_dir": str(memory_dir),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
        "tag_index": dict(tag_index),
        "link_index": dict(link_index),
    }


def find_related(graph: dict, min_shared: int = 1) -> list[dict]:
    """Find memories that share tags or wikilinks."""
    related = []
    nodes = graph["nodes"]
    for i, a in enumerate(nodes):
        for b in nodes[i + 1 :]:
            shared_tags = set(a["tags"]) & set(b["tags"])
            shared_links = set(a["wikilinks"]) & set(b["wikilinks"])
            score = len(shared_tags) + len(shared_links) * 2
            if score >= min_shared:
                related.append(
                    {
                        "a": a["id"],
                        "b": b["id"],
                        "score": score,
                        "shared_tags": sorted(shared_tags),
                        "shared_wikilinks": sorted(shared_links),
                    }
                )
    related.sort(key=lambda r: r["score"], reverse=True)
    return related


def find_orphans(graph: dict) -> list[str]:
    referenced = {slugify(e["target"]) for e in graph["edges"]}
    return [n["id"] for n in graph["nodes"] if n["id"] not in referenced]


def main() -> int:
    parser = argparse.ArgumentParser(description="Consolidate memory notes into a knowledge graph.")
    parser.add_argument("--dir", default="./memory", help="Memory directory to scan")
    parser.add_argument(
        "--output",
        default="./memory/graphify-out/consolidated.json",
        help="Output path for the graph",
    )
    parser.add_argument("--consolidate", action="store_true", help="Write the graph to disk")
    parser.add_argument("--min-shared", type=int, default=1, help="Minimum shared links/tags for related")
    args = parser.parse_args()

    memory_dir = Path(args.dir).resolve()
    if not memory_dir.is_dir():
        print(f"Memory directory not found: {memory_dir}", file=sys.stderr)
        return 1

    graph = build_graph(memory_dir)
    related = find_related(graph, min_shared=args.min_shared)
    orphans = find_orphans(graph)

    summary = {
        "node_count": graph["node_count"],
        "edge_count": graph["edge_count"],
        "related_pairs": len(related),
        "orphans": orphans,
        "tag_counts": {t: len(v) for t, v in sorted(graph["tag_index"].items())},
    }

    print(json.dumps(summary, indent=2))

    if args.consolidate:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps({"graph": graph, "related": related, "orphans": orphans}, indent=2))
        print(f"Wrote consolidated graph to {output}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
