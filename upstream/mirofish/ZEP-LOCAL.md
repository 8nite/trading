# zep_local — local graph memory for MiroFish (no Zep Cloud)

Installed 2026-09-04. A local Zep-API-v2-compatible shim (`zep_cloud==3.25.0`
wire contract) so the ontology→graph stage runs entirely on this host: SQLite
storage, FTS5/BM25 search, and entity/relation extraction done by GLM-5.3
through the local GLM gateway. Companion to `PILOT.md`.

## Why

Zep Cloud needed an account + API key and does its extraction server-side.
zep_local keeps graph memory and extraction local; the only external dependency
is the GLM gateway (which holds the real Z.AI token and enforces daily caps).

## Components

| Piece | Where | Notes |
|---|---|---|
| Shim service | `zep_local/zep_local_server.py` | stdlib-only; binds `172.17.0.1:8490` (docker bridge — sidecar-reachable, not LAN-exposed); SQLite at `~/.mirofish/zep-local/memory.db` |
| Control | `zep_local/run-zep-local.sh start\|stop\|status` | health: `curl 172.17.0.1:8490/healthz` (bridge bind — **never 127.0.0.1**) |
| Tests | `zep_local/test_zep_local_contract.py` + `test_zep_local_extractor.py` | real zep-cloud SDK wire contract plus isolated extractor regressions; requires `pytest` and `zep-cloud==3.25.0` |
| GLM gateway | `glm_gateway/run-gateway.sh start\|stop\|status` | :8488; sole holder of the real token (`~/z.ai_token`, 0600); daily caps + usage log; see `glm_gateway/` |

## Sidecar wiring

`~/mirofish/.env`:

```
ZEP_API_URL=http://172.17.0.1:8490     # bare root; the SDK adds /api/v2
ZEP_API_KEY=local-memory          # any non-empty string (backend config check)
LLM_BASE_URL=http://172.17.0.1:8488/v1
LLM_MODEL_NAME=glm-5.3-low        # aliases: glm-5.3-low|high|max (gateway translates)
LLM_API_KEY=local-memory
MIROFISH_CONCURRENCY=3
MIROFISH_SEED=42
```

`backend/app/utils/zep.py` honors `ZEP_API_URL` (opt-in diff 2026-09-04; unset ⇒
Zep Cloud, unchanged). Restart the sidecar after any `.env` change.

## Start order

gateway → zep_local → sidecar. The FM cron wrapper
(`~/financial-assistance/scripts/mirofish/fm-mirofish-cron.sh`) auto-starts both
host services if down; the sidecar is `restart: unless-stopped`.

## What extraction costs

One GLM call per episode chunk (`glm-5.3-high`, JSON mode, ≤8192 completion
tokens including reasoning). An incomplete/invalid response gets at most one
regeneration, with a smaller graph requested. HTTP failures, quota stops,
refusals, transport errors, and storage errors are not retried by the extractor.
Daily gateway caps remain 250 requests / 1M input / 1M output tokens.

Usage is visible per-request in `~/.mirofish/gateway-usage.jsonl` and in
`GET :8488/usage`. Exhausted extraction attempts mark the item `failed` with a
structured error. The terminal batch is `partial` or `failed`, depending on
whether any items succeeded. **MiroFish rejects both, so no forecast is issued
from a failed graph build.**

## Extractor repair (2026-09-08)

- Fixed invalid JSON type examples in the prompt.
- Require `finish_reason=stop`, parse the complete response (optionally fenced),
  and validate entity/relation shapes, allowed types, names, and endpoints before
  graph writes. Do not salvage a JSON substring or fill missing values.
- Store ontology definitions from the SDK's actual `entity_types` and
  `edge_types` arrays. The old handler read `entities`/`edges` and silently stored
  empty dictionaries. Existing graphs are not rewritten; a fresh graph build
  receives its ontology normally.
- Batch item metadata now exposes the extraction error to the SDK and builder.

Offline validation: 26 extractor/SDK tests passed, plus 78 upstream forecast,
sizing, calendar, delivery, and gateway checks. The host service was restarted
with approval; the controlled real retry and its final outcome are tracked in
`~/trading-dashboard/memory/mirofish-fm-extractor-repair-2026-09-08.md`.

## Telemetry

- `~/.mirofish/zep-local/memory.db` — graphs/ontology/episodes/nodes/edges/batches
- `~/.mirofish/zep-local/exports/<graph_id>.json` + `.html` — graphify-style
  export written after each successful build (open the HTML for the node graph)
- `~/.mirofish/gateway-usage.jsonl` — per-request token telemetry (no prompts)
- `~/trading-dashboard/logs/zep-local.log` / `glm-gateway.log` — service logs

## Batch semantics (2026-09-04 fix)

A batch stays `processing` until EVERY episode is actually processed; queued
episodes are never counted as failed; `completed_at` is set only when the batch
reaches a terminal state (`succeeded` / `partial` / `failed`). Extraction defaults
to the gateway at `http://172.17.0.1:8488/v1/chat/completions` (override with
`ZEP_LOCAL_LLM_URL`). Contract-proven against the real SDK in
`test_zep_local_contract.py` (4/4).

## Kill switch / rollback

- Stop using local memory: remove `ZEP_API_URL` from `.env` + set a real
  `ZEP_API_KEY`, restart sidecar (shim stays installed but unused).
- `run-zep-local.sh stop` (or pkill) — sidecar will fail graph builds but FM/HSI
  workflows continue unaffected.
- The shim never mutates anything outside `ZEP_LOCAL_STATE_DIR`.
