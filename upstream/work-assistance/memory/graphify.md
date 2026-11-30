---
name: graphify
description: graphify skill on this host — subagent dispatch runbook, opencode-go direct-backend failure, memory graph state
date_modified: 2026-10-20
tags: [graphify, knowledge-graph, opencode, runbook]
links: [[k8s-cluster]], [[secrets-management]], [[email-system]]
---

# Graphify on this host (fixed 2026-10-20)

- **Dispatch = `subagent` tool** (`agent: "general"`, one call per chunk, all in one turn).
  `@agent`/`@mention` syntax in upstream skill docs does not exist here — SKILL.md Step B2
  rewritten for it (4 edits: B2 dispatch, headless-extract ban, `--no-label` rule, terminology).
- **NEVER headless `graphify extract` on docs/papers/images** — re-verified 2026-10-20:
  `--backend opencode-go` fails `400 MissingSessionID` with valid key (key detects, model
  `muse-spark-1.3-contributor` resolves, gateway rejects: no `x-opencode-session` header).
  Code-only corpora may use `graphify extract --code-only` (AST, no LLM).
- **Labeling**: CLI `cluster-only`/`label` must pass `--no-label` (same MissingSessionID wall);
  community names are assigned host-side per Step 5.
- **Orphaned key**: `~/.config/opencode/skills/graphify/.opencode-go-key` is useless
  (direct path can never work) — user may delete it in a terminal.
- **Installed**: graphifyy 0.9.82 (`pip`, not uv); `BACKENDS` includes `opencode-go`
  (`https://opencode.ai/zen/go/v1`, default model `muse-spark-1.3-contributor`).

## Memory graph (`memory/graphify-out/graph.json`, built 2026-10-20)

- 29 nodes / 26 edges / 9 communities, health OK (0 dangling/missing/collapsed).
- Labels: Memory Index Hub, Production Cluster Hosting, Secure Email Secrets,
  Credential Guardrails, Incident Diagnostics, Log Shipping, Freehunter Cron,
  Lead Reply Cron, Opencodedesk Cleanup. God nodes: Memory Index, K8s Clusters Overview (deg 5).
- `graphify query` verified working from this graph.

## Trace verdict 2026-10-20 (Secure account creation flow, 3 INFERRED edges)

- All 3 correct. Two same-file edges (`postfix-accounts.cf`→create flow,
  create flow→`.secrets` gap) are structural enough to be EXTRACTED, not INFERRED.
- Nuance recorded: email flow *generates* the secret, ingest flow *transfers* a
  human-provided one — same principle (never in argv/transcript), different origin.
- **Open tension**: `.secrets/` files vs PROD k8s Secrets as competing "vaults"
  (edge `vault gap`→`k8s vault`, 0.85) — unresolved which is canonical going forward.
