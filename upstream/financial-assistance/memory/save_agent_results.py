#!/usr/bin/env python3
"""Save agent extraction results into .graphify_semantic_new.json"""
import json
from pathlib import Path

results = []

# Chunk 4 is already saved
if Path('.graphify_chunk_4_result.json').exists():
    results.append(json.loads(Path('.graphify_chunk_4_result.json').read_text()))
    print("Loaded chunk 4 result")

# Check if any other chunks were saved
for i in range(1, 8):
    fp = f'.graphify_chunk_{i}_result.json'
    if Path(fp).exists() and i != 4:
        results.append(json.loads(Path(fp).read_text()))
        print(f"Loaded chunk {i} result")

# For chunks that weren't saved, we need to re-extract
# Let me check which chunks still need results
missing_chunks = []
for i in [1, 2, 3, 5, 6, 7]:
    fp = f'.graphify_chunk_{i}_result.json'
    if not Path(fp).exists():
        missing_chunks.append(i)

if missing_chunks:
    print(f"Missing chunks: {missing_chunks}")
    print("Need to re-run extraction for these chunks")
else:
    # Merge all results
    all_nodes = []
    all_edges = []
    all_hyperedges = []
    seen_ids = set()
    input_tokens = 0
    output_tokens = 0
    
    for r in results:
        for n in r.get('nodes', []):
            if n['id'] not in seen_ids:
                seen_ids.add(n['id'])
                all_nodes.append(n)
        all_edges.extend(r.get('edges', []))
        all_hyperedges.extend(r.get('hyperedges', []))
        input_tokens += r.get('input_tokens', 0)
        output_tokens += r.get('output_tokens', 0)
    
    merged = {
        'nodes': all_nodes,
        'edges': all_edges,
        'hyperedges': all_hyperedges,
        'input_tokens': input_tokens,
        'output_tokens': output_tokens,
    }
    Path('.graphify_semantic_new.json').write_text(json.dumps(merged, indent=2))
    print(f"\nMerged: {len(all_nodes)} nodes, {len(all_edges)} edges, {len(all_hyperedges)} hyperedges")
