---
title: "OpenCode CLI v2 Flag Drift — LLM Router Silent Fallback (Fixed 2026-10-06)"
date_modified: 2026-10-06
tags:
  - algo-trading
  - llm-router
  - opencode-cli
  - infrastructure
  - bug-fix
status: fixed
aliases:
  - opencode-cli-v2-flag-drift
---

# OpenCode CLI v2 Flag Drift — LLM Router Silent Fallback (Fixed 2026-10-06)

## Symptom
From ~2026-09-23 through 2026-10-06 the multi-agent debate in `signals/engine.py` never used the LLM: every debate was rule-based (`risk_flag: llm_provider_fallback`), and every BUY signal was auto-blocked with `status=blocked_data`, `block_reasons=["research_unavailable"]` — the documented fill drought (CRS/TILE/CTAS daily BUYs, 0 fills; thesis review also `method=rule-based`).

## Root cause
1. **`--variant` was removed in OpenCode CLI v2** (v2.0.24). The correct spec is `--model provider/model#variant`.
2. `signals/agents/llm_router.py` CLI path passed `--variant max` → the CLI printed its **help text with exit 0**. The router treated that text as a successful LLM response (413 est. tokens), so structured-output parsing failed → rule-based fallback → research gate blocked every BUY. Silent failure: route "succeeded", cost $0.
3. The HTTP path (`POST /session` on 127.0.0.1:3030) returns **405** in v2 — it is not used as a fallback, so the broken CLI path was the only path.
4. Root `.env` also carried a stale model id: `OPENCODE_DEBATE_MODEL=opencode-go/deepseek-flash` (does not exist). Valid: `opencode-go/deepseek-v4-flash`. Note `load_dotenv()` does not override inherited env, and `scripts/trading-cron.sh` `source`s root `.env`, so the engine inherited the stale value.

## Fix (applied + verified)
- `algo-trading/signals/agents/llm_router.py`: fold variant into the model spec (`provider/model#variant`), drop `--variant`.
- `algo-trading/tools/thesis_review.py`: same fold (`--model opencode-go/deepseek-v4-flash#max`).
- root `.env`: `OPENCODE_DEBATE_MODEL=opencode-go/deepseek-v4-flash`.
- Verification: `llm_router.call_llm("Reply with exactly one word: ok")` → `ok` (previously: CLI usage text). `opencode run --dangerously-skip-permissions -m "opencode-go/deepseek-v4-flash#max" "…"` works.

## Operational notes for future sessions
- When invoking OpenCode CLI directly, use `-m provider/model#variant`; **never `--variant`** (v2 removed it). `--dangerously-skip-permissions` still works (hidden alias of `--auto`).
- The router now uses the CLI path only (HTTP 405). Latency ~10-30s/call; acceptable for debate. Upgrade path: update the HTTP payload if the v2 session API is documented.
- `ai.agent` / `ai.chat` do **not** route through `llm_router` (they use `DEBATE_LLM_*`, which are empty → 401). Use `llm_router.call_llm` for ad-hoc LLM queries until a fallback provider is configured.
- `llm_calls` logging misses these failures because the CLI "succeeds" with usage text — check for `USAGE`/`DESCRIPTION` in outputs as a sentinel if this regresses.

## Related
- [[valuecell-deepresearch-adoption-2026-06-27]] (router origin, 4-provider design)
- [[quantmind-adoption-2026-06-28]] (router consumers)
- [[fm-shadow-research-pipeline-2026-09-18]] (same CLI-help-text symptom in shadow research rows)
- [[memory/market-learning/memory]] (Oct 6 entry)
