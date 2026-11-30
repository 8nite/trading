---
title: MiroFish opencode finish_reason repair
date_modified: 2026-10-10
tags: [mirofish, gateway, opencode, zep-local, graph-build, live-fix]
status: active
related: [mirofish-fm-live-pilot-2026-09-08, mirofish-fm-extractor-repair-2026-09-08]
---

# MiroFish opencode `finish_reason` repair — 2026-10-10

## Symptom

2026-10-09 16:45 run (first full pipeline test after the Z.AI → opencode-go
migration) failed at graph build:

`RuntimeError: Zep batch ... ended as failed; failed_items=3;
first_error={'code': 'extraction_failed', 'message': 'extraction incomplete
(finish_reason=None)'}`

Manual retry (`fm_mirofish_forecast.py --session-date 2026-10-09`, reuses the
existing snapshot, flock-safe) failed identically → systematic, not transient.

## Root cause

`~/mirofish/glm_gateway/glm_gateway.py` `call_opencode` returned
`{"choices": [{"message": {"content": text}}]}` with no `finish_reason`.
The Z.AI OpenAI-compatible API always set it; `opencode run --format json`
has no such field and the adapter never synthesized one. Zep-local
(`zep_local_server.py:212`) raises unless `finish_reason == "stop"`, so every
extraction item "failed" despite the model producing output.

## Fix (host-side, no image)

- `glm_gateway.py:285`: exit-0-with-text maps to `"finish_reason": "stop"`
  (keeps the OpenAI-compatible contract for all callers; zep-local untouched).
- `test_glm_gateway.py`: happy-path asserts `finish_reason == "stop"`.
- Gateway stopped/started; live probe returns `stop` + valid JSON.

## Verification

- Gateway 23 pass, FM-shadow 84 pass, zep-local extractor 22 pass.
- `test_zep_local_contract.py` does NOT run here: pre-existing missing
  `zep_cloud` SDK (`ModuleNotFoundError` at collection). Untouched by this fix.
- Post-fix full-session rerun launched 2026-10-10; outcome lands in
  `~/.mirofish/fm/forecasts.jsonl` (run #47+) + dashboard ingest as usual.

## Gotcha (do not rediscover)

Any future gateway upstream that is not OpenAI-shaped must synthesize
`finish_reason` on success — zep-local keys terminal failure off it, and the
failure looks like an LLM/extraction problem rather than a contract gap.
