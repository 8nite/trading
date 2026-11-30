---
title: LLM Structured-Output Ladder (architecture C2)
date_modified: 2026-08-21
tags: [llm, structured-output, ladder, debate, ai-team, calibration]
status: active
related: [signal-calibration-2026-08-21, fundmanager-architecture-v2-2026-06-14]
---

# LLM Structured-Output Ladder (ai/llm_io.py)

## What

Implemented the shared 2-rung structured-output ladder per architecture C2:
- **Rung 1**: `json_schema` response_format (provider-native strict mode)
- **Rung 2**: `json_object` + schema-in-prompt + local validation + nullish coercion

Defensive parser handles:
- Invisible runes (zero-width, BOM, C1 control chars)
- Chinese full-width punctuation → ASCII normalization
- Fenced JSON stripping (```json ... ```)
- Truncated/garbage safe rejection (no raw traceback into decision path)

Date stamping: current trading date (America/New_York) injected into system prompts via `stamp_system_prompt()`.

## Where

- `ai/llm_io.py` — the shared module (defensive_parse, nullish_coerce, validate_object, run_structured, stamp_system_prompt, DEBATE_SCHEMA, DECISION_SCHEMA)
- `signals/agents/debate.py` — `_llm_debate()` now calls `llm_io.run_structured()` instead of raw `call_llm()` + manual JSON extraction
- `signals/agents/llm_router.py` — `call_llm()` and all providers extended to accept `response_format` and `system_prompt` params
- `scripts/ai-team/ai-team-common.sh` — `ai_decision_agent()` and `ai_brief_agent()` prompts now include `[CURRENT DATE: YYYY-MM-DD (America/New_York trading date)]` stamp
- `scripts/ai-team/emit-brief.py` — file parsing now uses `llm_io.defensive_parse()` + `coerce_object()` for rune/punctuation/fence handling + nullish coercion
- `tests/test_llm_io.py` — 59 tests covering all five edge classes, rung fallback, date stamping, surface adoption
- `tests/fixtures/llm_io/` — 7 fixture files (valid, fenced, nullish, invisible runes, Chinese punct, truncated, garbage)

## Three LLM surfaces routed through the ladder

| Surface | Path | Routed via llm_io? | Evidence |
|---|---|---|---|
| FM persona debate | `debate.py:_llm_debate()` → `llm_io.run_structured()` | YES | debate.py imports run_structured + DEBATE_SCHEMA |
| ai-team FM decision | `fm-decision.sh` → `ai_decision_agent()` → opencode CLI → `emit-brief.py` | YES (defensive parse + coerce in emit-brief) | emit-brief.py imports defensive_parse + coerce_object |
| ai-team MT4 decision | `mt4-decision.sh` → `ai_decision_agent()` → opencode CLI → `emit-brief.py` | YES (same path) | same emit-brief.py path |
| ai-team HSI decision | `hsi-decision.sh` → `ai_decision_agent()` → opencode CLI → `emit-brief.py` | YES (same path) | same emit-brief.py path |
| HSI daily brief | `hsi-daily.sh` → `ai_brief_agent()` → opencode CLI → `emit-brief.py` | YES (same path) | date-stamped prompt + defensive parse |

## Rollback

No feature flag needed — the ladder is a structural improvement to output parsing, not a behavior-changing flag. If the ladder causes issues:
- `debate.py`: revert `_llm_debate()` to use `call_llm()` + `_extract_json()` + `json.loads()` (the old code is still in the file as `_extract_json()`)
- `emit-brief.py`: revert the import block and parsing to the original `content.startswith("```")` fence strip
- `ai-team-common.sh`: revert the `trading_date` and `[CURRENT DATE: ...]` additions
- `llm_router.py`: the new params are optional (default None), so reverting callers is sufficient; no need to revert the router itself

## Validation

- VAL-FM-005: 7 fixtures (valid, fenced, nullish, invisible runes, Chinese punct, truncated, garbage) — all parse or safely reject
- VAL-FM-006: live flash-model integration test PASSED (20.8s, real opencode-go/deepseek-v4-flash call)
- VAL-FM-007: date stamp tests incl. timezone boundary (UTC crossing → ET date changes)
- VAL-FM-019: forced rung-1 rejection → rung-2 fallback → schema-valid output (deterministic)
- VAL-FM-020: all surfaces route through llm_io or documented; same validation everywhere
