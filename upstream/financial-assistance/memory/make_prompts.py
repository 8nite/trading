from pathlib import Path
import json

# Read all chunks and build prompts
for i in range(1, 8):
    chunk_file = f'.graphify_chunk_{i}'
    p = Path(chunk_file + '.txt')
    if not p.exists():
        print(f'Chunk {i} file not found: {chunk_file}.txt')
        continue
    files = p.read_text().strip().split('\n')
    file_list_str = '\n'.join(f'  - {f}' for f in files)
    
    json_schema = '{"nodes":[{"id":"filestem_entityname","label":"Human Readable Name","file_type":"document","source_file":"relative/path","source_location":null,"source_url":null,"captured_at":null,"author":null,"contributor":null}],"edges":[{"source":"node_id","target":"node_id","relation":"references|cites|conceptually_related_to|rationale_for","confidence":"EXTRACTED|INFERRED|AMBIGUOUS","confidence_score":1.0,"source_file":"relative/path","source_location":null,"weight":1.0}],"hyperedges":[{"id":"snake_case_id","label":"Human Readable Label","nodes":["node_id1","node_id2","node_id3"],"relation":"participate_in|implement|form","confidence":"EXTRACTED|INFERRED","confidence_score":0.75,"source_file":"relative/path"}],"input_tokens":0,"output_tokens":0}'
    
    prompt = f'''You are a graphify extraction subagent. Read the files listed and extract a knowledge graph fragment.
Output ONLY valid JSON matching the schema below - no explanation, no markdown fences, no preamble.

Files (chunk {i} of 7; {len(files)} files):
{file_list_str}

Rules:
- EXTRACTED: relationship explicit in source (import, call, citation, "see section 3.2")
- INFERRED: reasonable inference (shared data structure, implied dependency)
- AMBIGUOUS: uncertain - flag for review, do not omit

Doc files: extract named concepts, entities, citations. Also extract rationale - sections that explain WHY a decision was made, trade-offs chosen, or design intent. These become nodes with rationale_for edges pointing to the concept they explain.

confidence_score is REQUIRED on every edge - never omit it, never use 0.5 as a default:
- EXTRACTED edges: confidence_score = 1.0 always
- INFERRED edges: reason about each edge individually.
  Direct structural evidence (shared data structure, clear dependency): 0.8-0.9.
  Reasonable inference with some uncertainty: 0.6-0.7.
  Weak or speculative: 0.4-0.5. Most edges should be 0.6-0.9, not 0.5.
- AMBIGUOUS edges: 0.1-0.3

If a file has YAML frontmatter (--- ... ---), copy source_url, captured_at, author,
  contributor onto every node from that file.

Output exactly this JSON (no other text):
{json_schema}'''
    
    prompt_path = chunk_file + '_prompt.txt'
    Path(prompt_path).write_text(prompt)
    print(f'Chunk {i}: prompt written to {prompt_path} ({len(files)} files)')
